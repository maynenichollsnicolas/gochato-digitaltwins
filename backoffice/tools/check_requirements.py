#!/usr/bin/env python3
"""Check the local Mac prerequisites. Secrets are read only from the environment."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import parseaddr
import importlib
import os
from pathlib import Path
import shutil
import smtplib
import ssl
import subprocess
import sys
import tempfile

SMTP_NAMES = (
    "GOCHATO_SMTP_HOST", "GOCHATO_SMTP_PORT", "GOCHATO_SMTP_USER",
    "GOCHATO_SMTP_PASSWORD", "GOCHATO_MAIL_FROM",
)


def email_address(value: str) -> str:
    name, address = parseaddr(value)
    if name or address != value or any(c in value for c in "\r\n\x00,; ") or "@" not in address:
        raise ValueError("Usa una sola dirección de correo, sin nombre ni saltos de línea.")
    local, domain = address.rsplit("@", 1)
    if not local or not domain or "." not in domain:
        raise ValueError("La dirección de correo está incompleta.")
    return address


@dataclass(frozen=True)
class SMTPConfig:
    host: str
    port: int
    user: str = field(repr=False)
    password: str = field(repr=False)
    sender: str

    @classmethod
    def from_environment(cls) -> SMTPConfig:
        if any(not os.environ.get(name, "").strip() for name in SMTP_NAMES):
            raise ValueError("Faltan variables SMTP; revisa sus nombres arriba.")
        host = os.environ["GOCHATO_SMTP_HOST"]
        if any(c.isspace() or c == "\x00" for c in host) or "://" in host:
            raise ValueError("GOCHATO_SMTP_HOST debe ser un nombre de servidor.")
        try:
            port = int(os.environ["GOCHATO_SMTP_PORT"])
        except ValueError:
            raise ValueError("GOCHATO_SMTP_PORT debe ser un número entre 1 y 65535.") from None
        if not 1 <= port <= 65535:
            raise ValueError("GOCHATO_SMTP_PORT debe estar entre 1 y 65535.")
        sender = email_address(os.environ["GOCHATO_MAIL_FROM"])
        return cls(host, port, os.environ["GOCHATO_SMTP_USER"], os.environ["GOCHATO_SMTP_PASSWORD"], sender)


def send_test_email(config: SMTPConfig, recipient: str) -> None:
    """Exactly one plain-text test, mandatory verified STARTTLS, no retries."""
    recipient = email_address(recipient)
    message = EmailMessage()
    message["From"] = config.sender
    message["To"] = recipient
    message["Subject"] = "Prueba de correo de GoChato"
    message.set_content(
        "Hola. Este es el único correo de prueba de esta ejecución del chequeo de GoChato.\n\n"
        "El servidor aceptó el envío mediante una conexión cifrada con STARTTLS. "
        "Confirma su llegada en tu bandeja de entrada o spam.\n\n"
        "La guía visual local está en http://localhost:8000/styleguide.\n"
    )
    with smtplib.SMTP(config.host, config.port, timeout=15) as server:
        server.ehlo()
        server.starttls(context=ssl.create_default_context())
        server.ehlo()
        server.login(config.user, config.password)
        server.send_message(message)


def command_works(command: list[str]) -> bool:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=15)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def chatgpt_login() -> bool:
    executable = shutil.which("codex")
    if not executable:
        return False
    try:
        result = subprocess.run([executable, "login", "status"], capture_output=True, text=True, timeout=15)
        output = (result.stdout + result.stderr).lower()
        return result.returncode == 0 and "logged in" in output and "chatgpt" in output
    except (OSError, subprocess.TimeoutExpired):
        return False


def package_works(name: str) -> bool:
    try:
        importlib.import_module(name)
        return True
    except Exception:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--email-to", metavar="CORREO", help="Enviar exactamente un correo de prueba a esta dirección.")
    choice.add_argument("--skip-email", action="store_true", help="Diagnóstico sin enviar; no completa la aceptación SMTP.")
    args = parser.parse_args(argv)
    outcomes = []

    def report(ok: bool, label: str) -> None:
        outcomes.append(ok)
        print(f"{'OK' if ok else 'FALTA'} · {label}")

    report(sys.version_info >= (3, 10), f"Python 3.10+ (actual: {sys.version.split()[0]})")
    report(chatgpt_login(), "codex CLI con sesión de ChatGPT; usa codex login si falta")
    pandoc = shutil.which("pandoc")
    if not pandoc:
        bundled_pandoc = Path(__file__).resolve().parents[1] / ".tools/bin/pandoc"
        pandoc = str(bundled_pandoc) if bundled_pandoc.is_file() else None
    report(bool(pandoc and command_works([pandoc, "--version"])), "pandoc disponible y ejecutable")
    soffice = shutil.which("soffice")
    if not soffice:
        candidates = (
            Path(__file__).resolve().parents[1] / ".tools/bin/soffice",
            Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"),
            Path.home() / "Applications/LibreOffice.app/Contents/MacOS/soffice",
        )
        soffice = next((str(candidate) for candidate in candidates if candidate.is_file()), None)
    data = Path(__file__).resolve().parents[1] / "data"
    if soffice:
        # LibreOffice's profile stays inside backoffice/, even on its first run.
        with tempfile.TemporaryDirectory(prefix="check-libreoffice-", dir=data) as profile:
            office_ok = command_works([soffice, f"-env:UserInstallation={Path(profile).as_uri()}", "--headless", "--version"])
    else:
        office_ok = False
    report(office_ok, "LibreOffice / soffice disponible y ejecutable")
    for name in ("openpyxl", "fastapi", "jinja2", "uvicorn", "httpx", "markdown_it"):
        report(package_works(name), f"{name} importable en este Python")
    for name in SMTP_NAMES:
        report(bool(os.environ.get(name, "").strip()), f"{name} definida (valor oculto)")
    config = None
    try:
        config = SMTPConfig.from_environment()
        report(True, "Configuración SMTP válida para STARTTLS")
    except ValueError as exc:
        report(False, str(exc))
    if args.skip_email or not args.email_to:
        print("OMITIDO · correo de prueba en esta ejecución; --email-to CORREO enviaría uno nuevo.")
        email_complete = False
    elif config is None:
        report(False, "No se envió correo: faltan ajustes SMTP válidos")
        email_complete = False
    else:
        try:
            send_test_email(config, args.email_to)
            report(True, "Un correo aceptado por SMTP; verifica su llegada en tu bandeja o spam")
            email_complete = True
        except ValueError as exc:
            report(False, str(exc))
            email_complete = False
        except Exception as exc:
            # Do not print server responses: they can contain credentials.
            report(False, f"Prueba SMTP: {type(exc).__name__}; detalle oculto, sin reintento automático")
            email_complete = False
    if not all(outcomes):
        print("Chequeo incompleto: resuelve los puntos FALTA. No se guardaron credenciales.")
        return 1
    if not email_complete:
        print("Requisitos locales listos. No se probó el correo en esta ejecución; si ya confirmaste su recepción, no necesitas reenviarlo.")
        return 2
    print("Chequeo completo. Confirma también la recepción del correo.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
