"""The admin API. uvicorn serves `rag_admin.api:app`."""

from . import dependencies
from .main import app

__all__ = ["app", "dependencies"]
