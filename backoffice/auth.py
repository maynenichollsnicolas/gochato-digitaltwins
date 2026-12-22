"""Local accounts and sessions for the three back-office lanes.

Three kinds of account share one login at ``/``:

- ``owner``  · a store owner; may open only the stores listed on the account.
- ``expert`` · the expert behind a digital twin (Caro); reviews plans.
- ``admin``  · Nicolás; sees everything, including the control room.

Passwords are stored as salted PBKDF2-SHA256 hashes in
``backoffice/data/accounts.json``. The session cookie is an HMAC-signed value;
the signing key lives in ``backoffice/data/session-secret`` and never leaves the
data folder. This is a local demo login on 127.0.0.1, not a production identity
system: there is no rate limiting, password reset or multi-factor step.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from pathlib import Path

from backoffice.runtime import json_file, lock, timestamp, write_json

ROLES = ("owner", "expert", "admin")
COOKIE = "gochato-session"
MAX_AGE = 60 * 60 * 24 * 14
ITERATIONS = 240_000
EMAIL = re.compile(r"[^\s<>@]+@[^\s<>@]+\.[^\s<>@]+")

# Seeded on first start. Login identifiers only: nothing is ever emailed to them.
SEED_STAFF = (
    {"email": "admin@example.test", "name": "Nicolás", "role": "admin"},
    {"email": "expert@example.test", "name": "Caro", "role": "expert", "expert": "caro"},
)


def _hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS).hex()


def normal(email: str) -> str:
    return (email or "").strip().casefold()


class Accounts:
    def __init__(self, repo):
        self.repo = repo
        self.path = repo.data / "accounts.json"
        self.lock = repo.data / "locks/accounts.lock"

    # ------------------------------------------------------------------ store
    def all(self) -> list[dict]:
        return json_file(self.path, [])

    def get(self, email: str) -> dict | None:
        key = normal(email)
        return next((a for a in self.all() if a["email"] == key), None)

    def public(self, account: dict | None) -> dict | None:
        if not account:
            return None
        return {k: account.get(k) for k in ("email", "name", "role", "stores", "expert")}

    def _save(self, accounts):
        write_json(self.path, accounts)

    def create(self, email, name, role, password, stores=()):
        if role not in ROLES:
            raise ValueError("Rol no disponible / Unknown role")
        key = normal(email)
        if not EMAIL.fullmatch(key):
            raise ValueError("Revisa tu correo. / Check your email.")
        if len(password or "") < 8:
            raise ValueError("La contraseña debe tener al menos 8 caracteres. / Password needs at least 8 characters.")
        with lock(self.lock):
            accounts = self.all()
            if any(a["email"] == key for a in accounts):
                raise FileExistsError("Ya existe una cuenta con ese correo. Inicia sesión. / An account with that email exists. Sign in.")
            salt = secrets.token_hex(16)
            account = {"email": key, "name": name.strip()[:100] or key, "role": role, "stores": list(stores), "salt": salt, "hash": _hash(password, salt), "created": timestamp()}
            if role == "expert":
                account["expert"] = "caro"
            self._save(accounts + [account])
            return account

    def add_store(self, email, slug):
        with lock(self.lock):
            accounts = self.all()
            for a in accounts:
                if a["email"] == normal(email) and slug not in a.setdefault("stores", []):
                    a["stores"].append(slug)
            self._save(accounts)

    def set_password(self, email, password):
        if len(password or "") < 8:
            raise ValueError("La contraseña debe tener al menos 8 caracteres.")
        with lock(self.lock):
            accounts = self.all()
            account = next((a for a in accounts if a["email"] == normal(email)), None)
            if not account:
                raise KeyError(email)
            account["salt"] = secrets.token_hex(16)
            account["hash"] = _hash(password, account["salt"])
            self._save(accounts)

    def verify(self, email, password) -> dict | None:
        account = self.get(email)
        if not account:
            _hash(password or "", "00" * 16)  # similar timing for unknown emails
            return None
        if hmac.compare_digest(_hash(password or "", account["salt"]), account["hash"]):
            return account
        return None

    # ------------------------------------------------------------- seed/sync
    def ensure(self):
        """Create staff accounts once and give every registered owner an account.

        New demo accounts get one shared demo password, written next to the
        accounts in ``data/demo-accounts.md`` (never printed or logged).
        """
        with lock(self.lock):
            accounts = self.all()
            known = {a["email"]: a for a in accounts}
            created = []
            password_file = self.repo.data / "demo-accounts.md"
            password = None
            if password_file.is_file():
                match = re.search(r"Contraseña demo: `([^`]+)`", password_file.read_text(encoding="utf-8"))
                password = match[1] if match else None
            password = password or ("gochato-" + secrets.token_hex(3))

            def add(email, name, role, stores=(), expert=None):
                salt = secrets.token_hex(16)
                account = {"email": normal(email), "name": name, "role": role, "stores": list(stores), "salt": salt, "hash": _hash(password, salt), "created": timestamp(), "seeded": True}
                if expert:
                    account["expert"] = expert
                accounts.append(account)
                known[account["email"]] = account
                created.append(account)

            for staff in SEED_STAFF:
                if staff["email"] not in known:
                    add(staff["email"], staff["name"], staff["role"], expert=staff.get("expert"))
            for user in self.repo.users():
                if user.get("role") != "owner" or not user.get("email"):
                    continue
                key = normal(user["email"])
                if key in known:
                    if known[key]["role"] == "owner" and user["slug"] not in known[key].setdefault("stores", []):
                        known[key]["stores"].append(user["slug"])
                else:
                    add(key, user.get("name") or key, "owner", [user["slug"]])
            self._save(accounts)
            if created or not password_file.is_file():
                seeded = [a for a in accounts if a.get("seeded")]
                lines = ["# Cuentas demo del back office", "", "Archivo local (backoffice/data no se versiona). Todas las cuentas creadas", "automáticamente comparten esta contraseña; cámbiala con", "`python3 -m backoffice.auth set-password CORREO`.", "", f"Contraseña demo: `{password}`", "", "| Correo | Rol | Tiendas |", "|---|---|---|"]
                for a in seeded:
                    lines.append(f"| {a['email']} | {a['role']} | {', '.join(a.get('stores', [])) or '—'} |")
                password_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # --------------------------------------------------------------- session
    def _secret(self) -> bytes:
        path = self.repo.data / "session-secret"
        if not path.is_file():
            path.write_text(secrets.token_hex(32), encoding="utf-8")
            path.chmod(0o600)
        return path.read_text(encoding="utf-8").strip().encode()

    def token(self, account) -> str:
        payload = base64.urlsafe_b64encode(json.dumps({"e": account["email"], "t": int(time.time())}).encode()).decode()
        signature = hmac.new(self._secret(), payload.encode(), hashlib.sha256).hexdigest()
        return f"{payload}.{signature}"

    def from_token(self, token: str | None) -> dict | None:
        if not token or "." not in token:
            return None
        payload, signature = token.rsplit(".", 1)
        expected = hmac.new(self._secret(), payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None
        try:
            data = json.loads(base64.urlsafe_b64decode(payload.encode()))
        except ValueError:
            return None
        if time.time() - data.get("t", 0) > MAX_AGE:
            return None
        return self.get(data.get("e", ""))


def home_for(account) -> str:
    return {"owner": "/app", "expert": "/expert", "admin": "/admin"}.get((account or {}).get("role"), "/")


_SLUG_ROUTES = re.compile(r"^/(?:api/chat|chat|office/plan|office/download|app/w)/([a-z0-9][a-z0-9-]*)")


def allowed(account, path: str) -> bool:
    """Which lane may open which path. Admin may open everything."""
    role = account["role"]
    if role == "admin":
        return True
    if role == "owner":
        if path in ("/app", "/app/") or path.startswith(("/app/twins", "/account")):
            return True
        match = _SLUG_ROUTES.match(path)
        return bool(match and match[1] in account.get("stores", []))
    if role == "expert":
        if path.startswith(("/expert", "/api/review/", "/review/", "/account")):
            return True
        if re.match(r"^/api/chat/[a-z0-9-]+/retry$", path):  # the review composer's retry button
            return True
        return path.startswith("/office/plan/")
    return False


def main(argv=None):
    import argparse
    import getpass
    from backoffice.runtime import Repository

    parser = argparse.ArgumentParser(description="GoChato local accounts")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    setpw = sub.add_parser("set-password")
    setpw.add_argument("email")
    args = parser.parse_args(argv)
    accounts = Accounts(Repository(Path(__file__).resolve().parent.parent))
    accounts.ensure()
    if args.command == "list":
        for a in accounts.all():
            print(f"{a['email']:40} {a['role']:7} {', '.join(a.get('stores', []))}")
    else:
        password = getpass.getpass("Nueva contraseña: ")
        accounts.set_password(args.email, password)
        print("Contraseña actualizada.")


if __name__ == "__main__":
    main()
