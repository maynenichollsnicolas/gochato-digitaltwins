"""Owner progress on one released plan. Never edits the plan or store sources."""

from collections import Counter
import hashlib
import re

from backoffice.readmodels import Reader, Unavailable
from backoffice.runtime import clean_text, json_file, lock, timestamp, write_json
from backoffice.workspace import sections


def implementation_blocks(body):
    """Keep the approved prose and turn only actual part-six tasks into controls."""
    blocks, prose, counts = [], [], Counter()
    fence = None

    def flush():
        if prose:
            blocks.append({"kind": "prose", "body": "\n".join(prose).strip()})
            prose.clear()

    for line in body.splitlines():
        marker = re.match(r"^\s*(`{3,}|~{3,})", line)
        if marker:
            token = marker[1][0]
            fence = None if fence == token else (fence or token)
        task = re.match(r"^\s*[-+*]\s+\[[ xX]\]\s+(.+)$", line) if not fence else None
        if task:
            flush()
            text = task[1]
            counts[text] += 1
            identifier = hashlib.sha256(f"{text}\n{counts[text]}".encode()).hexdigest()
            blocks.append({"kind": "task", "id": identifier, "body": text, "checked": False})
        else:
            prose.append(line)
    flush()
    return blocks


class ProgressStore:
    def __init__(self, repo):
        self.repo = repo

    def snapshot(self, slug):
        self.repo.require(slug)
        reader = Reader(self.repo.root)
        delivery = reader.delivery(slug)
        if not delivery:
            raise Unavailable("Tu plan aún no está disponible. / Your plan is not available yet.")
        document = delivery["page"]
        revision = hashlib.sha256(reader.safe(document.source).read_bytes()).hexdigest()
        part = next((section for section in sections(document.body)
                     if re.match(r"6(?:\.|\s|[):])", section["title"])), None)
        blocks = implementation_blocks(part["body"]) if part else []
        stored = json_file(self.repo.data / f"checklist/{slug}.json", {})
        checked = set(stored.get("checked", [])) if stored.get("revision") == revision else set()
        tasks = [block for block in blocks if block["kind"] == "task"]
        for task in tasks:
            task["checked"] = task["id"] in checked
        feedback = json_file(self.repo.data / f"feedback/{slug}.json", [])
        return {"revision": revision, "blocks": blocks, "items": tasks, "total": len(tasks),
                "completed": sum(task["checked"] for task in tasks),
                "new_version": bool(stored and stored.get("revision") != revision),
                "feedback": next((item for item in reversed(feedback) if item["revision"] == revision), None)}

    def check(self, slug, revision, identifier, checked):
        if not isinstance(checked, bool):
            raise ValueError("Marca o desmarca una tarea. / Check or uncheck one task.")
        with lock(self.repo.data / f"locks/checklist-{slug}.lock"):
            snapshot = self.snapshot(slug)
            if revision != snapshot["revision"]:
                raise ValueError("El plan cambió. Actualízalo antes de marcar tareas. / The plan changed. Refresh it first.")
            valid = {item["id"] for item in snapshot["items"]}
            if not isinstance(identifier, str) or identifier not in valid:
                raise ValueError("Tarea no disponible en este plan. / Task unavailable in this plan.")
            selected = {item["id"] for item in snapshot["items"] if item["checked"]}
            selected.add(identifier) if checked else selected.discard(identifier)
            previous = json_file(self.repo.data / f"checklist/{slug}.json", {})
            history = previous.get("history", [])
            if previous and previous.get("revision") != revision:
                history = history + [{k: v for k, v in previous.items() if k != "history"}]
            write_json(self.repo.data / f"checklist/{slug}.json",
                       {"revision": revision, "checked": sorted(selected), "at": timestamp(), "history": history})
        return self.snapshot(slug)

    def feedback(self, slug, values):
        identifier = values.get("id", "")
        if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,100}", identifier):
            raise ValueError("Identificador inválido. / Invalid identifier.")
        answer = values.get("answer")
        if answer not in ("clear", "question"):
            raise ValueError("Cuéntanos si quedó claro. / Tell us whether it was clear.")
        body = clean_text(values["body"], 4000) if values.get("body") else ""
        if answer == "question" and not body:
            raise ValueError("Escribe tu pregunta para guardarla. / Write the question to save it.")
        with lock(self.repo.data / f"locks/feedback-{slug}.lock"):
            snapshot = self.snapshot(slug)
            if values.get("revision") != snapshot["revision"]:
                raise ValueError("El plan cambió. Actualiza la página. / The plan changed. Refresh the page.")
            path = self.repo.data / f"feedback/{slug}.json"
            entries = json_file(path, [])
            previous = next((item for item in entries if item["id"] == identifier), None)
            if previous:
                return previous
            result = {"id": identifier, "revision": snapshot["revision"], "answer": answer,
                      "body": body, "at": timestamp()}
            write_json(path, entries + [result])
        return result

    def decorate(self, slug, workspace):
        if not any(artifact["id"] == "plan" for artifact in workspace["artifacts"]):
            return workspace
        progress = self.snapshot(slug)
        workspace["implementation"] = progress
        workspace["checklist"] = []
        plan = next(artifact for artifact in workspace["artifacts"] if artifact["id"] == "plan")
        for section in plan["sections"]:
            if re.match(r"6(?:\.|\s|[):])", section["title"]) and progress["total"]:
                section["implementation_blocks"] = progress["blocks"]
        return workspace
