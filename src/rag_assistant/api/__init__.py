"""
The HTTP layer: the FastAPI app, its routes and the dependencies they share.

The only package that imports FastAPI (tests/test_architecture.py checks
it). What it calls (application.py, agent/, retrieval/, jobs/, ...) knows
nothing about HTTP.

uvicorn serves `rag_assistant.api:app` (see the Dockerfile).
"""

from . import dependencies
from .main import app

__all__ = ["app", "dependencies"]
