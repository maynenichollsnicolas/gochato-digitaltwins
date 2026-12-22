"""Read models for the owner home and the expert back office.

Everything here is derived from files the workflow already writes
(``records/state.md``, ``records/outbox.md``, ``backoffice/data/*``). Nothing
is written and no agent is started.
"""

from __future__ import annotations

from datetime import datetime

from backoffice.readmodels import Reader, Unavailable, review_deadline
from backoffice.review import ReviewStore

MONTHS = {"es": "ene feb mar abr may jun jul ago sep oct nov dic".split(), "en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()}
STAGES = {"es": ["Diagnóstico", "Objetivos", "ROAS", "Estructura", "Plan"], "en": ["Diagnosis", "Objectives", "ROAS", "Structure", "Plan"]}

# key → (es, en, tone). tone drives the pill style: action | progress | done | muted | alert
STATUS = {
    "to-review": ("Por revisar", "To review", "action"),
    "questions": ("Preguntas por aceptar", "Questions to accept", "action"),
    "applying": ("Aplicando tus cambios", "Applying your changes", "progress"),
    "preparing": ("Preparando el plan", "Preparing the plan", "progress"),
    "intake": ("En conversación", "In conversation", "muted"),
    "not-started": ("Sin iniciar", "Not started", "muted"),
    "delivered": ("Aprobado y entregado", "Approved and delivered", "done"),
    "blocked": ("Detenido", "Stopped", "alert"),
}

OWNER_STATUS = {
    "to-review": ("Caro está revisando tu plan", "Caro is reviewing your plan", "progress"),
    "questions": ("Caro está revisando tu plan", "Caro is reviewing your plan", "progress"),
    "applying": ("Caro está revisando tu plan", "Caro is reviewing your plan", "progress"),
    "preparing": ("Preparando tu plan", "Preparing your plan", "progress"),
    "intake": ("En conversación", "In conversation", "action"),
    "not-started": ("Lista para empezar", "Ready to start", "action"),
    "delivered": ("Tu plan está listo", "Your plan is ready", "done"),
    "blocked": ("En pausa", "Paused", "alert"),
}


def parse_when(value: str):
    try:
        return datetime.strptime((value or "")[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def pretty(value: str, lang: str = "es", time: bool = True) -> str:
    when = parse_when(value)
    if not when:
        return ""
    text = f"{when.day} {MONTHS[lang][when.month - 1]}"
    return f"{text} · {when:%H:%M}" if time else text


def _row(reader, slug):
    rows = [r for r in reader.state if r.get("item") == slug]
    return rows[-1] if rows else None


def case(service, slug, lang="es", reader=None):
    """One store's place in the workflow, seen from either lane."""
    reader = reader or Reader(service.repo.root)
    user = service.repo.require(slug)
    store = reader.store(slug) or {"title": user.get("company", slug), "slug": slug}
    row = _row(reader, slug)
    chat = service.public_state(slug)
    try:
        owner = reader.owner(slug)
    except Unavailable:
        owner = {"stages": ["pending"] * 5, "active_stage": 1, "delivery": None}
    review = None
    try:
        review = ReviewStore(service.repo).view(slug)
    except (Unavailable, OSError, ValueError):
        review = None

    job, status = (row or {}).get("job", ""), (row or {}).get("status", "")
    if status == "failed":
        key = "blocked"
    elif job == "caro" and status == "waiting":
        key = "questions" if review and review["questions"] else "to-review"
    elif job == "caro":
        key = "applying"
    elif job == "caro-review":
        # Caro's review is being applied; a failed or interrupted agent run must show as stopped, not as a chat.
        key = "blocked" if chat.get("can_retry") else "applying"
    elif job == "plan-assembly":
        key = "preparing"
    elif job == "me":
        key = "delivered" if owner.get("delivery") or status == "done" else "applying"
    elif chat.get("started") or job == "meta-setup":
        key = "intake"
    else:
        key = "not-started"
    if key == "intake" and chat.get("status") == "assembling":
        key = "preparing"

    notices = sorted(x["when"] for x in reader.outbox if x.get("store") == slug and x.get("kind") == "caro-new-plan")
    actions = review["actions"] if review else ReviewStore(service.repo).actions(slug)
    last = max([a.get("at", "") for a in actions] + [(row or {}).get("since", ""), user.get("created", "")])
    stages = owner.get("stages") or ["pending"] * 5
    done = sum(s != "pending" for s in stages)
    active = owner.get("active_stage") or (5 if key in ("delivered",) else None)
    label, label_en, tone = STATUS[key]
    olabel, olabel_en, otone = OWNER_STATUS[key]
    due = review_deadline(notices[0]) if notices and key in ("to-review", "questions", "applying") else ""
    return {
        "slug": slug,
        "title": store.get("title", slug),
        "owner_name": user.get("name", ""),
        "site": user.get("site", ""),
        "offering": user.get("offering", ""),
        "key": key,
        "label": label if lang == "es" else label_en,
        "tone": tone,
        "owner_label": olabel if lang == "es" else olabel_en,
        "owner_tone": otone,
        "needs_expert": key in ("to-review", "questions"),
        "has_plan": review is not None,
        "version": review["version"] if review else "",
        "rounds": sum(a.get("action") == "review" for a in actions),
        "approved": any(a.get("action") == "approve" for a in actions),
        "stages": stages,
        "stages_done": done if key != "delivered" else 5,
        "active_stage": active,
        "stage_name": STAGES[lang][(active or 5) - 1],
        "due": due,
        "due_pretty": pretty(due, lang),
        "received": pretty(notices[0], lang) if notices else "",
        "last": last,
        "last_pretty": pretty(last, lang),
        "started": bool(chat.get("started")),
        "delivered": key == "delivered",
    }


def all_cases(service, lang="es"):
    reader = Reader(service.repo.root)
    cases = []
    for user in service.repo.users():
        if user.get("role") != "owner":
            continue
        try:
            cases.append(case(service, user["slug"], lang, reader))
        except Unavailable:
            continue
    order = {"questions": 0, "to-review": 1, "applying": 2, "preparing": 3, "intake": 4, "not-started": 5, "blocked": 6, "delivered": 7}
    return sorted(cases, key=lambda c: (order[c["key"]], c["due"] or "9999", -(parse_when(c["last"]) or datetime.min).timestamp() if parse_when(c["last"]) else 0))


FILTERS = [
    ("all", "Todas", "All", None),
    ("action", "Por revisar", "To review", {"to-review", "questions"}),
    ("progress", "En curso", "In progress", {"applying", "preparing", "intake", "not-started"}),
    ("done", "Aprobadas", "Approved", {"delivered"}),
]


def expert_overview(service, lang="es"):
    cases = all_cases(service, lang)
    reader = Reader(service.repo.root)
    activity = []
    for c in cases:
        for a in ReviewStore(service.repo).actions(c["slug"]):
            verb = {"review": ("Enviaste comentarios", "You sent comments"), "approve": ("Aprobaste el plan", "You approved the plan"), "accept-questions": ("Aceptaste las preguntas", "You accepted the questions")}.get(a.get("action"), ("Actividad", "Activity"))
            n = len(a.get("comments", []))
            detail = ((f"{n} comentarios por parte" if lang == "es" else f"{n} section comments") if n else ("Comentario general" if lang == "es" else "General comment")) if a.get("action") == "review" else ""
            activity.append({"at": a.get("at", ""), "when": pretty(a.get("at", ""), lang), "title": verb[0] if lang == "es" else verb[1], "store": c["title"], "slug": c["slug"], "version": a.get("version", ""), "detail": detail, "kind": a.get("action")})
        for x in reader.outbox:
            if x.get("store") == c["slug"] and x.get("kind") == "caro-new-plan":
                activity.append({"at": x["when"], "when": pretty(x["when"], lang), "title": "Nuevo plan para revisar" if lang == "es" else "New plan to review", "store": c["title"], "slug": c["slug"], "version": "", "detail": "", "kind": "new"})
    activity.sort(key=lambda a: parse_when(a["at"]) or datetime.min, reverse=True)
    pending = [c for c in cases if c["needs_expert"]]
    next_due = min((c["due"] for c in pending if c["due"]), default="")
    counts = {
        "action": len(pending),
        "progress": sum(c["tone"] == "progress" or c["key"] in ("intake", "not-started") for c in cases),
        "done": sum(c["delivered"] for c in cases),
        "rounds": sum(c["rounds"] for c in cases),
        "all": len(cases),
    }
    return {"cases": cases, "pending": pending, "upcoming": [c for c in cases if c["key"] in ("preparing", "applying", "intake")], "activity": activity[:8], "counts": counts, "next_due": pretty(next_due, lang)}


def filter_cases(cases, key):
    for name, _, _, keys in FILTERS:
        if name == key:
            return [c for c in cases if keys is None or c["key"] in keys]
    return cases
