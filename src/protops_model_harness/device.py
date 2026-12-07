"""Which device a torch model runs on, in one place.

An adapter calls `pick_device()` and moves its model and tensors there, so a run that asked for a GPU
(`--gpu T4`) really uses it, and a laptop without one still works. `/metadata` reports the same answer
(`device_report()`), which lets the runner warn when a GPU was rented but the model sees none.

Torch is imported inside the functions: the harness itself needs no torch (a model without it, like
alphafold2, just reports nothing), and the unit tests run without it.

Example:
    >>> pick_device() in ("cuda", "cpu")
    True
"""

def pick_device() -> str:
    """`"cuda"` when torch sees a GPU, else `"cpu"` (also when torch is not installed)."""
    try:
        import torch
    except ImportError:
        return "cpu"
    return "cuda" if torch.cuda.is_available() else "cpu"


def describe_device() -> str:
    """One log phrase that shows whether a GPU is really in use: `cuda: Tesla T4, 812 MiB peak allocated` or `cpu`.
    The peak is what torch has allocated on the GPU in this process, so 0 MiB after a task means the work ran elsewhere.

    Example:
        >>> describe_device()   # on a T4 after a fold
        'cuda: Tesla T4, 3120 MiB peak allocated'
    """
    try:
        import torch
    except ImportError:
        return "cpu (no torch in this image)"
    if not torch.cuda.is_available():
        return "cpu"
    return f"cuda: {torch.cuda.get_device_name(0)}, {torch.cuda.max_memory_allocated() / 2**20:.0f} MiB peak allocated"


def device_report() -> dict:
    """What `/metadata` adds: `{"device": "cuda"|"cpu"}`, or `{}` when this image has no torch to ask (unknown)."""
    try:
        import torch  # noqa: F401
    except ImportError:
        return {}
    return {"device": pick_device()}
