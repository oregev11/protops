"""Unified, env-var-based configuration.

Every value here comes from an env var, with a clear error if a
required one is missing — never a silent default. Nothing secret or
location-specific is ever hardcoded.
"""

import getpass
import os
from dataclasses import dataclass


class MissingConfigError(RuntimeError):
    """A required env var is not set."""


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise MissingConfigError(
            f"{name} is not set. protops takes all config from env vars "
            "only (nothing location-specific or secret is hardcoded)."
        )
    return value


def protops_user() -> str:
    """Who is acting, for `runs.submitted_by` and `runners.started_by`: `PROTOPS_USER`,
    else the OS user. v1 is trust-based: this is a label, not an identity check.

    Example:
        >>> protops_user()
        'alice'
    """
    return os.environ.get("PROTOPS_USER") or getpass.getuser()


@dataclass(frozen=True, slots=True)
class DatabaseConfig:
    """protops-db connection config."""

    url: str
    # Optional: the SQL console's own least-privilege login.
    console_url: str | None = None

    @classmethod
    def from_env(cls) -> "DatabaseConfig":
        return cls(url=require_env("DATABASE_URL"), console_url=os.environ.get("CONSOLE_DATABASE_URL") or None)


@dataclass(frozen=True, slots=True)
class StorageConfig:
    """protops-storage target selection — a local path or S3 (the stores), or `api` (a client
    of the API, which holds one of them).

    AWS credentials themselves are deliberately not read here: boto3
    already resolves `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`/
    `AWS_DEFAULT_REGION` from the environment on its own, so the S3
    target's client is built with no explicit credential args.
    """

    target: str
    local_path: str | None = None
    s3_bucket: str | None = None
    s3_region: str | None = None
    # `api`: no store of its own; every call goes to the API, which holds the real one.
    api_url: str | None = None
    api_token: str | None = None

    @property
    def uri(self) -> str:
        """Where the data lives, for people: `s3://bucket`, the local folder, or the API it is proxied to.

        >>> StorageConfig(target="s3", s3_bucket="protops-storage-1").uri
        's3://protops-storage-1'
        """
        return {"s3": f"s3://{self.s3_bucket}", "local": self.local_path}.get(self.target) or f"{self.api_url} (proxy)"

    @classmethod
    def from_env(cls) -> "StorageConfig":
        target = require_env("STORAGE_TARGET")
        if target == "local":
            return cls(target=target, local_path=require_env("STORAGE_LOCAL_PATH"))
        if target == "s3":
            return cls(
                target=target,
                s3_bucket=require_env("STORAGE_S3_BUCKET"),
                s3_region=os.environ.get("STORAGE_S3_REGION"),
            )
        if target == "api":
            return cls(target=target, api_url=require_env("PROTOPS_API_URL"), api_token=require_env("PROTOPS_API_TOKEN"))
        raise MissingConfigError(
            f"STORAGE_TARGET={target!r} is not a supported target — "
            "must be 'local', 's3' or 'api' (no other "
            "storage backend, e.g. MinIO, is supported)."
        )


DEFAULT_RUN_TOKEN_TTL_S = 72 * 3600.0


@dataclass(frozen=True, slots=True)
class ApiAuthConfig:
    """What the API needs to sign and check per-run tokens.

    `PROTOPS_TOKEN_SECRET` signs new tokens; `PROTOPS_TOKEN_SECRET_PREVIOUS`, while set, still verifies
    old ones (rotation). With no secret run tokens are off: minting fails and every runner route
    answers 401. `PROTOPS_RUN_TOKEN_TTL_S` is how long a token lives (default 72 h; a runner gets a fresh one in
    its heartbeat reply when less than half is left, so a long run never outlives its token).
    """

    secrets: tuple[str, ...] = ()
    ttl_s: float = DEFAULT_RUN_TOKEN_TTL_S

    @classmethod
    def from_env(cls, env: dict = os.environ) -> "ApiAuthConfig":
        secrets = tuple(s for s in (env.get("PROTOPS_TOKEN_SECRET"), env.get("PROTOPS_TOKEN_SECRET_PREVIOUS")) if s)
        ttl = env.get("PROTOPS_RUN_TOKEN_TTL_S")
        return cls(secrets=secrets, ttl_s=float(ttl) if ttl else DEFAULT_RUN_TOKEN_TTL_S)


@dataclass(frozen=True, slots=True)
class LaunchConfig:
    """Where the API starts runners: a setting of the API deployment, not a CLI flag.

        PROTOPS_LAUNCHER=local|ssh        which launcher (default local: this machine's Docker)
        PROTOPS_RUNNER_API_URL=http://host.docker.internal:8000    the API's address as a RUNNER sees it (required)
        PROTOPS_SSH_TARGET=user@lab-1     for `ssh`
        PROTOPS_IMAGE=protops:latest      the runner image (default: this release's pushed image, else protops:latest)
        RUNNER_GPUS / RUNNER_GPU_TYPE / RUNNER_HOST   what the runners' machine has, when the API's own container can't see it

    Cost guards, applied to launchers that rent machines (`skypilot`):
        PROTOPS_MAX_NODES=4               most VMs one start may ask for (`--n-parallel`)
        PROTOPS_MONTHLY_BUDGET_USD=50     no new VMs once this month's estimated spend reaches it (unset = unchecked)
        PROTOPS_MAX_LIFETIME=6h           every rented runner hands its shard back and exits after this
        PROTOPS_MAX_CONCURRENT_STARTS=3   starts in flight at once (each holds an API thread for minutes); more get 429 + Retry-After
    """

    launcher: str = "local"
    runner_api_url: str | None = None
    ssh_target: str | None = None
    machine: tuple[tuple[str, str], ...] = ()    # the RUNNER_* settings to pass on
    max_nodes: int = 4
    monthly_budget_usd: float | None = None
    max_lifetime: str = "6h"
    max_concurrent_starts: int = 3

    @classmethod
    def from_env(cls, env: dict = os.environ) -> "LaunchConfig":
        machine = tuple((k, env[k]) for k in ("RUNNER_GPUS", "RUNNER_GPU_TYPE", "RUNNER_HOST", "RUNNER_DRAIN_TIMEOUT_S") if env.get(k))
        return cls(launcher=env.get("PROTOPS_LAUNCHER") or "local", runner_api_url=env.get("PROTOPS_RUNNER_API_URL"),
                   ssh_target=env.get("PROTOPS_SSH_TARGET"), machine=machine,
                   max_nodes=int(env.get("PROTOPS_MAX_NODES") or 4),
                   monthly_budget_usd=float(env["PROTOPS_MONTHLY_BUDGET_USD"]) if env.get("PROTOPS_MONTHLY_BUDGET_USD") else None,
                   max_lifetime=env.get("PROTOPS_MAX_LIFETIME") or "6h",
                   max_concurrent_starts=int(env.get("PROTOPS_MAX_CONCURRENT_STARTS") or 3))

