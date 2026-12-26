-- Creates the three database users the app logs in with
--
--   rag_owner   migrations and create-admin: owns the tables
--   rag_admin   the admin API
--   rag_chat    the chat API
--

\set ON_ERROR_STOP on

\set owner_password ''
\set admin_password ''
\set chat_password ''
\getenv owner_password RAG_OWNER_PASSWORD
\getenv admin_password RAG_ADMIN_PASSWORD
\getenv chat_password RAG_CHAT_PASSWORD

SELECT :'owner_password' <> '' AND :'admin_password' <> '' AND :'chat_password' <> ''
    AS passwords_set \gset
\if :passwords_set
\else
DO $$ BEGIN
    RAISE EXCEPTION 'Set RAG_OWNER_PASSWORD, RAG_ADMIN_PASSWORD and RAG_CHAT_PASSWORD';
END $$;
\endif

BEGIN;

SELECT format('CREATE ROLE %I LOGIN', name)
FROM unnest(ARRAY['rag_owner', 'rag_admin', 'rag_chat']) AS name
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = name)
\gexec

ALTER ROLE rag_owner PASSWORD :'owner_password';
ALTER ROLE rag_admin PASSWORD :'admin_password';
ALTER ROLE rag_chat PASSWORD :'chat_password';

REVOKE ALL ON DATABASE :"DBNAME" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"DBNAME" TO rag_owner, rag_admin, rag_chat;

REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO rag_owner;
GRANT USAGE ON SCHEMA public TO rag_admin, rag_chat;

COMMIT;
