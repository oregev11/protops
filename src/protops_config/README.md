# protops_config: settings every process reads the same way

| Module | Does |
|---|---|
| `config.py`, `apikey.py`, `version.py` | env-var settings, the API key check, the code version |
| `settings_file.py` | the CLI's login file: `settings_path`, `parse`, `load_settings`, `save_settings` |

## The login file

`protops login` writes `~/.config/protops/env` (`$XDG_CONFIG_HOME` honoured, mode 600). `load_settings()` is called by
`protops_cli/__main__.py` only, so the API, runners and tests never read a developer's file.

The file is `$PROTOPS_ENV_FILE`, else `~/.config/protops/env`. Only `PROTOPS_*` and `AWS_REGION` are read.
One rule: only `protops` (`bin/protops` -> `protops_cli.launcher`) reads it, and the login **always wins** over exported `PROTOPS_API_URL/KEY/REGISTRY` and `AWS_REGION`; names the file lacks are dropped.
`python -m protops_cli` (scripts, tests), the API, runners and rented VMs never read it.

```bash
protops login --url http://localhost:8000 && protops whoami
```

## Tests

```bash
pipenv run pytest tests/protops_config -q
```
