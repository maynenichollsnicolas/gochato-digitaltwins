#!/usr/bin/env python3
"""Run the unchanged notifier against a private one-store snapshot.

The original script owns every due-date rule. Its table reader drops part of
the outbox header, so this boundary supplies the app's lossless table reader.
No process-wide cwd or stdout changes occur in the web server.
"""

import argparse
from contextlib import redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backoffice.files import RecordTable, STATE_COLUMNS, OUTBOX_COLUMNS, read_state


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--now", required=True)
    args = parser.parse_args()
    workspace = Path(args.workspace).resolve()
    if workspace.parent.name != "notifier-runs" or not workspace.is_relative_to(ROOT / "backoffice"):
        raise ValueError("Invalid notifier workspace")
    os.chdir(workspace)
    source = workspace / "agents/notifier/notify.py"
    spec = importlib.util.spec_from_file_location("gochato_original_notifier", source)
    notifier = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(notifier)

    def table(text, heading):
        columns = STATE_COLUMNS if heading == "## v2" else OUTBOX_COLUMNS
        parsed = RecordTable(workspace / "records/parse-only.md", columns, text.encode())
        return list(columns), [dict(row) for row in parsed.rows]

    notifier.table = table
    original_info = notifier.store_info

    def store_info(slug):
        language, name, pending, first = original_info(slug)
        if not name:
            for path in sorted((workspace / "stores" / slug / "sources").glob("form-*-onboarding.md")):
                match = re.search(r"^name:\s*(.+)$", path.read_text(), re.M | re.I)
                if match:
                    name = match[1].strip().split()[0]
                    break
        return language, name, pending, first

    notifier.store_info = store_info
    state_path = workspace / "records/state.md"
    state_before = read_state(state_path)
    sys.argv = [str(source), "--now", args.now]
    output = io.StringIO()
    with redirect_stdout(output):
        notifier.main()
    changed = state_path.read_bytes()
    if changed != state_before._data:
        # The original writer also splits on literal pipes. Recover only its
        # computed job/time and appended result text, then serialize through
        # the lossless adapter. This changes no threshold or routing rule.
        cells = lambda line: [cell.strip() for cell in line.strip().strip("|").split("|")]
        original = state_before.rows[0]
        old = cells(original.raw.decode())
        candidate = next(line for line in changed.decode().splitlines() if line.startswith("|") and cells(line)[0] == original["item"])
        new = cells(candidate)
        if len(new) != len(old) or new[0] != old[0] or new[2] != old[2] or new[5:] != old[5:] or not new[4].startswith(old[4]):
            raise ValueError("Unexpected notifier state serialization")
        delta = new[4][len(old[4]):]
        repaired = RecordTable(state_path, STATE_COLUMNS, state_before._data, original=changed)
        repaired.update(repaired.row_for(original["item"]), {"job": new[1], "since": new[3], "result": original["result"] + delta}).write()
    print(json.dumps({"output": output.getvalue()}, ensure_ascii=False))


if __name__ == "__main__":
    main()
