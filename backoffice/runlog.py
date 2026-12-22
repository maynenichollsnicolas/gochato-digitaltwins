"""Every Codex run the back office makes gets its row in records/run-log.md.

The course's run logger (BAIV-course/course-support/skills/run-logger/logturn.py) is the only writer of the run log, so
this module never writes the log itself: it calls the logger once per run with the tokens Codex reported for that turn
(turn.completed usage, less the same thread's earlier turns, see turn_usage). Codex exec turns leave no logger call inside their own record, so the logger cannot cut them into
turns from the record; the row is therefore written with --estimate and the exact per-turn counts, and the logger marks it
"estimate". Added 2026-11-29: until then back-office runs had no rows, so their cost was invisible to the dashboard,
measurement.md and kill-switch rule 3.

A ledger (data/runlog-ledger.json) holds every run_id already logged, so a run is never logged twice, whether by the live
hook or by tools/backfill_runlog.py. GOCHATO_RUNLOG=0 turns the hook off. Nothing happens when the logger is not there
(the tests' temporary folders).
"""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

from backoffice.runtime import lock, write_json

LOGGER = Path("BAIV-course/course-support/skills/run-logger/logturn.py")
TASKS = {
    "judge": "judge run: {slug}",
    "definitions": "caro-review definitions run: {slug}",
    "review-assistant": "Caro's assistant answer: {slug}",
}


def task_for(kind, slug):
    return TASKS.get(kind, "{kind} agent run: {slug}").format(kind=kind, slug=slug)


def model_name(model_id):
    """gpt-6.1-sol -> GPT-6.1 Sol, the name the logger's price table uses."""
    parts = (model_id or "gpt-6.1-sol").split("-")
    if len(parts) < 3 or parts[0].lower() != "gpt":
        return model_id or "GPT-6.1 Sol"
    return "GPT-" + parts[1] + " " + " ".join(p.capitalize() for p in parts[2:])


def turn_usage(root, result):
    """This run's own usage. Codex reports a resumed thread's usage summed over all its turns (seen 2026-11-29: a
    meta-setup thread's input_tokens grew 246k, 568k, 813k ... run after run), so a run's own share is its total minus the
    total of the same thread's run before it, read from data/runs/<run_id>.metrics.json (run_ids start with the time)."""
    usage, thread, run_id = dict(result.get("usage") or {}), result.get("thread_id"), result.get("run_id") or ""
    before = None
    if thread:
        for f in (Path(root) / "backoffice/data/runs").glob("*.metrics.json"):
            try:
                m = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            rid = m.get("run_id") or ""
            if m.get("thread_id") == thread and rid < run_id and (before is None or rid > before[0]):
                before = (rid, m.get("usage") or {})
    if before:
        prior = before[1]
        if all(int(usage.get(k) or 0) >= int(prior.get(k) or 0) for k in ("input_tokens", "output_tokens")):
            for k in ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens"):
                usage[k] = max(int(usage.get(k) or 0) - int(prior.get(k) or 0), 0)
    return usage


def counts(usage):
    """(read, new, written) for the logger from Codex's turn usage, or None when there is nothing to log."""
    usage = usage or {}
    read = int(usage.get("input_tokens") or 0)
    cached = min(int(usage.get("cached_input_tokens") or 0), read)
    written = int(usage.get("output_tokens") or 0)
    if read <= 0 and written <= 0:
        return None
    return read, read - cached, written


def _environment():
    return {k: v for k, v in os.environ.items() if not k.startswith(("CODEX_", "OPENAI_", "GOCHATO_SMTP_"))}


def _ledger_path(root):
    return Path(root) / "backoffice/data/runlog-ledger.json"


def logged(root):
    path = _ledger_path(root)
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except ValueError:
        return {}


def write_row(root, run_ids, task, model_id, read, new, written, result="done"):
    """One logger call for one row; returns (ok, output). Serialised across threads and processes."""
    root = Path(root)
    with lock(root / "backoffice/data/locks/runlog.lock"):
        done = logged(root)
        if all(r in done for r in run_ids):
            return True, "already logged"
        command = [sys.executable, str(LOGGER), "write", "--estimate", "--tool", "ChatGPT", "--model", model_name(model_id),
                   "--read", str(read), "--new", str(new), "--written", str(written), "--task", task,
                   "--for", "Final project", "--account", "HBS", "--approvals", "0/0", "--result", result, "--show", "quiet"]
        proc = subprocess.run(command, cwd=root, env=_environment(), capture_output=True, text=True, timeout=600)
        output = (proc.stdout or "") + (proc.stderr or "")
        ok = proc.returncode == 0 and "ROW WRITTEN" in output
        if ok:
            done.update({r: task for r in run_ids})
            write_json(_ledger_path(root), done)
        return ok, output


def log_run(root, slug, kind, result):
    """Log one finished Codex run in the background; never raises and never delays the run."""
    root = Path(root)
    if os.environ.get("GOCHATO_RUNLOG") == "0" or not (root / LOGGER).is_file():
        return
    run_id, c = result.get("run_id"), counts(turn_usage(root, result))
    if not run_id or not c:
        return

    def work():
        try:
            ok, output = write_row(root, [run_id], task_for(kind, slug), result.get("model"), *c)
        except Exception as exc:  # the run itself already succeeded; the row's failure is recorded beside it
            ok, output = False, repr(exc)
        try:
            (root / "backoffice/data/runs" / f"{run_id}.runlog.txt").write_text(("ok\n" if ok else "NOT LOGGED\n") + output, encoding="utf-8")
        except OSError:
            pass

    threading.Thread(target=work, name=f"runlog-{run_id}", daemon=True).start()
