"""Is this model image where its runner will pull it from, and which exact image is it?

The API asks this at submit (a warning when the answer is no) and at runner start (an error), so a submitter needs no
Docker and no registry login. `ImageRegistry` is the one small interface; the implementations live where their
dependencies do (`protops_service.registries`: ECR, the API's Docker, a machine's Docker over ssh).
"""

from dataclasses import dataclass
from typing import Protocol

REVISION_LABEL = "org.opencontainers.image.revision"   # written by scripts/build_model.sh
DIRTY_LABEL = "protops.build.dirty"
SOURCE_LABEL = "org.opencontainers.image.source"   # the repo URL the image was built from: where its commit can be fetched


class Unchecked(Exception):
    """This registry can't be asked (another registry than ECR, say): neither found nor missing."""


@dataclass(frozen=True)
class ImageInfo:
    """What a registry says about an image that is there: the reference to run (`repo@sha256:<64>`, or the local image
    id for an image no registry has), and the commit it was built from when it carries the label."""

    ref: str
    git_sha: str | None = None
    dirty: bool = False
    source: str | None = None

    @property
    def build_record(self) -> dict | None:
        return {"git_sha": self.git_sha, "dirty": self.dirty, **({"source": self.source} if self.source else {})} if self.git_sha else None


class ImageRegistry(Protocol):
    def lookup(self, ref: str) -> ImageInfo | None:
        """The image `ref` names (a tag or a digest), or None when it isn't there. `Unchecked` when this can't tell."""

    def models(self) -> list[tuple[str, list[str]]]:
        """The model images this registry holds: `[(short name, tags)]`, as `grouped` makes it. `Unchecked` when this can't tell."""


def short_name(image: str) -> str:
    """The name to type after `--model`: `protops-model-mock-model:latest` -> `mock-model`.

    Example:
        >>> short_name("protops-model-esm-if:3ee27a2"), short_name("1.dkr.ecr.r.amazonaws.com/protops-model-esm2@sha256:ab")
        ('esm-if', 'esm2')
    """
    return image.rsplit("/", 1)[-1].split("@")[0].split(":")[0].removeprefix("protops-model-")


def grouped(images: list[str]) -> list[tuple[str, list[str]]]:
    """One entry per model: its short name and its tags, `latest` first.

    Example:
        >>> grouped(["protops-model-a:3ee27a2", "protops-model-a:latest", "protops-model-b:latest"])
        [('a', ['latest', '3ee27a2']), ('b', ['latest'])]
    """
    tags: dict[str, list[str]] = {}
    for image in images:
        tags.setdefault(short_name(image), []).append(image.rsplit(":", 1)[-1])
    return [(name, sorted(found, key=lambda tag: (tag != "latest", tag))) for name, found in sorted(tags.items())]


def info_from_labels(ref: str, labels: dict | None) -> ImageInfo:
    """`ImageInfo` for `ref` from an image's OCI labels.

    Example:
        >>> info_from_labels("r/x@sha256:ab", {REVISION_LABEL: "8190f80", DIRTY_LABEL: "true"})
        ImageInfo(ref='r/x@sha256:ab', git_sha='8190f80', dirty=True, source=None)
    """
    labels = labels or {}
    return ImageInfo(ref, labels.get(REVISION_LABEL) or None, labels.get(DIRTY_LABEL) == "true", labels.get(SOURCE_LABEL) or None)
