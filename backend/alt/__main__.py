from __future__ import annotations

import uvicorn

from .app import build_service, create_app
from .config import Settings


def main() -> None:
    try:
        settings = Settings.from_env()
    except ValueError as error:
        raise SystemExit(str(error)) from None
    uvicorn.run(create_app(build_service(settings)), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
