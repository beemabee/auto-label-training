from __future__ import annotations

import uvicorn

from .app import build_service, create_app
from .config import Settings


def main() -> None:
    settings = Settings.from_env()
    uvicorn.run(create_app(build_service(settings)), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
