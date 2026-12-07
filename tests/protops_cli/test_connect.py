"""`protops login` / `whoami`: connect a terminal once, and check the connection."""

import io

import httpx
import pytest

from protops_cli.connect import Hub, check_hub, describe, same_code
from protops_cli.main import Context, main
from protops_config.settings_file import parse


def http(routes: dict) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(lambda r: routes.get(r.url.path) or httpx.Response(404)))


def ok(**body):
    return httpx.Response(200, json=body)


def test_a_hub_that_answers_with_the_key_reports_its_code_and_registry():
    client = http({"/api/health": ok(status="ok"), "/api/v1/version": ok(code="625b82c3aaaa", registry="r.example", storage="s3://b")})
    assert check_hub("https://hub/", "k", client) == Hub("https://hub", True, True, "625b82c3aaaa", "r.example", "s3://b")


def test_whoami_prints_the_storage_and_how_to_look_inside_an_s3_one():
    s3 = describe(Hub("https://hub", True, True, "c", None, "s3://protops-storage-1"), "c", "env")
    assert "storage:  s3://protops-storage-1   (look inside: scripts/cloud/s3.sh ls)" in s3
    assert "storage:  data/storage" in describe(Hub("https://hub", True, True, "c", None, "data/storage"), "c", "env")


def test_a_refused_key_and_an_unreachable_api_say_what_is_wrong():
    refuse = http({"/api/health": ok(status="ok"), "/api/v1/version": httpx.Response(401)})
    assert "refused this one" in check_hub("https://hub", "bad", refuse).problem
    assert "wants a key" in check_hub("https://hub", None, refuse).problem
    assert "can't reach" in check_hub("https://hub", None, http({"/api/health": httpx.Response(502)})).problem


def test_a_server_error_on_the_version_route_is_a_problem_not_a_traceback():
    hub = check_hub("https://hub", "k", http({"/api/health": ok(status="ok"), "/api/v1/version": httpx.Response(502)}))
    assert hub.reachable and not hub.key_ok and "502" in hub.problem


def test_an_api_without_the_version_route_is_old_not_broken():
    hub = check_hub("https://hub", "k", http({"/api/health": ok(status="ok")}))
    assert hub.key_ok and hub.old


def test_describe_flags_a_hub_that_runs_other_code():
    lines = describe(Hub("https://hub", True, True, "625b82c3aaaa" * 3, "r"), "e03a7c98bbbb", "protops.env")
    assert "API runs 625b82c3aaaa, this checkout is e03a7c98bbbb" in lines[-1] and "restart_api.sh" in lines[-1]
    assert "runs this checkout" in describe(Hub("u", True, True, "e03a7c98bbbbX"), "e03a7c98bbbb-dirty", "x")[-1]
    assert "older than this checkout" in describe(Hub("u", True, True, old=True), "e03a", "x")[-1]


def test_same_code():
    assert same_code("abc" * 5, "abc" * 5 + "-dirty") and not same_code(None, "abc")


def run(argv, hub, monkeypatch, tmp_path, env=None):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    for name in ("PROTOPS_API_URL", "PROTOPS_API_KEY", "PROTOPS_ENV_FILE"):
        monkeypatch.delenv(name, raising=False)
    for name, value in (env or {}).items():
        monkeypatch.setenv(name, value)
    out, seen = io.StringIO(), []
    ctx = Context(out=out, check_hub=lambda url, key: seen.append((url, key)) or hub)
    return main(argv, ctx), out.getvalue(), seen


def test_login_checks_then_remembers_url_key_registry_and_region(monkeypatch, tmp_path):
    hub = Hub("https://hub", True, True, "625b82c3aaaa", "123456789012.dkr.ecr.us-east-2.amazonaws.com")
    code, out, seen = run(["login", "--url", "https://hub/", "--key", "k3y"], hub, monkeypatch, tmp_path)
    assert code == 0 and seen == [("https://hub/", "k3y")] and "logged in to https://hub" in out
    saved = parse((tmp_path / "cfg" / "protops" / "env").read_text())
    assert saved == {"PROTOPS_API_URL": "https://hub", "PROTOPS_API_KEY": "k3y",
                     "PROTOPS_REGISTRY": "123456789012.dkr.ecr.us-east-2.amazonaws.com", "AWS_REGION": "us-east-2"}


def test_login_from_the_clouds_protops_env(monkeypatch, tmp_path):
    (tmp_path / "protops.env").write_text("PROTOPS_API_URL=https://18-1.sslip.io\nPROTOPS_API_KEY=abc\nPROTOPS_REGISTRY=reg\nAWS_REGION=eu-west-1\n")
    code, _, seen = run(["login", "--from", str(tmp_path / "protops.env")], Hub("u", True, True), monkeypatch, tmp_path)
    assert code == 0 and seen == [("https://18-1.sslip.io", "abc")]
    assert parse((tmp_path / "cfg" / "protops" / "env").read_text())["AWS_REGION"] == "eu-west-1"


def test_login_never_sends_or_saves_the_last_hubs_key_to_another_hub(monkeypatch, tmp_path):
    code, _, seen = run(["login", "--url", "http://localhost:8000"], Hub("u", True, True), monkeypatch, tmp_path, {"PROTOPS_API_KEY": "cloudkey"})
    assert code == 0 and seen == [("http://localhost:8000", None)]
    assert "PROTOPS_API_KEY" not in parse((tmp_path / "cfg" / "protops" / "env").read_text())


def test_login_saves_nothing_when_the_api_says_no(monkeypatch, tmp_path, capsys):
    code, _, _ = run(["login", "--url", "https://hub", "--key", "x"], Hub("https://hub", True, False, problem="the API wants a key and refused this one"), monkeypatch, tmp_path)
    assert code == 2 and "not saved: the API wants a key and refused this one" in capsys.readouterr().err
    assert not (tmp_path / "cfg").exists()


def test_login_without_an_address_explains(monkeypatch, tmp_path, capsys):
    assert run(["login"], Hub("u"), monkeypatch, tmp_path)[0] == 2
    assert "--from protops_aws.env" in capsys.readouterr().err


def test_whoami_without_an_api_says_how_to_connect(monkeypatch, tmp_path, capsys):
    assert run(["whoami"], Hub("u"), monkeypatch, tmp_path)[0] == 2
    assert "protops login" in capsys.readouterr().err


def test_whoami_prints_the_connection_and_exits_1_when_the_key_is_refused(monkeypatch, tmp_path):
    good = Hub("http://api", True, True, "e03a7c98bbbb")
    code, out, _ = run(["whoami"], good, monkeypatch, tmp_path, {"PROTOPS_API_URL": "http://api"})
    assert code == 0 and "API:      http://api   (from this terminal's environment)" in out and "reachable, key accepted" in out
    code, out, _ = run(["whoami"], Hub("http://api", True, False, problem="refused"), monkeypatch, tmp_path, {"PROTOPS_API_URL": "http://api"})
    assert code == 1 and "status:   refused" in out


def test_the_dashboard_opens_the_browser_only_when_asked(monkeypatch, tmp_path):
    opened = []
    monkeypatch.setenv("PROTOPS_API_URL", "http://api:8000")
    monkeypatch.delenv("PROTOPS_API_KEY", raising=False)
    out = io.StringIO()
    main(["dashboard"], Context(out=out, open_url=opened.append))
    assert opened == [] and out.getvalue() == "http://api:8000/\n"
    main(["dashboard", "--open"], Context(out=out, open_url=lambda url: opened.append(url) or True))
    assert opened == ["http://api:8000/"]


def test_whoami_names_the_login_file_it_used(monkeypatch):
    from pathlib import Path

    monkeypatch.setenv("PROTOPS_API_URL", "http://api")
    out = io.StringIO()
    ctx = Context(out=out, check_hub=lambda url, key: Hub(url, True, True, "e03a7c98bbbb"), settings_file=Path("/home/me/.config/protops/env"))
    assert main(["whoami"], ctx) == 0
    assert "API:      http://api   (from /home/me/.config/protops/env)" in out.getvalue()
