"""`scripts/up.sh` starts the laptop stack without the terminal's hub settings.

The script runs from a COPY in a temp folder, so it never reads or writes the real checkout's `.env`; `docker`, `curl`
and `openssl` are fakes. The fake `docker` records whether the key reached `docker compose`, never its value.
"""

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
FAKES = {
    "docker": '[ "$1" = compose ] && echo "$*" >> "$SEEN.args"; [ "$1" = compose ] && echo "key=${PROTOPS_API_KEY-unset} url=${PROTOPS_API_URL-unset}" >> "$SEEN"; exit 0',
    "curl": "echo '{\"status\":\"ok\"}'",
    "openssl": "echo 0123456789abcdef",
}


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "scripts").mkdir()
    for name in ("up.sh", "lib.sh"):
        shutil.copy(SCRIPTS / name, tmp_path / "scripts" / name)
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir()
    for name, body in FAKES.items():
        (bin_dir / name).write_text(f"#!/usr/bin/env bash\n{body}\n")
        (bin_dir / name).chmod(stat.S_IRWXU)
    return tmp_path


def up(repo, *args, **env):
    base = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "PROTOPS_", "AWS_"))}
    env = {**base, "PATH": f"{repo / 'fakebin'}:{os.environ['PATH']}", "SEEN": str(repo / "seen"), **env}
    return subprocess.run([str(repo / "scripts" / "up.sh"), *args], capture_output=True, text=True, timeout=60, cwd=repo, env=env)


def compose_calls(repo):
    return (repo / "seen").read_text().splitlines()


def test_a_key_exported_in_the_terminal_never_reaches_docker_compose(repo):
    done = up(repo, PROTOPS_API_KEY="cloud-key", PROTOPS_API_URL="https://hub.example")
    assert done.returncode == 0, done.stderr
    assert set(compose_calls(repo)) == {"key=unset url=unset"}
    assert "PROTOPS_API_KEY" not in (repo / ".env").read_text()   # a laptop API has no key


def test_lab_makes_its_key_in_env_and_ignores_the_terminals(repo):
    done = up(repo, "--lab", PROTOPS_API_KEY="cloud-key")
    assert done.returncode == 0, done.stderr
    assert "PROTOPS_API_KEY=0123456789abcdef" in (repo / ".env").read_text()
    assert "cloud-key" not in done.stdout + done.stderr


def test_lab_refuses_a_kept_env_that_has_no_key(repo):
    (repo / ".env").write_text("PROTOPS_TOKEN_SECRET=x\n")   # what a laptop run wrote
    done = up(repo, "--lab")
    assert done.returncode != 0 and "--lab needs an API key" in done.stderr
    assert not (repo / "seen").exists()   # nothing was started


URL = "postgresql+psycopg2://u:p@db.example:5432/protops?sslmode=require"


def test_database_url_goes_to_env_and_the_local_postgres_is_not_started(repo):
    done = up(repo, "--database-url", URL, DATABASE_URL="postgresql://the-pytest-db/x")
    assert done.returncode == 0, done.stderr
    env = (repo / ".env").read_text()
    assert f"PROTOPS_API_DATABASE_URL={URL}\n" in env and "PROTOPS_API_CONSOLE_DATABASE_URL=\n" in env
    calls = (repo / "seen.args").read_text()
    assert "up -d --no-deps api" in calls and "run --rm --no-deps migrate" in calls
    assert "postgres" not in calls and "the-pytest-db" not in done.stdout + done.stderr + env


def test_without_a_database_url_the_local_postgres_starts(repo):
    assert up(repo).returncode == 0
    assert "up -d postgres api" in (repo / "seen.args").read_text()


def test_a_different_database_url_than_the_kept_env_is_refused(repo):
    (repo / ".env").write_text("PROTOPS_API_DATABASE_URL=postgresql://old/x\n")
    done = up(repo, "--database-url", URL)
    assert done.returncode != 0 and "different PROTOPS_API_DATABASE_URL" in done.stderr
    assert not (repo / "seen").exists()


def test_a_database_url_that_is_not_postgres_is_refused(repo):
    done = up(repo, "--database-url", "mysql://x")
    assert done.returncode != 0 and "must look like postgresql" in done.stderr


def test_env_gets_the_users_uid_and_gid_so_compose_does_not_fall_back_to_1000(repo):
    done = up(repo)
    assert done.returncode == 0, done.stderr
    env = (repo / ".env").read_text().splitlines()
    assert f"UID={os.getuid()}" in env and f"GID={os.getgid()}" in env


def test_a_kept_env_without_uid_gets_it_and_one_with_a_uid_is_left_alone(repo):
    (repo / ".env").write_text("PROTOPS_TOKEN_SECRET=x\nUID=4242\n")   # an older .env, and a hand-set uid
    done = up(repo)
    assert done.returncode == 0, done.stderr
    env = (repo / ".env").read_text().splitlines()
    assert "UID=4242" in env and "UID=%d" % os.getuid() not in env
    assert f"GID={os.getgid()}" in env
