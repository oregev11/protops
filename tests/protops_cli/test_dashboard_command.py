"""`protops dashboard` prints the web UI's address."""

import io

import pytest

from protops_cli.main import Context, main


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("PROTOPS_API_URL", raising=False)
    monkeypatch.delenv("PROTOPS_API_KEY", raising=False)


def dashboard():
    out = io.StringIO()
    return main(["dashboard"], Context(out=out)), out.getvalue()


def test_prints_the_local_compose_address_by_default():
    assert dashboard() == (0, "http://localhost:8000/\n")


def test_prints_the_api_url_when_set(monkeypatch):
    monkeypatch.setenv("PROTOPS_API_URL", "https://hub.example.com")
    assert dashboard() == (0, "https://hub.example.com/\n")


def test_a_key_rides_along_as_the_first_visit_query(monkeypatch):
    monkeypatch.setenv("PROTOPS_API_URL", "http://10.0.0.5:8000/")
    monkeypatch.setenv("PROTOPS_API_KEY", "a b/c")
    assert dashboard() == (0, "http://10.0.0.5:8000/?key=a%20b%2Fc\n")


def test_an_empty_api_url_counts_as_unset(monkeypatch):
    monkeypatch.setenv("PROTOPS_API_URL", "")
    assert dashboard() == (0, "http://localhost:8000/\n")
