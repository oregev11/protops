"""Entry point of the `protops` command (`bin/protops`): like `python -m protops_cli`, but the API you logged in to wins
over an `export PROTOPS_API_URL=…` left in the terminal. Scripts and tests keep using `python -m protops_cli`.

    python -m protops_cli.launcher run list
"""

import os
import sys

from protops_cli.main import Context, main
from protops_cli.pycheck import python_warning
from protops_cli.remote import Remote
from protops_config.settings_file import load_settings

# The login is read HERE and nowhere else, so a runner, a script or the API can never pick up a developer's login by accident.
# `up` and `infra` only run this checkout's scripts, which take the terminal's environment (`export AWS_REGION=…`): no login for them.
# `up` and `infra` only run this checkout's scripts, which take the terminal's environment (`export AWS_REGION=…`): no login for them.
settings_file = None if sys.argv[1:2] in (["up"], ["infra"]) else load_settings()
_warning = python_warning(sys.version_info)
if _warning:
    print(f"warning: {_warning}", file=sys.stderr)
sys.exit(main(ctx=Context(remote=Remote.from_env(os.environ), settings_file=settings_file)))
