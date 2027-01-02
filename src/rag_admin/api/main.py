"""
The admin API, for the portal. It runs from the same image as the chat API:

    uvicorn rag_admin.api:app --port 8001
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from functools import cache

from fastapi import FastAPI

from rag_shared.api.base import RagAPI, log_and_measure_requests, route_paths
from rag_shared.api.errors import install_error_handlers
from rag_shared.api.versioning import V1_PREFIX
from rag_shared.observability import setup_logging

from ..config import Settings
from .dependencies import admin_tools
from .routes import account, audit_logs, browser_auth, health, usage, users


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging(Settings.from_env().log_level)
    admin_tools()  # a missing setting stops the start, not the first login

    yield


# Of docs/openapi-admin.json. Same rule as CONTRACT_VERSION in the chat API's main.py.
ADMIN_CONTRACT_VERSION = "1.2.0"

app = RagAPI(
    title="Local Agentic RAG admin API",
    description="Accounts, logins, the audit log and usage, for the admin portal.",
    version=ADMIN_CONTRACT_VERSION,
    lifespan=lifespan,
)

# Everything under /admin needs a permission: each router asks for it itself.
ROUTERS = (
    browser_auth.router,
    account.router,
    users.router,
    audit_logs.router,
    usage.router,
)

# As in the chat API: a probe has no version.
app.include_router(health.router)

for router in ROUTERS:
    app.include_router(router, prefix=V1_PREFIX)

install_error_handlers(app)


@cache
def _known_routes() -> frozenset[str]:
    paths = route_paths(app) | route_paths(health.router)
    return frozenset(paths.union(*(route_paths(r, V1_PREFIX) for r in ROUTERS)))


log_and_measure_requests(app, _known_routes)
