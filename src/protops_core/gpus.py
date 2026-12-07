"""A run's GPU spec: what `--gpu` says, in one canonical form.

    parse_gpu("a10g:2")     # 'A10G:2'   — two A10Gs for one model
    parse_gpu("any")        # 'any'      — any one GPU
    parse_gpu(None)         # None       — CPU (also "cpu", "none", "")
    gpu_count("A100:4")     # 4          — how many GPUs one shard leases
    gpu_matches("any", "A10G:1")   # True — does a runner's GPU satisfy the run's?

Stored as `runs.gpu`; a runner compares it with its own `--gpu` (a mismatch is an error
unless `--force`).
"""

import os
import re
import subprocess
from collections.abc import Callable

_VENDOR_WORDS = {"NVIDIA", "TESLA", "GEFORCE", "QUADRO"}
_SPEC = re.compile(r"^(?P<type>any|[A-Za-z0-9][A-Za-z0-9_-]*)(?::(?P<count>[1-9][0-9]*))?$")


class GpuSpecError(ValueError):
    pass


def parse_gpu(text: str | None) -> str | None:
    """The canonical GPU spec for `text`: None for CPU, `'any'`, `'TYPE'` or `'TYPE:N'` (type
    upper-cased, `:1` dropped). Raises `GpuSpecError` for anything else.

    Example:
        >>> parse_gpu("a10g:1"), parse_gpu("A100:4"), parse_gpu("cpu")
        ('A10G', 'A100:4', None)
    """
    if text is None or text.strip().lower() in ("", "cpu", "none"):
        return None
    match = _SPEC.match(text.strip())
    if match is None:
        raise GpuSpecError(f"bad --gpu {text!r}: expected cpu, any, TYPE or TYPE:N (e.g. A10G, A100:4)")
    kind, count = match["type"], match["count"]
    if kind.lower() == "any":
        if count not in (None, "1"):
            raise GpuSpecError(f"bad --gpu {text!r}: 'any' means one GPU of any type; name a type for several")
        return "any"
    return kind.upper() if count in (None, "1") else f"{kind.upper()}:{count}"


def gpu_count(spec: str | None) -> int:
    """How many GPUs a shard with this (canonical) spec leases: 0 for CPU.

    Example:
        >>> gpu_count(None), gpu_count("any"), gpu_count("A100:4")
        (0, 1, 4)
    """
    if spec is None:
        return 0
    _, _, count = spec.partition(":")
    return int(count) if count else 1


def gpu_matches(run_gpu: str | None, runner_gpu: str | None) -> bool:
    """Whether a runner configured with `runner_gpu` satisfies a run asking for `run_gpu` (both
    canonical): equal, or the run asks for `any` and the runner has one GPU of some type.

    Example:
        >>> gpu_matches("any", "T4"), gpu_matches("A10G", "A100"), gpu_matches(None, None)
        (True, False, True)
    """
    if run_gpu == "any":
        return runner_gpu is not None and gpu_count(runner_gpu) == 1
    return run_gpu == runner_gpu


def detect_gpus(env: dict = os.environ, run: Callable = subprocess.run) -> tuple[list[str], str | None]:
    """This machine's GPUs and their type: `RUNNER_GPUS` (`'0,1'`; `''`/`'none'` = CPU only) with
    `RUNNER_GPU_TYPE`, else what `nvidia-smi` lists, else none.

    Example:
        >>> detect_gpus({"RUNNER_GPUS": "0,1", "RUNNER_GPU_TYPE": "a10g"})
        (['0', '1'], 'A10G')
    """
    if "RUNNER_GPUS" in env:
        devices = [d.strip() for d in env["RUNNER_GPUS"].split(",") if d.strip() and d.strip().lower() != "none"]
        gpu_type = (env.get("RUNNER_GPU_TYPE") or "").upper() or None
        return devices, gpu_type if devices else None
    try:
        out = run(["nvidia-smi", "--query-gpu=index,name", "--format=csv,noheader"],
                  capture_output=True, text=True, check=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return [], None
    rows = [[part.strip() for part in line.split(",", 1)] for line in out.splitlines() if line.strip()]
    devices = [index for index, _ in rows]
    gpu_type = env.get("RUNNER_GPU_TYPE", "").upper() or (gpu_type_from_name(rows[0][1]) if rows else None)
    return devices, gpu_type


def gpu_type_from_name(name: str) -> str:
    """`nvidia-smi`'s GPU name as a type: vendor words dropped, the rest joined by `-`.

    Example:
        >>> gpu_type_from_name("NVIDIA A100-SXM4-40GB"), gpu_type_from_name("Tesla T4")
        ('A100-SXM4-40GB', 'T4')
    """
    return "-".join(word for word in name.upper().split() if word not in _VENDOR_WORDS)
