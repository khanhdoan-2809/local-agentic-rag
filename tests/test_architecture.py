"""The borders between the projects, and between HTTP code and the rest.

rag_admin and rag_assistant (the user project) may use rag_shared, never each other.
Only the api/ folder of each one may import the web framework.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import rag_admin
import rag_assistant
import rag_shared

PACKAGES = {
    package.__name__: Path(package.__path__[0])
    for package in (rag_admin, rag_assistant, rag_shared)
}
MAY_USE = {
    "rag_admin": {"rag_shared"},
    "rag_assistant": {"rag_shared"},
    "rag_shared": set(),
}
WEB_FRAMEWORKS = {"fastapi", "starlette"}


def _imported_packages(path: Path) -> set[str]:
    """Top-level names of the absolute imports anywhere in the file, also inside functions."""

    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules.add(node.module)

    return {module.split(".")[0] for module in modules}


@pytest.mark.parametrize("name", PACKAGES)
def test_the_http_layer_exists(name):
    # Guards the tests below: a moved package must not make them pass vacuously.
    assert (PACKAGES[name] / "api" / "__init__.py").is_file()


@pytest.mark.parametrize("name", PACKAGES)
def test_the_projects_only_meet_in_the_shared_code(name):
    forbidden = PACKAGES.keys() - MAY_USE[name] - {name}
    offenders = [
        f"{path.relative_to(PACKAGES[name]).as_posix()} imports {package}"
        for path in sorted(PACKAGES[name].rglob("*.py"))
        for package in sorted(_imported_packages(path) & forbidden)
    ]

    assert offenders == [], f"{name} may not use these. Move what both need to rag_shared/"


@pytest.mark.parametrize("name", PACKAGES)
def test_only_the_api_folders_import_the_web_framework(name):
    http_layer = PACKAGES[name] / "api"
    offenders = [
        f"{path.relative_to(PACKAGES[name]).as_posix()} imports {package}"
        for path in sorted(PACKAGES[name].rglob("*.py"))
        if http_layer not in path.parents
        for package in sorted(_imported_packages(path) & WEB_FRAMEWORKS)
    ]

    assert offenders == [], f"HTTP code belongs in {name}/api/. Keep the rest framework-free"
