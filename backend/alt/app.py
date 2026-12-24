"""FastAPI application. Run with `python -m alt`."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .config import LOCAL_HOSTS, REPO_ROOT, Settings
from .routes import router
from .service import Service, ServiceError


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
    raise SystemExit(f"ALT_MODE={settings.mode} is not available yet. Only ALT_MODE=mock works for now.")
