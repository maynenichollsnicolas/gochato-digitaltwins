"""Scoped deterministic notifier and a demo clock that never advances a store."""

from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import os
import threading
import uuid

from backoffice.agent_workspace import table_bytes
from backoffice.files import read_state, read_outbox, STATE_COLUMNS, OUTBOX_COLUMNS
from backoffice.readmodels import Reader, Unavailable
from backoffice.runtime import (DEMO_PREFIX, atomic, is_demo_notice, json_file,
                                lock, now, timestamp, write_json)

ROOT = Path(__file__).resolve().parent
KINDS = {"reminder-day-1", "reminder-day-3", "stopped-day-7", "caro-nudge",
         "still-in-review", "first-review-reminder"}


class Notifier:
    def __init__(self, repo, mailer, clock=now):
        self.repo, self.mailer, self.clock = repo, mailer, clock
        self.stopping = threading.Event()
        self.thread = None

    def settings(self):
        return json_file(self.repo.data / "notifier.json", {"enabled_stores": [], "checked": {}, "runs": []})

    def enable(self, slug):
        self.repo.require(slug)
        with lock(self.repo.data / "locks/notifier.lock"):
            settings = self.settings()
            settings["enabled_stores"] = list(dict.fromkeys(settings["enabled_stores"] + [slug]))
            write_json(self.repo.data / "notifier.json", settings)

    def info(self):
        settings = self.settings()
        return {**settings, "now": self.clock().strftime("%Y-%m-%dT%H:%M"),
                "runs": list(reversed(settings["runs"][-20:]))}

    def demo(self, slug, when, identifier):
        if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,100}", identifier):
            raise ValueError("Identificador inválido. / Invalid identifier.")
        if not isinstance(when, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", when):
            raise ValueError("Elige una fecha y hora. / Choose a date and time.")
        when = datetime.strptime(when, "%Y-%m-%dT%H:%M").replace(tzinfo=self.clock().tzinfo)
        if not self.repo.require(slug)["simulated"]:
            raise ValueError("El reloj usa solo tiendas simuladas. / The clock only uses simulated stores.")
        # A saved explicit destination is required; never fall back to an owner's
        # address for a message caused by a fictitious date.
        settings = self.mailer.settings()
        if slug not in settings["enabled_stores"] or slug not in settings["test_recipients"]:
            raise ValueError("Primero configura el destino de prueba de esta tienda. / Configure this store’s test destination first.")
        result = self.run(slug, when=when, demo=True, identifier=identifier)
        self.mailer.dispatch()
        return result

    def tick(self, force=False):
        moment = self.clock()
        results = []
        for slug in self.settings()["enabled_stores"]:
            if self.stopping.is_set():
                break
            if not force and self.settings()["checked"].get(slug) == moment.date().isoformat():
                continue
            try:
                results.append(self.run(slug, when=moment))
            except BlockingIOError:
                continue  # an agent or another notifier owns this store; retry later
            except Exception:
                # Store only a bounded integration error, never an environment dump.
                self._error(slug)
        self.mailer.dispatch()
        return results

    def _error(self, slug):
        with lock(self.repo.data / "locks/notifier.lock"):
            settings = self.settings()
            settings["runs"].append({"id": uuid.uuid4().hex, "store": slug, "at": timestamp(),
                                     "demo": False, "error": "No se pudo comprobar los recordatorios. Revisa la ejecución local."})
            write_json(self.repo.data / "notifier.json", settings)

    def run(self, slug, *, when=None, demo=False, identifier=None):
        self.repo.require(slug)
        when = when or self.clock()
        when_text = when.strftime("%Y-%m-%d %H:%M")
        identifier = identifier or uuid.uuid4().hex
        # Same lock order as the mailer: mail, then this store, then publication.
        # Separate notifier serialization protects the daily sweep across servers.
        with lock(self.repo.data / "locks/notifier.lock", blocking=False):
            settings = self.settings()
            previous = next((run for run in settings["runs"] if run["id"] == identifier), None)
            if previous:
                if previous["store"] != slug or previous["demo"] != demo or previous["when"] != when_text:
                    raise ValueError("Este envío ya corresponde a otra prueba. / This request belongs to another test.")
                return previous
            if not demo and slug not in settings["enabled_stores"]:
                raise ValueError("Recordatorios no habilitados para esta tienda. / Reminders not enabled for this store.")
            with lock(self.repo.data / "locks/mail.lock", blocking=False), \
                    lock(self.repo.data / f"locks/agent-{slug}.lock", blocking=False):
                return self._run(slug, when_text, demo, identifier, settings)

    def _run(self, slug, when_text, demo, identifier, settings):
        reader = Reader(self.repo.root)
        state = read_state(self.repo.root / "records/state.md")
        before_state = [dict(row) for row in state.rows if row["item"] == slug]
        if not before_state:
            return {"id": identifier, "store": slug, "demo": demo, "when": when_text,
                    "at": timestamp(), "queued": [], "message": "El chat aún no se ha iniciado. / The chat has not started yet."}
        before_outbox = [dict(row) for row in read_outbox(self.repo.root / "records/outbox.md").rows if row["store"] == slug]
        context_outbox = []
        for row in before_outbox:
            if is_demo_notice(row):
                if not demo:
                    continue
                row = {**row, "subject": row["subject"][len(DEMO_PREFIX):].lstrip()}
            context_outbox.append(row)
        path = self.repo.data / "notifier-runs" / identifier
        path.mkdir(parents=True, exist_ok=False)
        source = reader.safe("agents/notifier/notify.py")
        target = path / "agents/notifier/notify.py"
        target.parent.mkdir(parents=True)
        shutil.copy2(source, target)
        for name, content in (("state", table_bytes(STATE_COLUMNS, before_state)),
                              ("outbox", table_bytes(OUTBOX_COLUMNS, context_outbox))):
            atomic(path / f"records/{name}.md", content)
        atomic(path / "records/kill-switch.md", reader.safe("records/kill-switch.md").read_bytes())
        store = reader.safe(f"stores/{slug}")
        atomic(path / f"stores/{slug}/index.md", (store / "index.md").read_bytes())
        for name in ("sources", "deliverables"):
            destination = path / f"stores/{slug}/{name}"
            destination.mkdir()
            for item in (store / name).glob("form-*-onboarding.md" if name == "sources" else "plan-*.md"):
                safe = reader.safe(str(item.relative_to(self.repo.root)))
                shutil.copy2(safe, destination / safe.name)
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("GOCHATO_SMTP_", "OPENAI_", "CODEX_")) and key != "GOCHATO_MAIL_FROM"}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        command = [sys.executable, str(ROOT / "tools/run_notifier.py"), "--workspace", str(path), "--now", when_text]
        result = subprocess.run(command, cwd=path, env=env, capture_output=True, text=True, timeout=30)
        if result.returncode:
            raise RuntimeError("Falló el proceso del notificador. / The notifier process failed.")
        output = json.loads(result.stdout)["output"]
        after_state = [dict(row) for row in read_state(path / "records/state.md").rows]
        after_outbox = [dict(row) for row in read_outbox(path / "records/outbox.md").rows]
        additions = after_outbox[len(context_outbox):]
        if after_outbox[:len(context_outbox)] != context_outbox or any(
                row["store"] != slug or row["kind"] not in KINDS or row["status"] != "queued"
                or row["to"] not in ("owner", "caro", "nicolas") for row in additions):
            raise Unavailable("Salida inválida del notificador. / Invalid notifier output.")
        if after_state != before_state:
            if len(after_state) != 1 or before_state[0]["job"] != "meta-setup" or before_state[0]["status"] != "waiting" \
                    or after_state[0]["job"] != "me" or any(after_state[0][key] != before_state[0][key] for key in ("item", "status", "decision")):
                raise Unavailable("Transición inválida del notificador. / Invalid notifier transition.")
        if demo:
            additions = [{**row, "to": "nicolas", "subject": DEMO_PREFIX + " " + row["subject"],
                          "body": f"{DEMO_PREFIX} Fecha simulada: {when_text} ET. El estado real de la tienda no cambió.<br><br>" + row["body"]}
                         for row in additions]
        with lock(self.repo.data / "locks/publish.lock"):
            current_state = read_state(self.repo.root / "records/state.md")
            current_outbox = read_outbox(self.repo.root / "records/outbox.md")
            if [dict(row) for row in current_state.rows if row["item"] == slug] != before_state \
                    or [dict(row) for row in current_outbox.rows if row["store"] == slug] != before_outbox:
                raise Unavailable("La tienda cambió durante la comprobación. / The store changed during the check.")
            if not demo and after_state != before_state:
                current_state.update(current_state.row_for(slug), after_state[0]).write()
                self.repo.update(slug, status="escalated", work_message="")
            for row in additions:
                current_outbox = current_outbox.append(row)
            if additions:
                current_outbox.write()
                log = store / "log.md"
                before = log.read_text()
                numbers = re.findall(rf"{self.clock().date().isoformat()}-notifier-(\d+)", before)
                number = max(map(int, numbers), default=0)
                with log.open("a") as stream:
                    for offset, row in enumerate(additions, 1):
                        activity = f"{self.clock().date().isoformat()}-notifier-{number + offset}"
                        stream.write(f"\n## [{timestamp()}] {activity} | notifier | {'Reloj de demo: ' if demo else ''}queued {row['kind']}\n"
                                     f"- read: own state, index, onboarding and notices; evaluated {when_text} ET\n"
                                     "- wrote: own queued outbox row; app notifier receipt\n"
                                     f"- next: {'real state unchanged; demo notice to Nicolás only' if demo else after_state[0]['job'] + ', ' + after_state[0]['status']}\n")
        receipt = {"id": identifier, "store": slug, "at": timestamp(), "when": when_text, "demo": demo,
                   "queued": [row["kind"] for row in additions], "output": output,
                   "proposed_state": after_state[0], "state_changed": not demo and after_state != before_state,
                   "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
        settings["runs"].append(receipt)
        if not demo and not output.startswith("stopped:"):
            settings["checked"][slug] = self.clock().date().isoformat()
        write_json(self.repo.data / "notifier.json", settings)
        return receipt

    def start(self):
        def sweep():
            startup = True
            while not self.stopping.is_set():
                try:
                    self.tick(force=startup)
                except (OSError, ValueError):
                    pass
                startup = False
                self.stopping.wait(60)
        self.thread = threading.Thread(target=sweep, name="gochato-notifier", daemon=True)
        self.thread.start()

    def close(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(timeout=35)
