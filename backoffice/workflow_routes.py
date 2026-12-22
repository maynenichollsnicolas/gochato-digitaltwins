"""HTTP boundary for owner registration and the live conversation."""

import hashlib
import hmac
import json
from urllib.parse import parse_qs, unquote

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from backoffice.orchestrator import AgentError
from backoffice.readmodels import Reader, Unavailable, markdown
from backoffice.workspace import file_workspace
from backoffice.runtime import clean_text
from backoffice.progress import ProgressStore


def live_workspace(service, slug, lang):
    user = service.repo.require(slug)
    reader = Reader(service.repo.root)
    ws = file_workspace(reader, "owner", lang, slug)
    messages = service.repo.messages(slug)
    if ws["artifacts"]:
        for message in reversed(messages):
            if message["who"] == "assistant":
                message["cards"] = [a["id"] for a in ws["artifacts"]]
                break
    ws.update({"live": True, "demo": False, "messages": messages, "user": user, "state": service.public_state(slug)})
    return ProgressStore(service.repo).decorate(slug, ws)


def add_workflow_routes(app, templates, service, context):
    async def fields(request):
        body = await request.body()
        if len(body) > 128000:
            raise HTTPException(413, "Mensaje demasiado largo / Message too long")
        if "application/json" in request.headers.get("content-type", ""):
            try:
                data = json.loads(body)
            except ValueError:
                raise HTTPException(400, "JSON inválido / Invalid JSON") from None
            if not isinstance(data, dict):
                raise HTTPException(400, "Objeto requerido / Object required")
        else:
            data = {key: values[-1] for key, values in parse_qs(body.decode(), keep_blank_values=True).items()}
        check_origin(request)
        token = request.headers.get("x-gochato-csrf") or data.get("_csrf", "")
        if not isinstance(token, str) or not hmac.compare_digest(token, app.state.csrf):
            raise HTTPException(403, "Actualiza la página antes de continuar / Refresh the page before continuing")
        return data

    def check_origin(request):
        origin = request.headers.get("origin")
        if request.headers.get("sec-fetch-site") == "cross-site" or (origin and origin != str(request.base_url).rstrip("/")):
            raise HTTPException(403, "Solicitud desde otro sitio / Cross-site request")

    def require(slug):
        try:
            return service.repo.require(slug)
        except Unavailable:
            raise HTTPException(404, "Tienda no disponible / Store unavailable") from None

    def data_for(lang, role="owner"):
        data = context(lang, role)
        data["csrf"] = app.state.csrf
        return data

    @app.get("/signup", response_class=HTMLResponse)
    def signup(request: Request, lang: str = "es"):
        if lang not in ("es", "en"):
            raise HTTPException(422, "Idioma no disponible / Language unavailable")
        account = getattr(request.state, "account", None)
        if app.state.auth and account and account.get("role") == "owner":
            return RedirectResponse("/app/twins#nueva-tienda", status_code=303)
        data = data_for(lang)
        data.update({"values": {}, "error": ""})
        return templates.TemplateResponse(request=request, name="signup.html", context=data)

    @app.post("/signup")
    async def register(request: Request):
        values = await fields(request)
        accounts = app.state.accounts
        try:
            if app.state.auth:
                if accounts.get(values.get("email", "")):
                    raise FileExistsError("Ya tienes una cuenta con este correo. Inicia sesión para agregar otra tienda. / You already have an account with this email. Sign in to add another store.")
                if len(values.get("password", "")) < 8:
                    raise ValueError("Tu contraseña debe tener al menos 8 caracteres. / Your password needs at least 8 characters.")
                if values.get("password") != values.get("password2", values.get("password")):
                    raise ValueError("Las contraseñas no coinciden. / Passwords do not match.")
            user = service.repo.register(values)
        except (ValueError, FileExistsError, Unavailable) as error:
            if "application/json" in request.headers.get("content-type", ""):
                raise HTTPException(409 if isinstance(error, FileExistsError) else 422, str(error)) from None
            data = data_for(values.get("language") if values.get("language") in ("es", "en") else "es")
            # Never echo a rejected password/key into HTML or a log.
            safe = {}
            for key in ("name","email","company","site","offering"):
                try:
                    safe[key] = clean_text(values.get(key,""),300,False)
                except ValueError:
                    pass
            data.update({"values": safe, "error": str(error)})
            return templates.TemplateResponse(request=request, name="signup.html", context=data, status_code=422)
        destination = f"/experts?store={user['slug']}&lang={user['language']}"
        account = None
        if app.state.auth:
            account = accounts.get(user["email"]) or accounts.create(user["email"], user["name"], "owner", values["password"], [user["slug"]])
            destination = f"/app/twins?store={user['slug']}"
        app.state.notifier.enable(user['slug'])
        response = JSONResponse({"slug": user["slug"], "url": destination}, status_code=201) if "application/json" in request.headers.get("content-type", "") else RedirectResponse(destination, status_code=303)
        response.set_cookie("gochato-store", user["slug"], httponly=True, samesite="strict")
        if account:
            from backoffice.auth import COOKIE, MAX_AGE
            response.set_cookie(COOKIE, accounts.token(account), max_age=MAX_AGE, httponly=True, samesite="lax", path="/")
        return response

    @app.get("/experts", response_class=HTMLResponse)
    def experts(request: Request, store: str, lang: str = "es"):
        user = require(store)
        lang = lang if lang in ("es", "en") else user["language"]
        data = data_for(lang)
        data.update({"user": user, "chat_state": service.public_state(store)})
        return templates.TemplateResponse(request=request, name="experts.html", context=data)

    @app.post("/chat/{slug}/start")
    async def start(request: Request, slug: str):
        user = require(slug)
        await fields(request)
        try:
            service.start(slug)
        except AgentError as error:
            raise HTTPException(409, str(error)) from None
        if app.state.auth:
            return RedirectResponse(f"/app/w/{slug}", status_code=303)
        return RedirectResponse(f"/workspace?role=owner&store={slug}&lang={user['language']}", status_code=303)

    @app.get("/api/chat/{slug}")
    def snapshot(request: Request, slug: str, lang: str = "es"):
        user = require(slug)
        lang = lang if lang in ("es", "en") else user["language"]
        data = data_for(lang)
        data.update({"request": request, "ws": live_workspace(service, slug, lang)})
        ws = data["ws"]
        documents = templates.get_template("_live_documents.html").render(data)
        library = templates.get_template("_live_library.html").render(data)
        progress = templates.get_template("_workspace_progress.html").render(data)
        stage = ws.get("active_stage") or 5
        stage_label = f"Etapa {stage} de 5" if lang == "es" else f"Stage {stage} of 5"
        return {"state": ws["state"], "stage_label":stage_label, "messages": [{**m, "html": str(markdown(m["body"]))} for m in ws["messages"]], "documents": documents, "library": library, "progress": progress, "revision": hashlib.sha256(documents.encode()).hexdigest(), "artifact_ids": [a["id"] for a in ws["artifacts"]]}

    @app.post("/api/chat/{slug}/messages", status_code=202)
    async def send(request: Request, slug: str):
        require(slug)
        data = await fields(request)
        try:
            state = service.send(slug, data.get("body", ""), data.get("id", ""), data.get("attachments", []), data.get("context"))
        except (ValueError, AgentError) as error:
            raise HTTPException(409 if isinstance(error, AgentError) else 422, str(error)) from None
        return {"state": state}

    @app.post("/api/chat/{slug}/retry", status_code=202)
    async def retry(request: Request, slug: str):
        require(slug)
        await fields(request)
        try:
            return {"state": service.retry(slug)}
        except AgentError as error:
            raise HTTPException(409, str(error)) from None

    @app.post("/api/chat/{slug}/uploads", status_code=201)
    async def upload(request: Request, slug: str):
        require(slug)
        check_origin(request)
        if not hmac.compare_digest(request.headers.get("x-gochato-csrf", ""), app.state.csrf):
            raise HTTPException(403, "Actualiza la página / Refresh the page")
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 10_000_000:
                raise HTTPException(413, "La imagen supera 10 MB / Image exceeds 10 MB")
        try:
            return service.repo.upload(slug, unquote(request.headers.get("x-filename", "captura")), bytes(body))
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    from backoffice.review_routes import add_review_routes
    add_review_routes(app,templates,service,context,fields,check_origin)
    from backoffice.review_routes import add_definition_routes
    add_definition_routes(app,service,fields)
    from backoffice.phase4_routes import add_phase4_routes
    add_phase4_routes(app,service,fields)
