-- The tables, the two password functions and the rights of rag_chat and rag_admin.
--
-- Run it by hand as rag_owner, after create-db-users.sql. The app never runs it.
-- Safe to run again: it adds what is missing and sets the rights anew. It never
-- changes a column that exists.

BEGIN;

CREATE TABLE IF NOT EXISTS users (
    id UUID NOT NULL,
    email TEXT NOT NULL,
    full_name TEXT,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user',
    is_active BOOLEAN NOT NULL DEFAULT true,
    failed_login_count INTEGER NOT NULL DEFAULT 0,
    locked_until TIMESTAMPTZ,
    admin_failed_login_count INTEGER NOT NULL DEFAULT 0,
    admin_locked_until TIMESTAMPTZ,
    password_changed_at TIMESTAMPTZ,
    last_login_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT pk_users PRIMARY KEY (id),
    CONSTRAINT uq_users_email UNIQUE (email),
    CONSTRAINT ck_users_role CHECK (role IN ('user', 'admin'))
);
CREATE INDEX IF NOT EXISTS ix_users_created_at ON users (created_at);

CREATE TABLE IF NOT EXISTS auth_sessions (
    id UUID NOT NULL,
    user_id UUID NOT NULL,
    app TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_used_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    revoke_reason TEXT,
    ip TEXT,
    user_agent TEXT,
    CONSTRAINT pk_auth_sessions PRIMARY KEY (id),
    CONSTRAINT ck_auth_sessions_app CHECK (app IN ('chat', 'admin')),
    CONSTRAINT fk_auth_sessions_user_id FOREIGN KEY (user_id)
        REFERENCES users (id) ON DELETE CASCADE
);
-- For a database from before the audit log.
ALTER TABLE auth_sessions
    ADD COLUMN IF NOT EXISTS last_used_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ADD COLUMN IF NOT EXISTS revoke_reason TEXT,
    ADD COLUMN IF NOT EXISTS ip TEXT,
    ADD COLUMN IF NOT EXISTS user_agent TEXT;
CREATE INDEX IF NOT EXISTS ix_auth_sessions_user_id ON auth_sessions (user_id);

CREATE TABLE IF NOT EXISTS refresh_tokens (
    id UUID NOT NULL,
    session_id UUID NOT NULL,
    token_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    used_at TIMESTAMPTZ,
    CONSTRAINT pk_refresh_tokens PRIMARY KEY (id),
    CONSTRAINT uq_refresh_tokens_token_hash UNIQUE (token_hash),
    CONSTRAINT fk_refresh_tokens_session_id FOREIGN KEY (session_id)
        REFERENCES auth_sessions (id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_refresh_tokens_session_id ON refresh_tokens (session_id);

CREATE TABLE IF NOT EXISTS password_reset_tokens (
    id UUID NOT NULL,
    user_id UUID NOT NULL,
    created_by UUID,
    purpose TEXT NOT NULL,
    token_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    used_at TIMESTAMPTZ,
    CONSTRAINT pk_password_reset_tokens PRIMARY KEY (id),
    CONSTRAINT uq_password_reset_tokens_token_hash UNIQUE (token_hash),
    CONSTRAINT ck_password_reset_tokens_purpose CHECK (purpose IN ('setup', 'reset')),
    CONSTRAINT fk_password_reset_tokens_user_id FOREIGN KEY (user_id)
        REFERENCES users (id) ON DELETE CASCADE,
    CONSTRAINT fk_password_reset_tokens_created_by FOREIGN KEY (created_by)
        REFERENCES users (id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS ix_password_reset_tokens_user_id
    ON password_reset_tokens (user_id);

CREATE TABLE IF NOT EXISTS audit_logs (
    id UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor_id UUID,
    action TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT,
    changes JSON NOT NULL,
    ip TEXT,
    request_id TEXT,
    CONSTRAINT pk_audit_logs PRIMARY KEY (id),
    CONSTRAINT fk_audit_logs_actor_id FOREIGN KEY (actor_id)
        REFERENCES users (id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS ix_audit_logs_created_at ON audit_logs (created_at);
CREATE INDEX IF NOT EXISTS ix_audit_logs_actor_id ON audit_logs (actor_id);
CREATE INDEX IF NOT EXISTS ix_audit_logs_target_type_target_id
    ON audit_logs (target_type, target_id);

CREATE TABLE IF NOT EXISTS usage_events (
    id UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    user_id UUID NOT NULL,
    model TEXT NOT NULL,
    outcome TEXT NOT NULL,
    cache_hit BOOLEAN NOT NULL,
    llm_calls INTEGER NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    CONSTRAINT pk_usage_events PRIMARY KEY (id),
    CONSTRAINT fk_usage_events_user_id FOREIGN KEY (user_id)
        REFERENCES users (id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_usage_events_created_at ON usage_events (created_at);
CREATE INDEX IF NOT EXISTS ix_usage_events_user_id_created_at
    ON usage_events (user_id, created_at);

CREATE TABLE IF NOT EXISTS paused_questions (
    user_id UUID NOT NULL,
    chat_id TEXT NOT NULL,
    version TEXT NOT NULL,
    state BYTEA NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT pk_paused_questions PRIMARY KEY (user_id, chat_id),
    CONSTRAINT fk_paused_questions_user_id FOREIGN KEY (user_id)
        REFERENCES users (id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_paused_questions_expires_at ON paused_questions (expires_at);


-- rag_chat may not write users.password_hash. These two run with the rights of
-- rag_owner and do only what their name says.

-- Hashes the token itself: rag_chat can read the hashes, and must not be able to
-- use one. Returns the user, or NULL when the token doesn't work.
CREATE OR REPLACE FUNCTION use_password_token(token TEXT, new_password_hash TEXT)
RETURNS UUID
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
    hashed TEXT := encode(sha256(convert_to(token, 'UTF8')), 'hex');
    owner_id UUID;
BEGIN
    -- The user row first, like every other change to an account.
    SELECT u.id INTO owner_id
    FROM users u JOIN password_reset_tokens t ON t.user_id = u.id
    WHERE t.token_hash = hashed AND u.is_active
    FOR NO KEY UPDATE OF u;

    UPDATE password_reset_tokens t SET used_at = now()
    WHERE t.token_hash = hashed AND t.user_id = owner_id
      AND t.used_at IS NULL AND t.expires_at > now();

    IF NOT FOUND THEN
        RETURN NULL;
    END IF;

    UPDATE users SET password_hash = new_password_hash, password_changed_at = now(),
                     updated_at = now()
    WHERE id = owner_id;

    RETURN owner_id;
END $$;

-- For normal users only: an admin changes the password in the portal.
CREATE OR REPLACE FUNCTION change_user_password(target UUID, old_hash TEXT, new_hash TEXT)
RETURNS BOOLEAN
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
BEGIN
    UPDATE users SET password_hash = new_hash, password_changed_at = now(),
                     updated_at = now()
    WHERE id = target AND password_hash = old_hash AND role = 'user' AND is_active;

    RETURN FOUND;
END $$;


REVOKE ALL ON users, auth_sessions, refresh_tokens, password_reset_tokens, audit_logs,
    usage_events, paused_questions FROM PUBLIC, rag_chat, rag_admin;
REVOKE ALL ON FUNCTION use_password_token, change_user_password
    FROM PUBLIC, rag_chat, rag_admin;

GRANT SELECT, UPDATE (last_login_at, updated_at, failed_login_count, locked_until)
    ON users TO rag_chat;
GRANT SELECT, INSERT, UPDATE (last_used_at, revoked_at, revoke_reason)
    ON auth_sessions TO rag_chat;
GRANT SELECT, INSERT, UPDATE (used_at) ON refresh_tokens TO rag_chat;
GRANT SELECT ON password_reset_tokens TO rag_chat;
GRANT INSERT ON audit_logs, usage_events TO rag_chat;
-- Not for rag_admin: the state holds what the user asked.
GRANT SELECT, INSERT, DELETE, UPDATE (version, state, expires_at)
    ON paused_questions TO rag_chat;
GRANT EXECUTE ON FUNCTION use_password_token, change_user_password TO rag_chat;

GRANT SELECT, INSERT, UPDATE ON users TO rag_admin;
GRANT SELECT, INSERT, DELETE, UPDATE (last_used_at, revoked_at, revoke_reason)
    ON auth_sessions TO rag_admin;
GRANT SELECT, INSERT, UPDATE (used_at) ON refresh_tokens TO rag_admin;
GRANT SELECT, INSERT, DELETE, UPDATE (used_at) ON password_reset_tokens TO rag_admin;
GRANT SELECT, INSERT ON audit_logs TO rag_admin;
GRANT SELECT ON usage_events TO rag_admin;
GRANT EXECUTE ON FUNCTION use_password_token TO rag_admin;

COMMIT;
