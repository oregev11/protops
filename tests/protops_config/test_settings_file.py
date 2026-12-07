"""The settings file the CLI reads when the terminal has none."""

import stat

from protops_config.settings_file import load_settings, parse, save_settings, settings_path


def test_parse_skips_comments_and_strips_export_and_quotes():
    assert parse("# c\n\nexport PROTOPS_API_URL=\"https://h\"\nPROTOPS_API_KEY='k'\nnonsense\n") == {
        "PROTOPS_API_URL": "https://h", "PROTOPS_API_KEY": "k"}


def test_the_login_replaces_what_the_terminal_exports_and_drops_the_other_hubs_key(tmp_path):
    file = tmp_path / "env"
    file.write_text("PROTOPS_API_URL=http://localhost:8000\nPATH=/evil\nPROTOPS_LAUNCHER=ssh\n")   # a local login: no key, no registry
    env = {"PROTOPS_ENV_FILE": str(file), "PROTOPS_API_URL": "https://cloud", "PROTOPS_API_KEY": "cloudkey", "PROTOPS_REGISTRY": "cloud.ecr"}
    assert load_settings(env) == file
    assert env == {"PROTOPS_ENV_FILE": str(file), "PROTOPS_API_URL": "http://localhost:8000"}   # the four login names only: not PATH, not PROTOPS_LAUNCHER


def test_without_a_login_file_the_terminals_settings_stay(tmp_path):
    env = {"PROTOPS_ENV_FILE": str(tmp_path / "none"), "PROTOPS_API_URL": "https://cloud"}
    assert load_settings(env) is None and env["PROTOPS_API_URL"] == "https://cloud"


def test_save_writes_a_private_file_with_the_login_names_only(tmp_path):
    env = {"XDG_CONFIG_HOME": str(tmp_path)}
    path = save_settings({"PROTOPS_API_URL": "https://h", "PROTOPS_API_KEY": "k", "PROTOPS_REGISTRY": "", "DATABASE_URL": "x"}, env)
    assert path == settings_path(env) == tmp_path / "protops" / "env"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert parse(path.read_text()) == {"PROTOPS_API_URL": "https://h", "PROTOPS_API_KEY": "k"}
