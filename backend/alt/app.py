"""FastAPI application. Run with `python -m alt`."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .config import LOCAL_HOSTS, REPO_ROOT, Settings
from .routes import router
from .service import NotFound, Service, ServiceError


class EndStreamOfDeletedJob:
    """A job can be deleted while a browser follows it. The 404 comes too late then, because the stream has
    already begun: end it cleanly. The browser reconnects by itself, gets the 404 and stops."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].endswith("/stream"):
            return await self.app(scope, receive, send)
        started = False

        async def watch(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, receive, watch)
        except Exception as exc:
            if not started or not _is_not_found(exc):
                raise
            await send({"type": "http.response.body", "body": b"", "more_body": False})


def _is_not_found(exc: BaseException | None) -> bool:
    while exc is not None:
        if isinstance(exc, NotFound):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


def create_app(service: Service) -> FastAPI:
    app = FastAPI(
        title="AL&T API",
        version="0.1.0",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        generate_unique_id_function=lambda route: route.name,
    )
    app.state.service = service
    # There is no login, so only answer requests addressed to this machine.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(LOCAL_HOSTS))
    app.add_middleware(EndStreamOfDeletedJob)

    @app.exception_handler(ServiceError)
    async def service_error(_: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse({"code": exc.code, "message": exc.message}, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"][1:])
        message = f"{where}: {first['msg']}" if where else first["msg"]
        return JSONResponse({"code": "invalid", "message": message}, status_code=422)

    app.include_router(router)

    dist = REPO_ROOT / "frontend" / "dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="frontend")
    return app


def build_service(settings: Settings) -> Service:
    if settings.mode == "mock":
        from .mock_service import MockService

        return MockService()
    from .real_service import RealService

    return RealService(settings.data_dir)
