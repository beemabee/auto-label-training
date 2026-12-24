"""Write contracts/openapi.json. Run after any change to schemas.py or routes.py."""

from __future__ import annotations

import json
from typing import cast

from .app import create_app
from .config import REPO_ROOT
from .service import Service

TARGET = REPO_ROOT / "contracts" / "openapi.json"


def render() -> str:
    schema = create_app(cast(Service, None)).openapi()
    return json.dumps(schema, indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    TARGET.write_text(render(), encoding="utf-8", newline="\n")
    print(TARGET)
