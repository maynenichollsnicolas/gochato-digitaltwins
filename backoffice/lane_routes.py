"""Login and the three lanes: store owner (/app), expert (/expert), admin (/admin)."""

from __future__ import annotations

from urllib.parse import parse_qs, quote, urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from backoffice.auth import COOKIE, MAX_AGE, home_for
from backoffice.lanes import FILTERS, all_cases, case, expert_overview, filter_cases
from backoffice.orchestrator import AgentError
from backoffice.readmodels import Unavailable
from backoffice.runtime import clean_text


def safe_next(value: str) -> str:
    """Only same-site paths survive a login redirect."""
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return ""
    return value


def legacy_destination(account, path, query):
    """Old role-switcher URLs (still linked from emails) → the account's lane."""
    q = {k: v[-1] for k, v in parse_qs(query).items()}
    store = q.get("store", "")
    if account["role"] == "expert" and path in ("/office", "/workspace") and q.get("role") == "caro":
        return f"/expert/reviews/{store}" if store else "/expert"
    if account["role"] == "owner" and path in ("/office", "/workspace", "/experts"):
        if store and store in account.get("stores", []):
            return f"/app/w/{store}"
        return "/app"
    return None


def add_lane_routes(app, templates, service, context):
    accounts = app.state.accounts

    def page(request, name, lang, role, **values):
        data = context(lang, role)
        data.update(values)
        data["csrf"] = app.state.csrf
        data["account"] = getattr(request.state, "account", None)
        return templates.TemplateResponse(request=request, name=name, context=data)

    async def form(request):
        body = (await request.body()).decode()
        if len(body) > 20000:
            raise HTTPException(413, "Formulario demasiado largo / Form too long")
        values = {k: v[-1] for k, v in parse_qs(body, keep_blank_values=True).items()}
        origin = request.headers.get("origin")
        if request.headers.get("sec-fetch-site") == "cross-site" or (origin and origin != str(request.base_url).rstrip("/")):
            raise HTTPException(403, "Solicitud desde otro sitio / Cross-site request")
        return values

    def lang_of(request, account=None):
        lang = request.query_params.get("lang") or request.cookies.get("gochato-lang") or "es"
        return lang if lang in ("es", "en") else "es"

    def login_response(account, destination):
        response = RedirectResponse(destination or home_for(account), status_code=303)
        response.set_cookie(COOKIE, accounts.token(account), max_age=MAX_AGE, httponly=True, samesite="lax", path="/")
        return response

    # ----------------------------------------------------------------- login
    @app.get("/", include_in_schema=False, response_class=HTMLResponse)
    def login_page(request: Request, next: str = ""):
        account = getattr(request.state, "account", None)
        if account:
            return RedirectResponse(home_for(account), status_code=303)
        return page(request, "login.html", lang_of(request), "owner", next=safe_next(next), error="", email="")

    @app.post("/login", include_in_schema=False)
    async def login(request: Request):
        values = await form(request)
        lang = values.get("lang") if values.get("lang") in ("es", "en") else "es"
        account = accounts.verify(values.get("email", ""), values.get("password", ""))
        if not account:
            response = page(request, "login.html", lang, "owner", next=safe_next(values.get("next", "")), email=values.get("email", "")[:254], error=("Correo o contraseña incorrectos." if lang == "es" else "Incorrect email or password."))
            response.status_code = 401
            return response
        return login_response(account, safe_next(values.get("next", "")))

    @app.post("/logout", include_in_schema=False)
    async def logout(request: Request):
        await form(request)
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie(COOKIE, path="/")
        return response

    @app.get("/logout", include_in_schema=False)
    def logout_get():
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie(COOKIE, path="/")
        return response

    # ----------------------------------------------------------------- owner
    def owner_cases(account, lang):
        result = []
        for slug in account.get("stores", []):
            try:
                result.append(case(service, slug, lang))
            except Unavailable:
                continue
        return result

    @app.get("/app", response_class=HTMLResponse)
    def owner_home(request: Request):
        account = request.state.account
        lang = lang_of(request)
        cases = owner_cases(account, lang) if account["role"] == "owner" else []
        return page(request, "owner_home.html", lang, "owner", cases=cases, active="home")

    @app.get("/app/twins", response_class=HTMLResponse)
    def twins(request: Request, store: str = "", error: str = ""):
        account = request.state.account
        lang = lang_of(request)
        cases = owner_cases(account, lang) if account["role"] == "owner" else []
        unstarted = [c for c in cases if not c["started"]]
        return page(request, "twins.html", lang, "owner", cases=cases, unstarted=unstarted, focus=store, active="twins", error=error[:300])

    @app.post("/app/twins/caro/start")
    async def start_twin(request: Request):
        account = request.state.account
        values = await form(request)
        lang = values.get("lang") if values.get("lang") in ("es", "en") else "es"
        slug = values.get("store", "")
        if values.get("_csrf") != app.state.csrf:
            raise HTTPException(403, "Actualiza la página / Refresh the page")
        if slug == "__new__":
            try:
                fields = {"name": account["name"], "email": account["email"], "company": values.get("company", ""), "site": values.get("site", ""), "offering": values.get("offering", ""), "language": lang, "simulated": values.get("simulated", "")}
                user = service.repo.register(fields)
            except (ValueError, FileExistsError, Unavailable) as error:
                return RedirectResponse(f"/app/twins?error={quote(str(error))}#nueva-tienda", status_code=303)
            slug = user["slug"]
            accounts.add_store(account["email"], slug)
            app.state.notifier.enable(slug)
        elif account["role"] != "admin" and slug not in account.get("stores", []):
            raise HTTPException(404, "Tienda no disponible / Store unavailable")
        try:
            service.start(slug)
        except AgentError as error:
            return RedirectResponse(f"/app/twins?error={quote(str(error))}", status_code=303)
        return RedirectResponse(f"/app/w/{slug}", status_code=303)

    @app.get("/app/w/{slug}", response_class=HTMLResponse)
    def owner_workspace(request: Request, slug: str, artifact: str = ""):
        from backoffice.workflow_routes import live_workspace
        lang = lang_of(request)
        try:
            ws = live_workspace(service, slug, lang)
        except Unavailable:
            raise HTTPException(404, "Tienda no disponible / Store unavailable") from None
        if not ws["state"].get("started"):
            return RedirectResponse(f"/app/twins?store={slug}", status_code=303)
        if artifact:
            if artifact not in {a["id"] for a in ws["artifacts"]}:
                raise HTTPException(404, "Documento no disponible / Document unavailable")
            ws["initial"] = artifact
        ws["case"] = case(service, slug, lang)
        return page(request, "workspace.html", lang, "owner", ws=ws, shell="owner")

    # ---------------------------------------------------------------- expert
    @app.get("/expert", response_class=HTMLResponse)
    def expert_home(request: Request):
        lang = lang_of(request)
        return page(request, "expert_overview.html", lang, "caro", overview=expert_overview(service, lang), active="overview")

    @app.get("/expert/reviews", response_class=HTMLResponse)
    def expert_reviews(request: Request, status: str = "all", q: str = ""):
        lang = lang_of(request)
        cases = all_cases(service, lang)
        counts = {name: len(filter_cases(cases, name)) for name, *_ in FILTERS}
        shown = filter_cases(cases, status)
        query = clean_text(q, 80, False).casefold() if q else ""
        if query:
            shown = [c for c in shown if query in c["title"].casefold() or query in c["owner_name"].casefold()]
        filters = [{"key": k, "label": es if lang == "es" else en, "count": counts[k]} for k, es, en, _ in FILTERS]
        return page(request, "expert_reviews.html", lang, "caro", cases=shown, filters=filters, status=status, q=q[:80], active="reviews", pending=counts["action"])

    @app.get("/expert/reviews/{slug}", response_class=HTMLResponse)
    def expert_review(request: Request, slug: str, artifact: str = "", view: str = ""):
        from backoffice.review_routes import review_workspace
        lang = lang_of(request)
        try:
            item = case(service, slug, lang)
        except Unavailable:
            raise HTTPException(404, "Tienda no disponible / Store unavailable") from None
        pending = sum(c["needs_expert"] for c in all_cases(service, lang))
        try:
            ws = review_workspace(service, slug, lang)
        except Unavailable:
            return page(request, "expert_waiting.html", lang, "caro", item=item, active="reviews", pending=pending)
        if view != "plan" and not artifact:
            data = app.state.definition_payload(slug)
            return page(request, "review_definitions.html", lang, "caro", item=item, pending=pending, slug=slug, initial=data, user=ws["user"])
        if artifact and artifact in {a["id"] for a in ws["artifacts"]}:
            ws["initial"] = artifact
        ws["case"] = item
        ws["pending"] = pending
        return page(request, "workspace.html", lang, "caro", ws=ws, shell="expert")

    # ----------------------------------------------------------------- admin
    @app.get("/admin", include_in_schema=False)
    def admin_home(request: Request):
        return RedirectResponse(f"/office?role=nicolas&lang={lang_of(request)}", status_code=303)

    @app.get("/lang/{lang}", include_in_schema=False)
    def set_language(request: Request, lang: str, back: str = "/"):
        if lang not in ("es", "en"):
            raise HTTPException(422, "Idioma no disponible / Language unavailable")
        destination = safe_next(back) or "/"
        parts = urlsplit(destination)
        query = "&".join(p for p in parts.query.split("&") if p and not p.startswith("lang="))
        response = RedirectResponse(parts.path + (f"?{query}" if query else "") + (f"#{parts.fragment}" if parts.fragment else ""), status_code=303)
        response.set_cookie("gochato-lang", lang, max_age=MAX_AGE, samesite="lax", path="/")
        return response
