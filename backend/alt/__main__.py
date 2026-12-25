from __future__ import annotations

import uvicorn

from .app import build_service, create_app
from .config import Settings


def main() -> None:
    try:
        settings = Settings.from_env()
        service = build_service(settings)
    except (ValueError, RuntimeError) as error:
        raise SystemExit(str(error)) from None
    try:
        # Browsers keep job streams open, so do not wait for them for long after Ctrl+C.
        uvicorn.run(create_app(service), host=settings.host, port=settings.port, timeout_graceful_shutdown=3)
    finally:
        service.close()


# The guard matters on Windows: a new process imports this module again.
if __name__ == "__main__":
    main()
