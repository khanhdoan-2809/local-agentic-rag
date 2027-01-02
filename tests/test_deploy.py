"""The files in deploy/: what a server opens, and deploy.sh with a stand-in for docker."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

DEPLOY = Path(__file__).parent.parent / "deploy"

# Succeeds, except for `up` with a release that is broken, and `pull` if asked to.
DOCKER = """#!/bin/sh
echo "$*" >> "$CALLS"
case "$*" in
    *redis-cli*) exit 1 ;; # not running
    *" pull "*) [ -z "$PULL_FAILS" ] ;;
    "compose up "*) ! grep -q ":v6.6.6" compose.yml ;;
esac
"""


def services(name: str) -> dict:
    return yaml.safe_load((DEPLOY / name).read_text(encoding="utf-8"))["services"]


def test_the_chat_server_opens_only_the_page():
    chat = services("compose.prod.yml")

    assert {name: service.get("ports") for name, service in chat.items()} == {
        "ui": ["80:80", "443:443"],
        "api": ["127.0.0.1:8000:8000"],
        "redis": None,
    }


def test_the_page_logs_in_at_its_own_address():
    chat = services("compose.prod.yml")
    host = chat["ui"]["environment"]["SITE_ADDRESS"]

    assert host.startswith("${CHAT_HOST:?")
    assert chat["api"]["environment"]["CHAT_ORIGIN"] == f"https://{host}"


def test_the_internet_reaches_only_the_contract_of_the_chat_api():
    """Not the logins that answer with a refresh token, nor /docs or /metrics."""

    caddyfile = (DEPLOY.parent / "web" / "chat" / "Caddyfile").read_text(encoding="utf-8")
    handlers = re.findall(r"^\thandle (.+) \{\n\t\t(\w+)", caddyfile, re.MULTILINE)

    assert "@for_scripts path /api/v1/auth/login* /api/v1/auth/refresh*\n" in caddyfile
    assert handlers == [
        ("@for_scripts", "respond"),
        ("/api/v1/*", "request_body"),
        ("/api/*", "respond"),
    ]


def test_the_admin_api_is_only_open_to_its_own_server():
    admin = services("compose.admin.yml")

    assert admin["admin-api"]["ports"] == ["127.0.0.1:8001:8001"]
    assert admin["admin-ui"]["environment"]["ADMIN_API"] == "127.0.0.1:8001"


def test_each_api_believes_only_the_container_in_front_of_it():
    chat = services("compose.prod.yml")
    admin = yaml.safe_load((DEPLOY / "compose.admin.yml").read_text(encoding="utf-8"))
    [network] = admin["networks"]["rag"]["ipam"]["config"]
    environment = admin["services"]["admin-api"]["environment"]

    ui = chat["ui"]["networks"]["rag"]["ipv4_address"]
    assert chat["api"]["environment"]["FORWARDED_ALLOW_IPS"] == ui
    assert environment["FORWARDED_ALLOW_IPS"] == network["gateway"]


@pytest.fixture
def server(tmp_path):
    """deploy(tag, server, **env): run deploy.sh in a folder like /opt/rag."""

    if not shutil.which("flock"):
        pytest.skip("deploy.sh runs on Linux")

    root, bin_folder = tmp_path / "rag", tmp_path / "bin"
    root.mkdir()
    bin_folder.mkdir()
    docker = bin_folder / "docker"
    docker.write_text(DOCKER)
    docker.chmod(0o755)
    calls = tmp_path / "calls"

    def deploy(tag: str, name: str = "chat", **env: str) -> tuple[int, list[str], str]:
        calls.write_text("")
        result = subprocess.run(
            ["sh", str(DEPLOY / "deploy.sh"), tag, name],
            env={
                "PATH": f"{bin_folder}:{os.environ['PATH']}",
                "RAG_DIR": str(root),
                "SOURCE": DEPLOY.as_uri(),
                "CALLS": str(calls),
                "PULL_FAILS": "",
                **env,
            },
            capture_output=True,
            text=True,
            timeout=60,
        )
        return result.returncode, calls.read_text().splitlines(), result.stderr

    deploy.root = root  # type: ignore[attr-defined]
    return deploy


def running(server, file: str = "compose.yml") -> str:
    """The release that a compose file starts."""

    text = (server.root / file).read_text()
    assert "IMAGE_TAG:" not in text
    [tag] = {line.rsplit(":", 1)[1] for line in text.splitlines() if "image: ghcr.io" in line}
    return tag


@pytest.mark.parametrize(("name", "api"), [("chat", "api"), ("admin", "admin-api")])
def test_a_release_updates_the_api_first(server, name, api):
    code, calls, errors = server("v1.0.0", name)

    assert code == 0, errors
    assert running(server) == running(server, "compose.last-good.yml") == "v1.0.0"
    ups = [call for call in calls if call.startswith("compose up")]
    assert ups[0].endswith(f" {api}")
    assert calls.index(ups[0]) > next(i for i, call in enumerate(calls) if " pull " in call)
    assert calls[-1] == "image prune -af"


def test_a_release_that_does_not_start_is_rolled_back(server):
    server("v1.0.0")

    code, calls, errors = server("v6.6.6")

    assert code == 1
    assert "The last good release runs again" in errors
    assert running(server) == running(server, "compose.last-good.yml") == "v1.0.0"
    assert not any("logs" in call for call in calls)  # they would be public


def test_the_first_release_has_nothing_to_go_back_to(server):
    code, _, errors = server("v6.6.6")

    assert code == 1
    assert "no earlier release" in errors
    assert not (server.root / "compose.last-good.yml").exists()


def test_a_failed_download_changes_nothing(server):
    server("v1.0.0")

    code, calls, _ = server("v2.0.0", PULL_FAILS="yes")

    assert code != 0
    assert running(server) == "v1.0.0"
    assert not any(call.startswith("compose up") for call in calls)


def test_an_unknown_server_is_refused(server):
    assert server("v1.0.0", "database")[0] == 2
