"""Name-dispatched StorageBackend registry.

The repo's design idiom: a swappable capability is one fixed interface
(`StorageBackend`, backend.py) registered/dispatched by name — never a
change to callers when a new target is added.
"""

from collections.abc import Callable

from protops_config.config import StorageConfig
from protops_storage.backend import StorageBackend

_BACKENDS: dict[str, Callable[[StorageConfig], StorageBackend]] = {}


def register_backend(name: str, factory: Callable[[StorageConfig], StorageBackend]) -> None:
    _BACKENDS[name] = factory


def get_storage(config: StorageConfig | None = None) -> StorageBackend:
    config = config or StorageConfig.from_env()
    try:
        factory = _BACKENDS[config.target]
    except KeyError:
        raise ValueError(
            f"No storage backend registered for target {config.target!r}. "
            f"Registered: {sorted(_BACKENDS)}"
        ) from None
    return factory(config)
