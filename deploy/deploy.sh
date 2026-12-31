#!/bin/sh
# Install a release on this server, or go back to the last good one.
#
#   sh deploy.sh v0.4.0 chat|admin
#
# Run by the release workflow (deploy-over-ssm.sh). Exits with 1 when the new
# release didn't get healthy, also when the last good one runs again.
set -eu

TAG=${1:?usage: deploy.sh <tag> chat|admin}
SERVER=${2:?usage: deploy.sh <tag> chat|admin}
SOURCE=${SOURCE:-https://raw.githubusercontent.com/khanhdoan-2809/local-agentic-rag/$TAG/deploy}

case "$SERVER" in
    chat) COMPOSE=compose.prod.yml API=api ;;
    admin) COMPOSE=compose.admin.yml API=admin-api ;;
    *) echo "The server is chat or admin, not $SERVER" >&2; exit 2 ;;
esac

cd "${RAG_DIR:-/opt/rag}"

# A command that started late must not run into the next deploy.
exec 9>deploy.lock
flock -n 9 || { echo "Another deploy is running" >&2; exit 1; }

start() {
    # The API first: the old UI works with a new API, and stays up until then.
    docker compose up -d --wait --wait-timeout 300 "$API" &&
        docker compose up -d --wait --wait-timeout 180 --remove-orphans &&
        # Compose doesn't notice a change of only the Caddyfile inside its file.
        { [ "$SERVER" = admin ] || docker compose up -d --wait --no-deps --force-recreate proxy; }
}

# --- Until the swap nothing changes for the users ---

curl -fsSL "$SOURCE/$COMPOSE" -o compose.next.yml
sed -i "s/\${IMAGE_TAG[^}]*}/$TAG/" compose.next.yml
docker compose -f compose.next.yml config --quiet
timeout 600 docker compose -f compose.next.yml pull --quiet --policy missing

if [ "$SERVER" = chat ]; then
    # While Redis still runs, or `up` restarts it empty.
    curl -fsSL "$SOURCE/redis-enable-aof.sh" -o redis-enable-aof.sh
    sh redis-enable-aof.sh
fi

# --- The swap ---

mv compose.next.yml compose.yml

if start; then
    # Later, `docker compose up` by hand and the next rollback use this version.
    cp compose.yml compose.last-good.yml
    docker image prune -af >/dev/null
    echo "$TAG is running."
    exit 0
fi

# No logs here: this output ends up in the workflow run, which anyone can read.
docker compose ps -a --format '{{.Service}}: {{.Status}}' >&2 || true
echo "$TAG did not get healthy. The reason is in 'docker compose logs' on the server." >&2

if [ ! -f compose.last-good.yml ]; then
    echo "There is no earlier release to go back to." >&2
    exit 1
fi

cp compose.last-good.yml compose.yml

if start; then
    docker image prune -af >/dev/null
    echo "The last good release runs again." >&2
else
    echo "The last good release doesn't start either." >&2
fi

exit 1
