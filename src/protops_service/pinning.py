"""Check a run's model image is where its runner will pull it from, and pin it.

Done by the API, when a runner is started for the run and again at the first shard claim (a runner started by hand
claims without the API starting it), so a submitter needs no Docker and no registry login:

    not found                -> `Conflict`, nothing is rented or started
    found, not pinned yet    -> `model_image` becomes the exact image (`repo@sha256:…`, or a local image id) and the
                                run records the commit the image was built from; written once, so every shard and every
                                runner of the run starts the same image
    found, pinned            -> that exact image is there, nothing changes
"""

import logging

from sqlalchemy.orm import Session

from protops_compute.image_registry import ImageRegistry, Unchecked
from protops_compute.images import pullable
from protops_db.models import Run
from protops_db.runs import pin_model_image
from protops_wire.errors import Conflict

log = logging.getLogger(__name__)


def ensure_model_image(session: Session, run: Run, registry: ImageRegistry | None, rents_machines: bool = False) -> None:
    """Raises `Conflict` when the run's image can't start; commits the pin when it makes one. An endpoint run has no image.

    Example:
        >>> ensure_model_image(session, run, EcrRegistry(), rents_machines=True)
        >>> run.model_image
        '123456789012.dkr.ecr.us-east-2.amazonaws.com/protops-model-mock-model@sha256:7ff6…'
    """
    image = run.model_image
    if not image:
        return
    if rents_machines and not pullable(image):   # a rented VM starts empty, it needs a registry to pull from
        raise Conflict(f"{run.hid}'s model image {image} is not in a registry, so a rented VM cannot pull it. "
                       f"Push it ('protops images push <model>'), then submit it by its short name")
    if registry is None:   # nothing to ask (a test, or an API without a registry): only the rule above applies
        return
    try:
        info = registry.lookup(image)
    except Unchecked as exc:
        if not run.model_image_pinned or rents_machines and not pullable(image):
            raise Conflict(f"can't check {run.hid}'s model image {image} ({exc}): submit it with its digest, "
                           f"name@sha256:… (the one 'protops images push' prints)") from None
        log.warning("%s: couldn't check %s (%s); it is pinned, so the runner will pull exactly it", run.hid, image, exc)
        return
    if info is None:
        what = "that exact image is gone (a registry keeps only the last images)" if run.model_image_pinned else "it is not there"
        raise Conflict(f"{run.hid}'s model image {image}: {what}. Push it ('protops images push <model>'), "
                       f"then start the runner again")
    if run.model_image_pinned:   # an exact digest that is there; learn its build commit if the run has none yet
        if run.build_record is None and info.build_record:
            run.build_record = info.build_record
            session.commit()
        return
    if pin_model_image(session, run.id, info.ref, info.build_record):
        session.commit()
    else:   # another start or claim pinned it first: this one only reads their pin
        session.rollback()
