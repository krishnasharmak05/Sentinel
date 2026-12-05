"""Application entry point.

Run with ``uv run sentinel``. The FastAPI docs are available at ``/docs``.
"""

from __future__ import annotations

import uvicorn

from sentinel.api.app import create_app
from sentinel.settings import Settings

app = create_app()


def main() -> None:
    settings = Settings()
    uvicorn.run(app, host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
