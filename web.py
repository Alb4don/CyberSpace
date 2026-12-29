import asyncio
import ipaddress
import json
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import suppress
from pathlib import Path
from time import monotonic
from typing import Annotated, Any

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi import Path as PathParameter
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .diagnostics import log_event, log_failure
from .engine import Engine
from .evaluation import render_csv
from .models import Config, Scenario, Verification
from .storage import Memory
from .strategies import available

STATIC = Path(__file__).parent / "static"
MAX_BODY = 262_144
MAX_NODES = 64
MAX_EDGES = 256
MAX_PATHS = 64
MAX_CONCURRENT = 2
RUN_SECONDS = 60.0
BODY_SECONDS = 10.0
HISTORY = 50
LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")
HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), geolocation=(), microphone=()",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    seed: int = Field(default=7, ge=0, le=2**32 - 1)
    agents: int = Field(default=4, ge=1, le=16)
    steps: int = Field(default=60, ge=1, le=200)
    threshold: float = Field(default=0.72, ge=0.01, le=1, allow_inf_nan=False)
    faulty_agents: int = Field(default=0, ge=0, le=15)
    strategy: str = Field(default="cooperative", max_length=32)
    verification: Verification = Verification.evidence
    scenario: Scenario | None = None

    def configuration(self) -> Config:
        if self.strategy not in {info.name for info in available()}:
            raise ValueError("Unknown strategy")
        options = self.model_dump(exclude={"scenario"})
        return Config(**options, max_nodes=MAX_NODES, max_edges=MAX_EDGES, max_paths=MAX_PATHS)


class RequestRejected(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def describe(errors: list[Any]) -> str:
    fields = {str(error["loc"][0]) for error in errors if error["loc"]}
    known = sorted(fields & set(RunRequest.model_fields))
    if known:
        return "Check these settings: " + ", ".join(name.replace("_", " ") for name in known) + "."
    return "The request is not valid."


async def read_run(request: Request) -> RunRequest:
    content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if content_type != "application/json":
        raise RequestRejected(415, "Send the run settings as JSON.")
    body = bytearray()
    try:
        async with asyncio.timeout(BODY_SECONDS):
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > MAX_BODY:
                    raise RequestRejected(413, "The scenario is larger than 256 KB.")
    except TimeoutError as error:
        raise RequestRejected(408, "The request took too long to arrive.") from error
    try:
        settings = RunRequest.model_validate_json(bytes(body))
        if settings.faulty_agents >= settings.agents:
            raise RequestRejected(422, "At least one unit needs a working sensor. Lower the faulty sensor count.")
        scenario = settings.scenario
        if scenario and (len(scenario.nodes) > MAX_NODES or len(scenario.edges) > MAX_EDGES):
            raise RequestRejected(422, f"A scenario can have up to {MAX_NODES} nodes and {MAX_EDGES} links.")
        settings.configuration()
    except ValidationError as error:
        raise RequestRejected(422, describe(error.errors(include_input=False))) from error
    except ValueError as error:
        raise RequestRejected(422, "Check these settings: strategy.") from error
    return settings


class Runner:
    def __init__(self, database: Path):
        self._database = database
        self._slots = threading.BoundedSemaphore(MAX_CONCURRENT)

    def reserve(self) -> bool:
        return self._slots.acquire(blocking=False)

    def release(self) -> None:
        self._slots.release()

    def start(self, settings: RunRequest) -> AsyncIterator[bytes]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=16)
        cancelled = threading.Event()
        deadline = monotonic() + RUN_SECONDS

        def deliver(item: dict[str, Any] | None) -> None:
            pending = asyncio.run_coroutine_threadsafe(queue.put(item), loop)
            while not cancelled.is_set() and monotonic() < deadline + BODY_SECONDS:
                with suppress(TimeoutError):
                    pending.result(timeout=0.1)
                    return
            cancelled.set()
            pending.cancel()

        def work() -> None:
            try:
                self._simulate(settings, deliver, cancelled, deadline)
            except Exception as error:
                reference = log_failure("simulation_failed", error)
                deliver({"type": "error", "message": "The simulation stopped unexpectedly.", "reference": reference})
            finally:
                self.release()
                with suppress(RuntimeError):
                    deliver(None)

        async def lines() -> AsyncIterator[bytes]:
            try:
                while (item := await queue.get()) is not None:
                    yield (json.dumps(item, separators=(",", ":"), allow_nan=False) + "\n").encode()
            finally:
                cancelled.set()

        try:
            threading.Thread(target=work, name="cybersim-run", daemon=True).start()
        except RuntimeError:
            self.release()
            raise
        return lines()

    def _simulate(
        self,
        settings: RunRequest,
        deliver: Callable[[dict[str, Any] | None], None],
        cancelled: threading.Event,
        deadline: float,
    ) -> None:
        events = Engine(settings.configuration(), self._database, settings.scenario).stream()
        try:
            for kind, payload in events:
                if cancelled.is_set():
                    return
                if kind == "frame":
                    deliver({"type": "frame", "frame": payload})
                else:
                    _, _, metrics, episode = payload
                    deliver({"type": "complete", "episode": episode, "metrics": [m.model_dump() for m in metrics]})
                    log_event("simulation_complete", episode=episode, strategy=settings.strategy)
                    return
                if monotonic() > deadline:
                    deliver({"type": "error", "message": "The run passed its 60 second limit. Try fewer steps or units."})
                    return
        finally:
            events.close()


def create_app(database: Path, allowed_hosts: list[str] | None = None) -> FastAPI:
    app = FastAPI(title="Cybersim", docs_url=None, redoc_url=None, openapi_url=None)
    runner = Runner(database)
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=[*LOCAL_HOSTS, *(allowed_hosts or [])], www_redirect=False
    )

    @app.middleware("http")
    async def protect(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        response: Response
        if request.method not in {"GET", "HEAD"} and not same_origin(request):
            response = JSONResponse({"message": "This request came from another site."}, status_code=403)
        else:
            try:
                response = await call_next(request)
            except Exception as error:
                reference = log_failure("request_failed", error)
                message = "Something went wrong on the server."
                response = JSONResponse({"message": message, "reference": reference}, status_code=500)
        for name, value in HEADERS.items():
            response.headers[name] = value
        response.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api/") else "no-cache"
        return response

    @app.exception_handler(RequestRejected)
    async def rejected(_: Request, error: RequestRejected) -> JSONResponse:
        return JSONResponse({"message": error.message}, status_code=error.status)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, __: RequestValidationError) -> JSONResponse:
        return JSONResponse({"message": "The request is not valid."}, status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def failed(_: Request, error: StarletteHTTPException) -> JSONResponse:
        messages = {404: "Not found.", 405: "Method not allowed."}
        return JSONResponse(
            {"message": messages.get(error.status_code, "The request failed.")}, status_code=error.status_code
        )

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/strategies")
    async def strategies() -> list[dict[str, str]]:
        return [{"name": info.name, "title": info.title, "summary": info.summary} for info in available()]

    @app.get("/api/episodes")
    def episodes() -> dict[str, Any]:
        memory = Memory(database)
        try:
            return {"total": memory.count(), "episodes": memory.recent(HISTORY)}
        finally:
            memory.close()

    @app.get("/api/episodes/{episode}/metrics.csv")
    def metrics(episode: Annotated[int, PathParameter(ge=1, le=2**63 - 1)]) -> Response:
        memory = Memory(database)
        try:
            rows = memory.metrics(episode)
        finally:
            memory.close()
        if not rows:
            raise HTTPException(status_code=404)
        disposition = f'attachment; filename="episode-{episode}.csv"'
        return Response(render_csv(rows), media_type="text/csv", headers={"Content-Disposition": disposition})

    @app.post("/api/simulations")
    async def simulate(request: Request) -> Response:
        settings = await read_run(request)
        if not runner.reserve():
            busy = {"message": "Two runs are already in progress. Try again in a moment."}
            return JSONResponse(busy, status_code=503, headers={"Retry-After": "5"})
        return StreamingResponse(runner.start(settings), media_type="application/x-ndjson")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def same_origin(request: Request) -> bool:
    if request.headers.get("sec-fetch-site", "same-origin") not in {"same-origin", "none"}:
        return False
    origin = request.headers.get("origin")
    return origin is None or origin.partition("://")[2] == request.headers.get("host")


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def serve(database: Path, host: str, port: int, allowed_hosts: list[str]) -> int:
    if not 1 <= port <= 65535:
        raise ValueError("Port out of range")
    if any("*" in name for name in allowed_hosts) or (not is_loopback(host) and not allowed_hosts):
        raise ValueError("Name the public host before listening beyond this computer")
    location = f"[{host}]" if ":" in host else host
    print(f"Open http://{location}:{port} in a browser. Press Ctrl+C to stop.", flush=True)
    log_event("server_starting", port=port)
    uvicorn.run(
        create_app(database, allowed_hosts),
        host=host,
        port=port,
        log_level="critical",
        access_log=False,
        server_header=False,
        proxy_headers=False,
        limit_concurrency=64,
        timeout_keep_alive=5,
    )
    return 0
