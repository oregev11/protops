import sys

from protops_cli.main import main

sys.exit(main())   # takes its hub from the environment only; the login file is read by `protops_cli.launcher` (bin/protops)
