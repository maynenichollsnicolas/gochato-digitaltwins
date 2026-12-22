"""HTTP boundaries for released-plan progress and Nicolás's reminder controls."""

from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool
from urllib.parse import urlencode

from backoffice.progress import ProgressStore
from backoffice.readmodels import Unavailable
from backoffice.runtime import atomic, lock, write_json
from backoffice import metrics as venture_metrics
import json, re, time


def set_kill_switch(root, word):
    """Set the first line of records/kill-switch.md to run or stop and keep every other line, as the dashboard's
    Stop everything button does. Stopping prevents the next action and interrupts a Codex run in progress (the
    runner reads the file every 0.3 s); it never undoes what already ran."""
    if word not in ("run", "stop"):
        raise ValueError("run o stop / run or stop")
    path = root / "records/kill-switch.md"
    with lock(root / "backoffice/data/locks/kill-switch.lock"):
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True) if path.is_file() else []
        if lines and lines[0].strip() in ("run", "stop"):
            lines[0] = word + "\n"
        else:
            lines.insert(0, word + "\n")
        atomic(path, "".join(lines).encode("utf-8"))


def add_phase4_routes(app, service, fields):
    progress = ProgressStore(service.repo)

    def control_room(store="", **values):
        query = {"role": "nicolas", **values}
        if any(user.get("role") == "owner" and user.get("slug") == store for user in service.repo.users()):
            query["store"] = store
        return "/office?" + urlencode(query) + "#notifications"

    def failure(request, error, status, store=""):
        if "application/json" in request.headers.get("content-type", ""):
            raise HTTPException(status, str(error)) from None
        return RedirectResponse(control_room(store, notice=str(error)[:500]), status_code=303)

    @app.post("/api/chat/{slug}/checklist")
    async def checklist(request: Request, slug: str):
        data = await fields(request)
        try:
            result = progress.check(slug, data.get("revision"), data.get("item"), data.get("checked"))
        except Unavailable as error:
            raise HTTPException(404, str(error)) from None
        except ValueError as error:
            raise HTTPException(409, str(error)) from None
        return {key: result[key] for key in ("revision", "completed", "total")}

    @app.post("/api/chat/{slug}/feedback")
    async def feedback(request: Request, slug: str):
        data = await fields(request)
        try:
            return progress.feedback(slug, data)
        except Unavailable as error:
            raise HTTPException(404, str(error)) from None
        except ValueError as error:
            raise HTTPException(409, str(error)) from None

    @app.post("/office/kill-switch")
    async def kill_switch(request: Request):
        """Nicolás's Stop / Resume in the control room (admin lane only: lanes.allowed keeps owners and Caro out)."""
        data = await fields(request)
        try:
            await run_in_threadpool(set_kill_switch, service.repo.root, data.get("set", ""))
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        return RedirectResponse("/office?role=nicolas#switch", status_code=303)

    @app.post("/api/review/{slug}/presence")
    async def presence(request: Request, slug: str):
        """Caro's review page says she is active on it (static/presence.js, at most every 30 s while the page is visible
        and she has used it in the last 3 minutes). One line per ping; metrics.py counts distinct minutes."""
        await fields(request)
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug) or not service.repo.user(slug):
            raise HTTPException(404, "Tienda no disponible / Store unavailable")
        account = getattr(request.state, "account", None) or {}
        line = json.dumps({"t": int(time.time()), "role": account.get("role", "local")}) + "\n"
        path = service.repo.data / f"presence/{slug}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with lock(service.repo.data / f"locks/presence-{slug}.lock"):
            with path.open("a", encoding="utf-8") as stream:
                stream.write(line)
        return {"ok": True}

    @app.post("/office/metrics/inputs")
    async def metrics_inputs(request: Request):
        """What only Nicolás knows: the price per plan, his own minutes per store and, when her pages did not measure
        it, Caro's minutes. Blank clears a value."""
        data = await fields(request)
        def number(value):
            value = (value or "").strip().replace(",", ".")
            if not value:
                return None
            try:
                n = float(value)
            except ValueError:
                raise HTTPException(422, "Escribe un número / Enter a number") from None
            if n < 0 or n > 100000:
                raise HTTPException(422, "Número fuera de rango / Number out of range")
            return n
        path = service.repo.data / "metrics-input.json"
        with lock(service.repo.data / "locks/metrics-input.lock"):
            given = venture_metrics.inputs(service.repo.root)
            if "price_usd" in data:
                given["price_usd"] = number(data.get("price_usd"))
            stores = given.setdefault("stores", {})
            for key, value in data.items():
                m = re.fullmatch(r"(nicolas_minutes|caro_minutes):([a-z0-9][a-z0-9-]*)", key)
                if m:
                    stores.setdefault(m[2], {})[m[1]] = number(value)
            write_json(path, given)
        return RedirectResponse("/office?role=nicolas#metrics", status_code=303)

    @app.post("/office/metrics/write")
    async def metrics_write(request: Request):
        await fields(request)
        await run_in_threadpool(venture_metrics.write, service.repo.root)
        return RedirectResponse("/office?role=nicolas&notice=records%2Fmetrics.md+actualizado#metrics", status_code=303)

    @app.post("/notifications/enable")
    async def enable(request: Request):
        data = await fields(request)
        try:
            app.state.notifier.enable(data.get("store", ""))
        except (ValueError, Unavailable) as error:
            raise HTTPException(422, str(error)) from None
        return RedirectResponse(control_room(data.get("store", "")), status_code=303)

    @app.post("/notifications/check")
    async def check(request: Request):
        await fields(request)
        await run_in_threadpool(app.state.notifier.tick, force=True)
        return RedirectResponse("/office?role=nicolas#notifications", status_code=303)

    @app.post("/notifications/demo")
    async def demo(request: Request):
        data = await fields(request)
        try:
            result = await run_in_threadpool(app.state.notifier.demo, data.get("store", ""), data.get("when", ""), data.get("id", ""))
        except BlockingIOError:
            return failure(request, "La tienda está trabajando. Espera a que termine y vuelve a probar. / The store is busy. Try when the run finishes.", 409, data.get("store", ""))
        except (ValueError, Unavailable) as error:
            return failure(request, error, 422, data.get("store", ""))
        if "application/json" in request.headers.get("content-type", ""):
            return result
        return RedirectResponse(control_room(data.get("store", "")), status_code=303)
