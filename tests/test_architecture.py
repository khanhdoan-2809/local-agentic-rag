"""Layering: only the HTTP layer (rag_assistant/api/) may import the web framework."""

from __future__ import annotations

import ast
from pathlib import Path

import rag_assistant

PACKAGE = Path(rag_assistant.__file__).parent
HTTP_LAYER = PACKAGE / "api"
WEB_FRAMEWORKS = {"fastapi", "starlette"}


def _imported_modules(path: Path) -> set[str]:
    """Absolute imports anywhere in the file, including inside functions."""

    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules.add(node.module)

    return modules


def test_the_http_layer_exists():
    # Guards the test below: a moved package must not make it pass vacuously.
    assert (HTTP_LAYER / "main.py").is_file()


def test_only_the_api_package_imports_the_web_framework():
    offenders = [
        f"{path.relative_to(PACKAGE).as_posix()} imports {module}"
        for path in sorted(PACKAGE.rglob("*.py"))
        if HTTP_LAYER not in path.parents
        for module in sorted(_imported_modules(path))
        if module.split(".")[0] in WEB_FRAMEWORKS
    ]

    assert offenders == [], (
        "HTTP code belongs in rag_assistant/api/. Keep the domain framework-free: "
        + "; ".join(offenders)
    )
