# Security policy

## Reporting a vulnerability

Please **do not open a public issue** for a security problem. Use GitHub's private reporting instead: on this repository open the
**Security** tab, choose **Report a vulnerability**, and describe what you found and how to reproduce it. Only the maintainers can see it.

You will get an answer within a week. We will tell you when a fix is released and, if you wish, credit you in the release notes.

## What is in scope

- The protops API, CLI, runner and the scripts in this repository, and the platform image published to GitHub Container Registry.
- Secrets or credentials that were committed by mistake (also say if one is still valid).

Out of scope: weaknesses in third-party models or weights fetched by `models/*/Dockerfile` (report those upstream), and the trust model of
a lab or cloud setup that you configured yourself (multi-user access is trust-based in v1, see [docs/config-audit.md](docs/config-audit.md)).

## Supported versions

Only the latest release receives fixes while the project is at version 0.x.
