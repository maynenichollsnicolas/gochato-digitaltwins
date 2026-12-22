"""Isolated fictional v2 stores for HTTP tests and temporary visual QA."""

from pathlib import Path

from openpyxl import Workbook


def put(root, path, text):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def page(slug, title, status, body, kind="store-profile", version="1"):
    return f"---\ntitle: {title}\nstore: {slug}\ntype: {kind}\nstatus: {status}\nversion: {version}\nactivity: 2026-11-25-caro-review-1\nupdated: 2026-11-25\n---\n\n{body}\n"


def make_fixture(root: Path):
    put(root, "records/state.md", "# Fixture\n\n| item | job | status | result | decision |\n|---|---|---|---|---|\n| legacy-private | me | done | preserved legacy | yes |\n\n## v2\n\n| item | job | status | since | result | decision |\n|---|---|---|---|---|---|\n| tienda-nueva | caro | waiting | 2026-11-25 10:00 ET | Plan nuevo listo para revisar |  |\n| tienda-lista | me | done | 2026-11-25 11:00 ET | Entrega aprobada de prueba | yes |\n| otra-tienda | meta-setup | running | 2026-11-25 12:00 ET | ADMIN_PRIVATE |  |\n")
    put(root, "records/outbox.md", "# Outbox\n\n| when | to | store | kind | subject | body | status |\n|---|---|---|---|---|---|---|\n| 2026-11-25 10:00 ET | caro | tienda-nueva | caro-new-plan | Plan para revisar | Revisa el plan de la tienda nueva. | queued |\n| 2026-11-25 11:00 ET | owner | tienda-lista | plan-ready | Tu plan está listo | MAIL_PRIVATE | sent |\n")
    put(root, "records/kill-switch.md", "run\n\n# Fixture\n")
    put(root, "records/learning.md", "# Aprendizaje\n\n| Etapa | Resultado |\n|---|---|\n| 1 | Dato de prueba |\n")
    for slug, title in (("tienda-nueva", "Tienda Nueva"), ("tienda-lista", "Tienda Lista"), ("otra-tienda", "Otra Tienda")):
        put(root, f"stores/{slug}/index.md", f"---\ntitle: {title}\nstore: {slug}\nlanguage: es\nsimulated: yes\n---\n")
        for key in ("store-profile", "sales-process", "meta-baseline", "objectives", "required-roas", "structure"):
            state = "approved" if slug == "tienda-lista" else ("draft" if key in ("objectives", "required-roas") else "confirmed")
            body = f"# {title}\n\nDefinición de muestra de **{key}**.\n\n| Dato | Valor |\n|---|---|\n| Tipo | Ejemplo simulado |\n"
            if key == "structure":
                body += "\nSTRUCTURE_PRIVATE_UNTIL_APPROVED\n"
            put(root, f"stores/{slug}/knowledge/{key}.md", page(slug, f"{title}: {key}", state, body, key))
        put(root, f"stores/{slug}/knowledge/caro-brief.md", page(slug, "Brief privado", "approved", "CARO_PRIVATE_BRIEF"))
        put(root, f"stores/{slug}/sources/form-2026-11-25-onboarding.md", "PRIVATE_SOURCE_CONTENT")
    body = "# Plan de Tienda Lista\n\nPLAN_APPROVED_CONTENT\n\n## 1. Tu tienda\n\nEste es un ejemplo simulado.\n\n## 6. Qué armar, paso a paso\n\n- [ ] Revisa tu hoja de trabajo.\n- [x] Lee tu plan aprobado.\n\n## 7. Seguimiento\n\nVuelve a tus definiciones.\n\n## 8. Alcance\n\nCaso ficticio para probar la app.\n"
    approved = page("tienda-lista", "Plan aprobado de Tienda Lista", "approved", body, "plan")
    put(root, "stores/tienda-lista/knowledge/plan.md", approved)
    put(root, "stores/tienda-lista/deliverables/plan-2026-11-25.md", approved)
    put(root, "stores/tienda-lista/deliverables/plan-2026-11-25.html", "<!doctype html><html lang='es'><head><meta charset='utf-8'><link rel='stylesheet' href='/design-system/index.css'></head><body><article class='gc-card'><h1 class='gc-h1'>Plan aprobado de Tienda Lista</h1><p>HTML_PUBLICADO_LISTA · Ejemplo simulado</p><h2 class='gc-h2'>Tu siguiente paso</h2><p>Revisa tu hoja de trabajo.</p></article></body></html>")
    put(root, "stores/tienda-lista/deliverables/required-roas-2026-11-25.csv", "tipo,valor\nfixture,1\n")
    put(root, "stores/tienda-lista/deliverables/structure-2026-11-25.csv", "campaña,estado\nEjemplo,simulado\n")
    workbook = Workbook()
    workbook.active.title = "Ejemplo"
    workbook.active.append(["Tienda simulada", "Tienda Lista"])
    workbook.save(root / "stores/tienda-lista/deliverables/worksheets-2026-11-25.xlsx")
    workbook.close()
    put(root, "stores/tienda-nueva/knowledge/plan.md", page("tienda-nueva", "Borrador privado", "draft", "PLAN_PRIVATE_DRAFT", "plan"))
    put(root, "stores/tienda-nueva/deliverables/plan-2026-11-25.html", "UNAPPROVED_HTML_MUST_NOT_LEAK")
    put(root, "backoffice/data/runs/run-fixture.jsonl", '{"type":"thread.started"}\n{"type":"turn.completed"}\n')
    return root


def preview_app():
    from backoffice.app import create_app
    return create_app(Path(__file__).resolve().parents[1] / ".qa/phase1-preview")
