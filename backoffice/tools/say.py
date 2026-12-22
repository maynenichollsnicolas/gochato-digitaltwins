"""Agent-to-owner channel. Standard library only; runs inside the store workspace."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import uuid


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--store", required=True)
    parser.add_argument("message", nargs="?")
    parser.add_argument("--kind", choices=("message", "status"), default="message")
    args = parser.parse_args()
    if args.store != os.environ.get("GOCHATO_ACTIVE_STORE"):
        parser.error("This channel is not active for that store.")
    body = args.message if args.message is not None else sys.stdin.read()
    if not body.strip() or len(body) > 24000:
        parser.error("Message empty or too long.")
    destination = Path.cwd() / "backoffice/data/say.jsonl"
    destination.parent.mkdir(parents=True, exist_ok=True)
    message = {"id": uuid.uuid4().hex, "store": args.store, "kind": args.kind, "body": body.rstrip("\n"), "at": datetime.now(timezone.utc).isoformat()}
    with destination.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(message, ensure_ascii=False) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    main()
