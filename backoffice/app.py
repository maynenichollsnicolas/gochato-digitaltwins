"""Local back office: live owner workflow, read-only role views and style guide."""

from pathlib import Path
from contextlib import asynccontextmanager
import secrets
import sys
from typing import Literal

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from urllib.parse import quote
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backoffice.readmodels import Reader, Unavailable, PAGES, markdown
from backoffice.workspace import demo_workspace, file_workspace
from backoffice.orchestrator import ChatService
from backoffice.workflow_routes import add_workflow_routes, live_workspace
from backoffice.mailer import Mailer
from backoffice.review_routes import review_workspace
from backoffice.notifications import Notifier
from backoffice.runtime import json_file
from backoffice.auth import Accounts, COOKIE, allowed, home_for
from backoffice.lane_routes import add_lane_routes, legacy_destination

ROOT = Path(__file__).resolve().parent
Language = Literal["es", "en"]
Role = Literal["owner", "caro", "nicolas"]
templates = Jinja2Templates(directory=ROOT / "templates")
templates.env.globals["markdown"] = markdown


def asset_v(name: str) -> str:
    """Cache-busting stamp so browsers pick up a changed stylesheet or script."""
    try:
        return str(int((ROOT / "static" / name).stat().st_mtime))
    except OSError:
        return "0"


templates.env.globals["asset_v"] = asset_v


def context(lang: Language, role: Role) -> dict:
    return {"lang": lang, "role": role, "t": lambda es, en: es if lang == "es" else en}


LOCAL_ADMIN = {"email": "local", "name": "Nicolás", "role": "admin", "stores": []}
PUBLIC_PATHS = ("/", "/login", "/logout", "/signup", "/health", "/welcome", "/favicon.ico")
PUBLIC_PREFIXES = ("/static/", "/design-system/", "/lang/", "/styleguide")


def create_app(venture_root: Path | None = None, *, chat_service=None, mailer=None, notifier=None, auth: bool = False) -> FastAPI:
    """``auth=True`` (the app started from this file) puts every lane behind the login.

    Tests build isolated apps with ``auth=False``: requests act as a local admin."""
    venture_root = (venture_root or ROOT.parent).resolve()
    service = chat_service or ChatService(venture_root)
    mailer = mailer or Mailer(service.repo)
    notifier = notifier or Notifier(service.repo, mailer)
    service.on_run = mailer.dispatch
    @asynccontextmanager
    async def lifespan(app):
        mailer.start()
        notifier.start()
        try:
            from backoffice.orchestrator import AgentError
            try:service.recover()
            except AgentError:pass
            yield
        finally:
            notifier.close()
            mailer.close()
            service.close()
            if getattr(app.state, "assistant", None):
                app.state.assistant.close()
    app = FastAPI(title="GoChato · Back office", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.chat = service
    app.state.mailer = mailer
    app.state.notifier = notifier
    app.state.csrf = secrets.token_urlsafe(32)
    app.state.auth = auth
    accounts = Accounts(service.repo)
    app.state.accounts = accounts
    if auth:
        accounts.ensure()
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "*.localhost", "test", "testserver"])
    app.mount("/design-system", StaticFiles(directory=ROOT / "design-system"), name="design-system")
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

    @app.middleware("http")
    async def sessions(request, call_next):
        path = request.url.path
        if not auth:
            request.state.account = LOCAL_ADMIN
            return await call_next(request)
        account = accounts.from_token(request.cookies.get(COOKIE))
        request.state.account = account
        if path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES):
            return await call_next(request)
        wants_html = request.method == "GET" and not path.startswith("/api/")
        if not account:
            if wants_html:
                target = path + (f"?{request.url.query}" if request.url.query else "")
                return RedirectResponse("/?next=" + quote(target, safe=""), status_code=303)
            return JSONResponse({"detail": "Inicia sesión / Sign in"}, status_code=401)
        if wants_html:
            legacy = legacy_destination(account, path, request.url.query)
            if legacy:
                return RedirectResponse(legacy, status_code=303)
        if not allowed(account, path):
            if wants_html:
                return RedirectResponse(home_for(account), status_code=303)
            return JSONResponse({"detail": "Sin acceso / No access"}, status_code=403)
        return await call_next(request)

    @app.middleware("http")
    async def read_only_headers(request, call_next):
        response = await call_next(request)
        if not request.url.path.startswith(("/static/", "/design-system/")):
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/welcome", include_in_schema=False)
    def landing(request: Request, lang: Language = "es"):
        """The earlier marketing page; the public landing now lives in its own project."""
        data = context(lang, "owner")
        data["returning_user"] = None
        return templates.TemplateResponse(request=request, name="landing.html", context=data)


    @app.get("/health")
    def health():
        return {"status": "ok", "phase": 4, "read_only": False}


    @app.get("/styleguide", response_class=HTMLResponse)
    def styleguide(request: Request, lang: Language = "es", role: Role = "owner"):
        return templates.TemplateResponse(request=request, name="styleguide.html", context=context(lang, role))


    @app.get("/styleguide/role", response_class=HTMLResponse)
    def role_example(request: Request, lang: Language = "es", role: Role = "owner"):
        response = templates.TemplateResponse(request=request, name="_role_response.html", context=context(lang, role))
        response.headers["HX-Push-Url"] = f"/styleguide?lang={lang}&role={role}#roles"
        return response

    @app.get("/workspace", response_class=HTMLResponse)
    def workspace(request: Request, role: Role = "owner", lang: Language = "es", artifact: str = "", store: str = ""):
        if role == "nicolas":
            return RedirectResponse(f"/office?role=nicolas&lang={lang}")
        if store and role == "owner":
            try:
                ws = live_workspace(service, store, lang)
            except Unavailable:
                raise HTTPException(404, "Tienda no registrada / Store not registered") from None
        else:
            ws = demo_workspace(role, lang)
        if artifact:
            if artifact not in {a["id"] for a in ws["artifacts"]}:
                raise HTTPException(404, "Documento no disponible / Document unavailable")
            ws["initial"] = artifact
        data = context(lang, role)
        data["ws"] = ws
        data["csrf"] = app.state.csrf
        return templates.TemplateResponse(request=request, name="workspace.html", context=data)

    @app.get("/office", response_class=HTMLResponse)
    def office(request: Request, role: Role = "nicolas", lang: Language = "es", store: str = "", page: str = "", artifact: str = "", notice: str = ""):
        reader = Reader(venture_root)
        stores = reader.stores
        try:
            valid_store = not store or reader.store(store) is not None
        except Unavailable:
            valid_store = False
        if not valid_store or (page and page not in PAGES):
            raise HTTPException(404, "Tienda no disponible / Store unavailable")
        selected = store or (stores[0]["slug"] if stores else "")
        data = context(lang, role)
        data.update({"stores": stores, "selected_store": selected, "selected_page": None, "owner": None, "control": None, "queue": None, "pages": PAGES, "page_key": page})
        if role == "nicolas":
            data["control"] = reader.control()
            data["runtime_cases"] = [{"user":u,"state":service.repo.state(u["slug"])} for u in service.repo.users() if u.get("role")=="owner"]
            data['mail']=mailer.info()
            data['notifier']=notifier.info()
            data['notice']=notice[:500]
            from backoffice.metrics import compute as compute_metrics
            data['metrics']=compute_metrics(venture_root)
            data['owner_feedback']=[{'user':u,'entries':json_file(service.repo.data/f"feedback/{u['slug']}.json",[])} for u in service.repo.users() if u.get('role')=='owner']
            data['csrf']=app.state.csrf
            data['resend_id']=secrets.token_hex(16)
        elif role == "caro":
            data["queue"] = reader.queue()
        elif selected:
            data["owner"] = reader.owner(selected)
            if page:
                data["selected_page"] = next((p for p in data["owner"]["pages"] if p.name == page), None)
                if data["selected_page"] is None:
                    raise HTTPException(404, "Página no disponible / Page unavailable")
        data["warnings"] = reader.warnings
        if role != "nicolas":
            if role == 'caro':
                candidates=[r['item'] for r in reader.queue() if service.repo.user(r['item'])]
                chosen=store or (candidates[0] if candidates else '')
                if chosen and service.repo.user(chosen):
                    try:
                        data['ws']=review_workspace(service,chosen,lang)
                        data['csrf']=app.state.csrf
                        return templates.TemplateResponse(request=request,name='workspace.html',context=data)
                    except Unavailable:
                        pass
            ws = live_workspace(service, selected, lang) if role == 'owner' and selected and service.repo.user(selected) else file_workspace(reader, role, lang, selected if role == "owner" or store else "", page)
            if artifact:
                if artifact not in {a["id"] for a in ws["artifacts"]}:
                    raise HTTPException(404, "Documento no disponible / Document unavailable")
                ws["initial"] = artifact
            data["ws"] = ws
            return templates.TemplateResponse(request=request, name="workspace.html", context=data)
        return templates.TemplateResponse(request=request, name="office.html", context=data)

    @app.get("/office/plan/{store}", response_class=HTMLResponse)
    def plan(request: Request, store: str, lang: Language = "es"):
        reader = Reader(venture_root)
        try:
            delivery = reader.delivery(store)
        except Unavailable:
            delivery = None
        if not delivery:
            raise HTTPException(404, "Plan no disponible / Plan unavailable")
        headers = {"Content-Security-Policy": "default-src 'none'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'self'; sandbox"}
        if delivery["html"]:
            html = reader.text(f"stores/{store}/deliverables/{delivery['html']}")
            # Automatic refresh and base URL changes have no place in a document.
            from re import sub
            html = sub(r"<meta\b[^>]*http-equiv[^>]*>", "", html, flags=2)
            html = sub(r"<base\b[^>]*>", "", html, flags=2)
            return HTMLResponse(html, headers=headers)
        # A new HTML view of approved content; never a write to store files.
        data = context(lang, "owner")
        data.update({"delivery": delivery, "store_info": reader.store(store)})
        return templates.TemplateResponse(request=request, name="plan.html", context=data, headers=headers)

    @app.get("/office/download/{store}/{name}")
    def download(store: str, name: str):
        try:
            reader = Reader(venture_root)
            path = reader.delivery_file(store, name)
            if path.suffix not in (".xlsx", ".csv", ".md"):
                raise Unavailable("Unsupported download")
        except Unavailable:
            raise HTTPException(404, "Archivo no disponible / File unavailable") from None
        media = {".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".csv": "text/csv; charset=utf-8", ".md": "text/markdown; charset=utf-8"}[path.suffix]
        return FileResponse(path, media_type=media, filename=name)

    add_lane_routes(app, templates, service, context)
    add_workflow_routes(app, templates, service, context)
    return app


app = create_app(auth=True)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
