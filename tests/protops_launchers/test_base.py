"""The launcher registry and localhost aliasing."""

import pytest

from protops_launchers import LauncherError, get_launcher, launcher_names, localhost_alias
from protops_launchers.base import Launcher


def test_local_ssh_and_skypilot_are_registered_and_follow_the_protocol():
    assert launcher_names() == ["local", "skypilot", "ssh"]
    assert isinstance(get_launcher("local"), Launcher)
    assert isinstance(get_launcher("ssh", target="alice@lab-1"), Launcher)


def test_the_ssh_launcher_needs_a_target(monkeypatch):
    monkeypatch.delenv("PROTOPS_SSH_TARGET", raising=False)
    with pytest.raises(LauncherError, match="needs a target: --ssh user@host"):
        get_launcher("ssh")


def test_an_unknown_launcher_says_so():
    with pytest.raises(LauncherError, match="unknown launcher 'k8s'; available: local, ssh, skypilot"):
        get_launcher("k8s")


@pytest.mark.parametrize("url, expected", [
    ("postgresql+psycopg2://u:p@localhost:5544/protops", "postgresql+psycopg2://u:p@host.docker.internal:5544/protops"),
    ("http://127.0.0.1:8101", "http://host.docker.internal:8101"),
    ("http://localhost:8101/", "http://host.docker.internal:8101/"),
    ("postgresql://u:p@db.example.com:5432/protops", "postgresql://u:p@db.example.com:5432/protops"),
    ("http://mock-model:8000", "http://mock-model:8000"),
    (None, None),
])
def test_localhost_urls_point_at_the_host_from_a_container(url, expected):
    assert localhost_alias(url, "host.docker.internal") == expected


def test_no_alias_leaves_urls_alone():
    assert localhost_alias("http://localhost:8101", None) == "http://localhost:8101"


def test_n_parallel_is_split_off_for_cloud_launchers():
    from protops_launchers.base import split_n_parallel

    assert split_n_parallel(["--run", "RUN-7", "--n-parallel", "3", "--gpu", "T4"]) == (3, ["--run", "RUN-7", "--gpu", "T4"])
    assert split_n_parallel(["--run", "RUN-7", "--n-parallel=2"]) == (2, ["--run", "RUN-7"])
    assert split_n_parallel(["--run", "RUN-7"]) == (1, ["--run", "RUN-7"])
