"""Local accounts, immutable onboarding, transcripts and run state. No agent logic."""

from contextlib import contextmanager
from datetime import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import unicodedata
import uuid
from zoneinfo import ZoneInfo

from backoffice.readmodels import SLUG, Unavailable


def now():
    return datetime.now(ZoneInfo("America/New_York"))


def timestamp():
    return now().strftime("%Y-%m-%d %H:%M:%S ET")


def atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise Unavailable("Symlink destination")
    descriptor, temporary = tempfile.mkstemp(prefix=".write-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def write_json(path, value):
    atomic(path, (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode())


def json_file(path, default):
    if not path.exists():
        return default
    if path.is_symlink():
        raise Unavailable("Symlink state")
    return json.loads(path.read_text(encoding="utf-8"))


@contextmanager
def lock(path, blocking=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        try:
            yield stream.fileno()
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


SECRET = re.compile(r"(?:\b(?:password|contraseña|api[_ -]?key|smtp[_ -]?(?:password|key)|clave de aplicación)\s*[:=]\s*\S+|\bsk-[A-Za-z0-9_-]{16,}|\bBearer\s+[A-Za-z0-9_.-]{16,})", re.I)

DEMO_PREFIX = "[Reloj de demo]"


def is_demo_notice(row):
    return row.get("subject", "").startswith(DEMO_PREFIX)


def clean_text(value, maximum=12000, multiline=True):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or "\x00" in value:
        raise ValueError("Revisa los campos: hay un valor vacío o demasiado largo. / Check the fields: a value is empty or too long.")
    if not multiline and any(c in value for c in "\r\n"):
        raise ValueError("Usa una sola línea. / Use a single line.")
    if SECRET.search(value):
        raise ValueError("Quita la contraseña o clave antes de continuar. No se guardó. / Remove the password or key before continuing. It was not saved.")
    return value


class Repository:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.data = self.root / "backoffice/data"

    def users(self):
        return json_file(self.data / "users.json", [])

    def user(self, slug):
        if not SLUG.fullmatch(slug):
            raise Unavailable("Invalid store")
        return next((u for u in self.users() if u.get("role") == "owner" and u.get("slug") == slug), None)

    def require(self, slug):
        user = self.user(slug)
        if not user:
            raise Unavailable("Store was not registered in this app")
        return user

    def register(self, fields):
        values = {key: clean_text(fields.get(key, ""), maximum, False) for key, maximum in (("name", 100), ("email", 254), ("company", 100), ("site", 300), ("offering", 240))}
        if not re.fullmatch(r"[^\s<>@]+@[^\s<>@]+\.[^\s<>@]+", values["email"]):
            raise ValueError("Revisa tu correo. / Check your email.")
        language = fields.get("language", "es")
        if language not in ("es", "en"):
            raise ValueError("Idioma no disponible. / Language unavailable.")
        slug = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", values["company"]).encode("ascii", "ignore").decode().lower()).strip("-")
        if not slug or len(slug) > 80 or slug == "bosque-chico":
            raise ValueError("Elige otro nombre para esta tienda de prueba. / Choose another name for this test store.")
        simulated = str(fields.get("simulated", "no")).lower() in ("true", "yes", "on", "1")
        with lock(self.data / "locks/registration.lock"):
            users = self.users()
            existing = next((u for u in users if u.get("slug") == slug), None)
            if existing:
                if existing["site"].casefold().rstrip("/") == values["site"].casefold().rstrip("/") and existing["email"].casefold() == values["email"].casefold():
                    return existing
                raise FileExistsError("Este nombre corresponde a otra tienda. / This name belongs to another store.")
            parent = self.root / "stores"
            if parent.is_symlink():
                raise Unavailable("Unsafe stores folder")
            folder = parent / slug
            if folder.exists() or folder.is_symlink():
                raise FileExistsError("La tienda ya existe fuera de este registro. / The store already exists outside this registration.")
            date = now().date().isoformat()
            source = f"form-{date}-onboarding.md"
            user = {**values, "role": "owner", "slug": slug, "language": language, "simulated": simulated, "created": timestamp()}
            folder.mkdir(parents=True)
            for child in ("sources", "knowledge", "deliverables", "review", f"runs/{date}"):
                (folder / child).mkdir(parents=True, exist_ok=True)
            (folder / "sources" / source).write_text(f"# {values['company']} · onboarding · {date}\n\nname: {values['name']}\nemail: {values['email']}\nstore: {values['company']}\nsite-or-instagram: {values['site']}\nsells: {values['offering']}\nlanguage: {language}\nsimulated: {'yes' if simulated else 'no'}\n", encoding="utf-8")
            (folder / "index.md").write_text(f"---\ntitle: {values['company']}\nstore: {slug}\nlanguage: {language}\nsimulated: {'yes' if simulated else 'no'}\ncreated: {date}\nupdated: {date}\n---\n\n{values['offering']} · {values['site']}\n\nWaiting for the owner to open the chat.\n\n## Pages\n\n## Sources\n\n- [sources/{source}](sources/{source}) · {date} · onboarding\n\n## Runs\n\n- runs/{date}/ · {date} · registered\n", encoding="utf-8")
            (folder / "log.md").write_text(f"# {values['company']} · activity log\n\n## [{timestamp()}] {date}-backoffice-1 | back office | Owner completed onboarding\n- read: owner's registration form\n- wrote: sources/{source}; index.md; log.md\n- next: meta-setup, waiting for Chat\n", encoding="utf-8")
            write_json(self.data / "users.json", users + [user])
            return user

    def state(self, slug):
        self.require(slug)
        return json_file(self.data / f"chat/{slug}.json", {"status": "new", "session_id": None, "queue": [], "current": None, "gates": {}, "metrics": [], "error": ""})

    def update(self, slug, **values):
        with lock(self.data / f"locks/state-{slug}.lock"):
            state = self.state(slug)
            state.update(values)
            write_json(self.data / f"chat/{slug}.json", state)
            if "session_id" in values or "agent_sessions" in values:
                with lock(self.data / "locks/sessions.lock"):
                    sessions = json_file(self.data / "sessions.json", {})
                    sessions[slug] = {**sessions.get(slug,{}), **values.get('agent_sessions',{})}
                    if 'session_id' in values:
                        sessions[slug]['meta-setup']=values['session_id']
                    write_json(self.data / "sessions.json", sessions)
            return state

    def messages(self, slug):
        self.require(slug)
        path = self.data / f"transcripts/{slug}.jsonl"
        if not path.exists():
            return []
        if path.is_symlink():
            raise Unavailable("Unsafe transcript")
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]

    def append(self, slug, who, body, message_id=None, **extra):
        self.require(slug)
        with lock(self.data / f"locks/transcript-{slug}.lock"):
            message_id = message_id or uuid.uuid4().hex
            existing = next((m for m in self.messages(slug) if m["id"] == message_id), None)
            if existing:
                return existing
            message = {"id": message_id, "who": who, "body": body, "at": timestamp(), "cards": [], **extra}
            path = self.data / f"transcripts/{slug}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(message, ensure_ascii=False) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            return message

    def upload(self, slug, name, body):
        self.require(slug)
        if len(body) > 10_000_000:
            raise ValueError("La imagen debe pesar menos de 10 MB. / Image must be smaller than 10 MB.")
        extension = ".png" if body.startswith(b"\x89PNG\r\n\x1a\n") else (".jpg" if body.startswith(b"\xff\xd8\xff") else (".webp" if body[:4] == b"RIFF" and body[8:12] == b"WEBP" else ""))
        if not extension:
            raise ValueError("Usa una imagen PNG, JPG o WebP. / Use PNG, JPG or WebP.")
        identifier = uuid.uuid4().hex
        filename = identifier + extension
        atomic(self.data / f"uploads/{slug}/{filename}", body)
        with lock(self.data / f"locks/state-{slug}.lock"):
            state = self.state(slug)
            item = {"id": identifier, "filename": filename, "name": Path(name).name[:120], "sha256": hashlib.sha256(body).hexdigest(), "date": now().date().isoformat()}
            state.setdefault("uploads", []).append(item)
            write_json(self.data / f"chat/{slug}.json", state)
        return {"id": identifier, "name": item["name"]}

    def commit_uploads(self, slug, identifiers):
        items = {item["id"]: item for item in self.state(slug).get("uploads", [])}
        if any(identifier not in items for identifier in identifiers):
            raise ValueError("Archivo no disponible para esta tienda. / File unavailable for this store.")
        paths = []
        for identifier in identifiers:
            item = items[identifier]
            relative = f"stores/{slug}/runs/{item['date']}/uploads/{item['filename']}"
            target = self.root / relative
            data = (self.data / f"uploads/{slug}/{item['filename']}").read_bytes()
            if hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise Unavailable("Upload changed")
            if target.exists():
                if target.read_bytes() != data:
                    raise Unavailable("Uploaded image collision")
            else:
                atomic(target, data)
                with (self.root / f"stores/{slug}/log.md").open("a") as stream:
                    stream.write(f"\n## [{timestamp()}] {item['date']}-backoffice-{identifier[:8]} | back office | Owner attached an image\n- read: owner's image, unchanged\n- wrote: runs/{item['date']}/uploads/{item['filename']}\n- next: meta-setup\n")
            paths.append(relative)
        return paths


def hashes(folder):
    result = {}
    if folder.is_symlink():
        raise Unavailable("Symlink folder")
    if folder.exists():
        for path in folder.rglob("*"):
            if path.is_symlink():
                raise Unavailable("Symlink in workspace")
            if path.is_file():
                result[str(path.relative_to(folder))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result
