"""Default ASGI entry point (`uvicorn api.main:app --reload`)."""

from __future__ import annotations

from register_bridge.api import create_app

app = create_app()
