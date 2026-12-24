"""Write the API contract to docs/openapi.json.

Run it after a deliberate API change and commit the file: the diff shows
reviewers exactly what changes for clients. tests/test_api_contract.py fails
while the file and the code disagree.

Usage:
    python tools/export_openapi.py
"""

from __future__ import annotations

import json
from pathlib import Path

from rag_assistant.api import app

OUTPUT = Path(__file__).parent.parent / "docs" / "openapi.json"


def main() -> None:
    text = json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"
    OUTPUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"Wrote {OUTPUT}")


if __name__ == "__main__":
    main()
