# build (context = repo root):
#   DOCKER_BUILD_ARGS="--build-arg ACCEPT_ROSETTA_LICENSE=yes" scripts/build_model.sh rosetta_relax
#
# ======================= LICENSE: READ BEFORE BUILDING =======================
# Rosetta / PyRosetta is free ONLY for ACADEMIC and NON-PROFIT use.
# COMMERCIAL users need a proper Rosetta license (University of Washington / RosettaCommons licensing:
# https://www.rosettacommons.org/ , https://www.pyrosetta.org/home/licensing-pyrosetta).
# protops does not ship PyRosetta. This build downloads it, and only runs once you accept the license below.
# Do NOT push the resulting image to a public registry: PyRosetta may not be redistributed.
# =============================================================================
#
# Container option 2 (models/README.md): the adapter calls the library as-is (PyRosetta), nothing forked.
# PyRosetta is a ~1.7 GB wheel and the west.rosettacommons.org mirror is slow (a pip download inside `docker build` died twice).
# Two ways in, same result:
#   default     : the official installer downloads it (long timeout + retries below)
#   local wheel : download it first (resumable `curl -C -`) into .wheel/ and build with
#                 DOCKER_BUILD_ARGS="--build-arg ACCEPT_ROSETTA_LICENSE=yes --build-context pyrosetta=.wheel"
#                 (a bind mount: the wheel is not an image layer, and other models' builds never ship it)
# `FROM scratch AS pyrosetta` is an empty stage: without --build-context the mount below is empty and the installer path runs
# (the slow one, which failed twice on the mirror before the local wheel existed). The whole file needs BuildKit (`RUN --mount`,
# the default in current Docker): the legacy builder (DOCKER_BUILDKIT=0) stops at that step, checked on 2026-11-24.
FROM scratch AS pyrosetta
FROM python:3.11.7-slim@sha256:53d6284a40eae6b625f22870f5faba6c54f2a28db9027408f4dee111f1e885a2
WORKDIR /app

ARG ACCEPT_ROSETTA_LICENSE=no
RUN [ "$ACCEPT_ROSETTA_LICENSE" = "yes" ] || { \
      echo "ERROR: Rosetta is free only for academic and non-profit use; commercial users need a Rosetta license." >&2; \
      echo "       If your use is covered, rebuild with --build-arg ACCEPT_ROSETTA_LICENSE=yes" >&2; exit 1; }

ENV PIP_DEFAULT_TIMEOUT=300 PIP_RETRIES=10
RUN --mount=type=bind,from=pyrosetta,target=/wheel \
    if ls /wheel/pyrosetta-*.whl >/dev/null 2>&1; then pip install --no-cache-dir numpy /wheel/pyrosetta-*.whl; \
    else pip install --no-cache-dir pyrosetta-installer==0.1.2 \
      && python -c "import pyrosetta_installer; pyrosetta_installer.install_pyrosetta(serialization=True)"; fi
LABEL org.protops.license-notice="Contains PyRosetta: academic and non-profit use only; commercial users need a Rosetta license. Do not redistribute."

# The harness and the adapter come last, so editing either rebuilds only these layers.
COPY src/protops_core           protops_core
COPY src/protops_model_harness  protops_model_harness
RUN pip install --no-cache-dir -r protops_model_harness/requirements.txt
COPY models/rosetta_relax  rosetta_relax
ENV PYTHONPATH=/app
EXPOSE 8000
CMD ["python", "-m", "rosetta_relax.main"]
