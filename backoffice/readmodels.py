"""Read-only projections of the v2 contract. No agent, SMTP or file writes.

Create one Reader per request: cached properties form that request's snapshot.
Paths are constrained before opening files. Missing artifacts remain missing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import cached_property
import json
import hashlib
from pathlib import Path
import re
from urllib.parse import urlsplit

from markdown_it import MarkdownIt
from markupsafe import Markup

from backoffice.files import read_outbox, read_state, TableFormatError

SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
PAGES = {
    "store-profile": (1, "Tu tienda", "Your store"),
    "sales-process": (1, "Cómo vendes", "How you sell"),
    "meta-baseline": (1, "Tu punto de partida", "Your starting point"),
    "objectives": (2, "Tus objetivos", "Your objectives"),
    "required-roas": (3, "Tu ROAS", "Your ROAS"),
    "structure": (4, "Tu estructura", "Your structure"),
}


class Unavailable(ValueError):
    """Missing, unauthorized, malformed or unsafe file. Never disclose its body."""


@dataclass(frozen=True)
class Document:
    name: str
    source: str
    meta: dict[str, str]
    body: str

    @property
    def status(self):
        return self.meta.get("status", "draft")


def parse_document(text: str, name: str, source: str) -> Document:
    """The contract uses flat key:value headers, including unquoted title colons."""
    lines = text.lstrip("\ufeff").splitlines()
    meta = {}
    body = text
    if lines and lines[0].strip() == "---":
        try:
            end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
        except StopIteration:
            raise Unavailable("Unclosed document header") from None
        for line in lines[1:end]:
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            key, separator, value = line.partition(":")
            key, value = key.strip(), value.strip()
            if not separator or key in meta:
                raise Unavailable("Ambiguous document header")
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            meta[key] = value
        body = "\n".join(lines[end + 1:]).strip()
    return Document(name, source, meta, body)


def markdown(text: str) -> Markup:
    """HTML disabled; citations remain text, external links require a click."""
    parser = MarkdownIt("js-default", {"html": False, "linkify": False}).enable("table")
    tokens = parser.parse(text)
    for block in tokens:
        if block.type in ("heading_open", "heading_close"):
            block.tag = f"h{min(6, int(block.tag[1:]) + 1)}"
        for token in block.children or []:
            if token.type == "image":
                token.type, token.tag = "text", ""
                token.content = token.content or ""
                token.children = None
            elif token.type == "link_open":
                href = token.attrGet("href") or ""
                if urlsplit(href).scheme in ("https", "http"):
                    token.attrSet("rel", "noopener noreferrer")
                    token.attrSet("target", "_blank")
                else:
                    # No generic file server and no automatic source navigation.
                    token.tag = "span"
                    token.attrs = {"class": "bo-source-reference", "title": href}
        stack = []
        for token in block.children or []:
            if token.type == "link_open":
                stack.append(token.tag)
            elif token.type == "link_close" and stack:
                token.tag = stack.pop()
    return Markup(parser.renderer.render(tokens, parser.options, {}))


def review_deadline(value: str) -> str:
    """Same Monday–Friday rule as notifier.business_days_after; no holiday calendar."""
    try:
        day = datetime.strptime(value[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        return ""
    remaining = 3
    while remaining:
        day += timedelta(days=1)
        if day.weekday() < 5:
            remaining -= 1
    return day.strftime("%Y-%m-%d %H:%M ET")


class Reader:
    def __init__(self, root: Path, data: Path | None = None):
        self.root = Path(root).resolve()
        self.data = Path(data).resolve() if data is not None else self.root / "backoffice/data"
        self.warnings: list[str] = []

    def safe(self, relative: str, *, base: Path | None = None) -> Path:
        base = self.root if base is None else base
        if base.is_symlink():
            raise Unavailable("Symlink root")
        parts = Path(relative).parts
        if not parts or Path(relative).is_absolute() or any(p in ("..", ".") for p in parts):
            raise Unavailable("Invalid relative path")
        current = base
        for part in parts:
            current = current / part
            if current.is_symlink():
                raise Unavailable("Symlinks are not served")
        if not current.resolve().is_relative_to(base.resolve()):
            raise Unavailable("Path left its root")
        return current

    def text(self, relative: str, *, base: Path | None = None) -> str:
        path = self.safe(relative, base=base)
        if not path.is_file() or path.stat().st_size > 2_000_000:
            raise Unavailable("File missing or too large")
        try:
            return path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise Unavailable("Unreadable text") from exc

    def document(self, relative: str) -> Document:
        return parse_document(self.text(relative), Path(relative).stem, relative)

    def _table(self, name, read):
        try:
            self.text(f"records/{name}.md")  # size/symlink policy before parser
            return [dict(row) for row in read(self.safe(f"records/{name}.md")).rows]
        except (Unavailable, OSError, UnicodeError, TableFormatError):
            self.warnings.append(f"records/{name}.md")
            return []

    @cached_property
    def state(self):
        return self._table("state", read_state)

    @cached_property
    def outbox(self):
        return self._table("outbox", read_outbox)

    @cached_property
    def stores(self):
        result = []
        try:
            folder = self.safe("stores")
            candidates = sorted(folder.iterdir()) if folder.is_dir() else []
        except (Unavailable, OSError):
            candidates = []
        for path in candidates:
            if not SLUG.fullmatch(path.name) or path.is_symlink() or not path.is_dir():
                continue
            try:
                index = self.document(f"stores/{path.name}/index.md")
                if index.meta.get("store", path.name) != path.name:
                    continue
                result.append({"slug": path.name, "title": index.meta.get("title", path.name), "language": index.meta.get("language", "es"), "simulated": index.meta.get("simulated", "no").lower() in ("yes", "true")})
            except Unavailable:
                continue
        return result

    def store(self, slug):
        if not SLUG.fullmatch(slug):
            raise Unavailable("Invalid store")
        return next((s for s in self.stores if s["slug"] == slug), None)

    def owner_pages(self, slug):
        if self.store(slug) is None:
            raise Unavailable("Unknown store")
        pages = []
        for name in PAGES:
            try:
                page = self.document(f"stores/{slug}/knowledge/{name}.md")
                if page.meta.get("store", slug) != slug:
                    continue
                if name == "structure" and self.app_store(slug) and not self.delivery(slug):
                    continue
                if page.status in ("confirmed", "approved") and (name != "structure" or page.status == "approved"):
                    pages.append(page)
            except Unavailable:
                continue
        return pages

    def app_store(self, slug):
        try:
            users = json.loads(self.text("users.json", base=self.data))
            return any(u.get("role")=="owner" and u.get("slug")==slug for u in users)
        except (Unavailable,ValueError,TypeError):
            return False

    def delivery(self, slug):
        """Approval is checked on the current plan and its published MD version."""
        if self.store(slug) is None:
            raise Unavailable("Unknown store")
        try:
            if self.app_store(slug):
                receipt = json.loads(self.text(f"delivery/{slug}.json", base=self.data))
                current_bytes = self.safe(f"stores/{slug}/knowledge/plan.md").read_bytes()
                if hashlib.sha256(current_bytes).hexdigest() != receipt.get("plan_sha256"):
                    return None
                for name, expected in receipt.get("files",{}).items():
                    if not name.startswith(f"stores/{slug}/deliverables/") or hashlib.sha256(self.safe(name).read_bytes()).hexdigest()!=expected:
                        return None
                if not receipt.get("files"):
                    return None
            current = self.document(f"stores/{slug}/knowledge/plan.md")
            if current.status != "approved" or current.meta.get("store", slug) != slug:
                return None
            folder = self.safe(f"stores/{slug}/deliverables")
            candidates = sorted(folder.glob("plan-*.md"), reverse=True)
            for path in candidates:
                if not re.fullmatch(r"plan-\d{4}-\d{2}-\d{2}\.md", path.name):
                    continue
                published = self.document(f"stores/{slug}/deliverables/{path.name}")
                if published.status != "approved" or published.meta.get("store", slug) != slug:
                    continue
                if any(current.meta.get(k) and published.meta.get(k) != current.meta[k] for k in ("version", "activity")):
                    continue
                date = path.stem.removeprefix("plan-")
                names = [f"plan-{date}.html", f"worksheets-{date}.xlsx", f"plan-{date}.md", f"required-roas-{date}.csv", f"structure-{date}.csv"]
                available = [name for name in names if self.safe(f"stores/{slug}/deliverables/{name}").is_file()]
                checklist = []
                in_part = False
                for line in published.body.splitlines():
                    if re.match(r"## 6[.\s]", line):
                        in_part = True
                    elif re.match(r"## [78][.\s]", line):
                        in_part = False
                    item = re.match(r"\s*[-*] \[([ xX])\] (.+)", line)
                    if in_part and item:
                        checklist.append({"done": item[1].lower() == "x", "html": markdown(item[2])})
                return {"page": published, "date": date, "files": available, "html": f"plan-{date}.html" if f"plan-{date}.html" in available else None, "workbook": f"worksheets-{date}.xlsx" if f"worksheets-{date}.xlsx" in available else None, "checklist": checklist}
        except (Unavailable, OSError, ValueError, TypeError):
            return None
        return None

    def delivery_file(self, slug, name):
        delivery = self.delivery(slug)
        if not delivery or name not in delivery["files"]:
            raise Unavailable("Artifact is not part of the approved delivery")
        path = self.safe(f"stores/{slug}/deliverables/{name}")
        if not path.is_file():
            raise Unavailable("Missing artifact")
        return path

    def owner(self, slug):
        store = self.store(slug)
        if store is None:
            raise Unavailable("Unknown store")
        pages, delivery = self.owner_pages(slug), self.delivery(slug)
        stages = []
        for stage in range(1, 6):
            group = [p for p in pages if PAGES[p.name][0] == stage]
            expected = 3 if stage == 1 else 1
            state = "pending"
            if len(group) == expected:
                state = "approved" if all(p.status == "approved" for p in group) else "confirmed"
            if stage == 4 and not group:
                try:
                    inputs = self.document(f"stores/{slug}/knowledge/structure.md")
                    if inputs.status == "confirmed" and inputs.meta.get("store", slug) == slug:
                        state = "confirmed"
                except Unavailable:
                    pass
            if stage == 5 and delivery:
                state = "approved"
            stages.append(state)
        active = next((i + 1 for i, value in enumerate(stages) if value == "pending"), None)
        return {"store": store, "pages": pages, "delivery": delivery, "stages": stages, "active_stage": active}

    def queue(self):
        rows = []
        for row in self.state:
            if row["job"] != "caro":
                continue
            notices = sorted(x["when"] for x in self.outbox if x["store"] == row["item"] and x["kind"] == "caro-new-plan")
            store = self.store(row["item"]) if SLUG.fullmatch(row["item"]) else None
            rows.append({**row, "title": store["title"] if store else row["item"], "due": review_deadline(notices[0]) if notices else "", "notice": notices[0] if notices else ""})
        return rows

    def runs(self):
        runs = []
        try:
            folder = self.safe("runs", base=self.data)
            candidates = [p for p in folder.glob("*.jsonl") if p.is_file() and not p.is_symlink()] if folder.is_dir() else []
            paths = sorted(candidates, key=lambda p: p.stat().st_mtime, reverse=True)[:20]
            for path in paths:
                if path.is_symlink() or not re.fullmatch(r"[\w.-]+\.jsonl", path.name):
                    continue
                # Bound display without changing or parsing agent instructions.
                with path.open("rb") as stream:
                    size = path.stat().st_size
                    stream.seek(max(0, size - 24000))
                    tail = stream.read().decode("utf-8", errors="replace")
                if size > 24000:
                    tail = tail.partition("\n")[2]
                events = []
                malformed = False
                for line in tail.splitlines():
                    try:
                        events.append(json.loads(line))
                    except ValueError:
                        malformed = True
                kinds = [event.get("type") for event in events if isinstance(event, dict)]
                last = kinds[-1] if kinds else None
                status = "done" if last == "turn.completed" else ("failed" if last in ("turn.failed", "error") else "unknown")
                runs.append({"id": path.stem, "status": status, "tail": tail, "truncated": size > 24000, "malformed": malformed})
        except (OSError, Unavailable):
            self.warnings.append("backoffice/data/runs/")
        return runs

    def control(self):
        state, outbox = self.state, self.outbox
        try:
            kill = self.text("records/kill-switch.md").splitlines()[0].strip()
            if kill not in ("run", "stop"):
                kill = "unknown"
        except (Unavailable, IndexError):
            kill = "unknown"
        try:
            learning = markdown(self.text("records/learning.md"))
        except Unavailable:
            learning = None
        runs = self.runs()
        return {"rows": state, "outbox": outbox, "kill": kill, "learning": learning, "runs": runs, "running": sum(row["status"] == "running" for row in state), "failed": sum(row["status"] == "failed" for row in state), "queued": sum(row["status"] == "queued" for row in outbox)}
