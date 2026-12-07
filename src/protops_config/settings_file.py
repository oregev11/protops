"""The login file `protops login` writes: one hub's address, key, registry and region.

One rule: the `protops` command (`bin/protops` -> `protops_cli.launcher`) reads it, and there the login always wins over an
`export PROTOPS_API_URL=…` left in the terminal. Nothing else reads it: not `python -m protops_cli` (scripts and tests take
their hub from their own environment), not the API, not a runner or a rented VM. The file is `$PROTOPS_ENV_FILE`, else
`~/.config/protops/env`; only the four login names (`LOGIN_NAMES`) are read from it.

    PROTOPS_API_URL=https://hub.example.com
    PROTOPS_API_KEY=…

    load_settings()          # puts the login into os.environ; returns the file used (None: no login yet)
"""

import os
from pathlib import Path

LOGIN_NAMES = ("PROTOPS_API_URL", "PROTOPS_API_KEY", "PROTOPS_REGISTRY", "AWS_REGION")   # what `protops login` keeps


def settings_path(env: dict = os.environ) -> Path:
    """The file `protops login` writes: `$PROTOPS_ENV_FILE`, else `~/.config/protops/env` (`$XDG_CONFIG_HOME` honoured).

    Example:
        >>> settings_path({"PROTOPS_ENV_FILE": "/tmp/hub.env"})
        PosixPath('/tmp/hub.env')
        >>> settings_path({"XDG_CONFIG_HOME": "/cfg"})
        PosixPath('/cfg/protops/env')
    """
    if env.get("PROTOPS_ENV_FILE"):
        return Path(env["PROTOPS_ENV_FILE"]).expanduser()
    return Path(env.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "protops" / "env"


def parse(text: str) -> dict[str, str]:
    """`NAME=value` lines (a leading `export ` and matching quotes are fine); `#` lines and blanks are skipped.

    Example:
        >>> parse("# hub\\nPROTOPS_API_URL=https://h\\nexport PROTOPS_API_KEY='k'\\n")
        {'PROTOPS_API_URL': 'https://h', 'PROTOPS_API_KEY': 'k'}
    """
    values = {}
    for line in text.splitlines():
        line = line.strip().removeprefix("export ").strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[name.strip()] = value
    return values


def load_settings(env: dict = os.environ) -> Path | None:
    """Make the login the hub of this process: what the terminal exports for the login names is replaced by the file's, and a
    name the file lacks is dropped (a local login has no key, so another hub's key is never sent to it). The file used, or
    None when there is none (the environment is then left as it is).

    Example:
        >>> load_settings()        # ~/.config/protops/env holds the hub you logged in to last
        PosixPath('/home/alice/.config/protops/env')
    """
    path = settings_path(env)
    try:
        values = parse(path.read_text())
    except OSError:
        return None
    for name in LOGIN_NAMES:
        env.pop(name, None)
        if name in values:   # only the four login names: a hand-edited file cannot set anything else in the CLI's process
            env[name] = values[name]
    return path


def save_settings(values: dict[str, str], env: dict = os.environ) -> Path:
    """Write `values` (the login names only, empty ones dropped) as the settings file, readable by you alone.

    Example:
        >>> save_settings({"PROTOPS_API_URL": "https://hub.example.com", "PROTOPS_API_KEY": "k"})
        PosixPath('/home/alice/.config/protops/env')
    """
    path = settings_path(env)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{name}={values[name]}" for name in LOGIN_NAMES if values.get(name)]
    path.touch(mode=0o600)
    path.chmod(0o600)   # before the key goes in, also for a file that already existed
    path.write_text("# written by `protops login`; holds the API key, do not share or commit\n" + "\n".join(lines) + "\n")
    return path
