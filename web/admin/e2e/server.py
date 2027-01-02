"""The real admin API on a throwaway database, for the browser tests."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).parents[3] / "tests"))
sys.path.insert(0, str(Path(__file__).parents[2]))

from accounts_database import PASSWORD, add_user
from e2e_database import throwaway_database

from rag_shared.auth.passwords import hash_password
from rag_shared.db import create_db_engine

with throwaway_database("rag_admin_e2e") as url:
    owner = create_db_engine(url("rag_owner"))
    assert owner is not None
    an = add_user(owner, full_name="An", role="admin", password_hash=hash_password(PASSWORD))

    with owner.begin() as connection:
        for days, outcome in [(0, "ok"), (0, "error"), (3, "ok")]:
            connection.execute(
                text(
                    "INSERT INTO usage_events (id, created_at, user_id, model, outcome, "
                    "cache_hit, llm_calls, input_tokens, output_tokens) VALUES "
                    "(gen_random_uuid(), now() - make_interval(days => :days), :an, 'm', "
                    ":outcome, false, 2, 1500, 200)"
                ),
                {"days": days, "an": an, "outcome": outcome},
            )

    owner.dispose()

    os.environ |= {
        "DATABASE_URL": url("rag_admin"),
        "JWT_SECRET": "for-the-browser-tests-only-0123456789",
        "ADMIN_ORIGIN": "http://localhost:4173",
        "LOGIN_RATE_LIMIT_PER_MINUTE": "0",
    }

    uvicorn.run("rag_admin.api:app", port=8011, log_level="warning")
