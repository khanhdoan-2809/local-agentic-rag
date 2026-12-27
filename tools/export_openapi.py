"""Write the API contracts to docs/: openapi.json (chat) and openapi-admin.json (admin).

Run it after a deliberate API change and commit the files: the diff shows
reviewers exactly what changes for clients. tests/test_api_contract.py fails
while a file and the code disagree.

Usage:
    python tools/export_openapi.py
"""

from __future__ import annotations

import json
from pathlib import Path

from rag_assistant import api
from rag_assistant.api import admin_main

DOCS = Path(__file__).parent.parent / "docs"
CONTRACTS = {"openapi.json": api.app, "openapi-admin.json": admin_main.app}


def main() -> None:
    for name, app in CONTRACTS.items():
        text = json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"
        (DOCS / name).write_text(text, encoding="utf-8", newline="\n")
        print(f"Wrote {DOCS / name}")


if __name__ == "__main__":
    main()
