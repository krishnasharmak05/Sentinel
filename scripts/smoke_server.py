"""Start the real ASGI server, hit health/readiness, then shut down.

Run with ``uv run scripts/smoke_server.py``. Uses a temporary SQLite database
and removes it afterward; no external services are required.
"""

from __future__ import annotations

import os
import tempfile
import threading
import time
from pathlib import Path

import httpx
import uvicorn

port = 8765
db_path = Path(tempfile.gettempdir()) / "sentinel-phase2-smoke.db"
os.environ["SENTINEL_DATABASE_URL"] = f"sqlite+pysqlite:///{db_path.as_posix()}"

from sentinel.main import app  # noqa: E402  (must follow env configuration)

results: dict[str, object] = {}


def check_server() -> None:
    try:
        time.sleep(1.5)
        results["health"] = httpx.get(
            f"http://127.0.0.1:{port}/healthz",
            timeout=5.0,
        ).json()
        results["ready"] = httpx.get(
            f"http://127.0.0.1:{port}/readyz",
            timeout=5.0,
        ).json()
    finally:
        server.should_exit = True


config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
server = uvicorn.Server(config)
thread = threading.Thread(target=check_server, daemon=True)
thread.start()
server.run()
thread.join(timeout=5.0)

for suffix in ("", "-wal", "-shm"):
    Path(f"{db_path}{suffix}").unlink(missing_ok=True)

print(results)
