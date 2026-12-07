# base image pinned by digest: the tag can move, the digest cannot. Refresh: docker buildx imagetools inspect python:3.11.7-slim
FROM python:3.11.7-slim@sha256:53d6284a40eae6b625f22870f5faba6c54f2a28db9027408f4dee111f1e885a2

WORKDIR /app

# What SkyPilot shells out to when it provisions a VM: it refuses a job without rsync, and reaches every VM it rents
# over ssh. The slim base image has none of them.
RUN apt-get update \
    && apt-get install -y --no-install-recommends rsync openssh-client curl netcat-openbsd \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir pipenv

COPY Pipfile Pipfile.lock ./
RUN pipenv install --system --deploy

# SkyPilot rents the cloud GPU VMs (the `skypilot` launcher). Installed on top of the locked set under a
# constraints file, so it can never move an API pin: a conflict fails the build here. Pinned to the version
# `protops_launchers/skyclient.py` was written against. NOT 0.14.0: its server crashes on a current FastAPI (`prefix=`), which is
# what SkyPilot's jobs controller VM installs, so no job ever left PENDING. Measured: SkyPilot 0.14.1 caps `click<8.2` and `uvicorn<0.36`,
# so exactly those two may step down (the API only uses uvicorn's server; nothing here imports click).
RUN pip freeze | grep -ivE '^(click|uvicorn)==' > /tmp/locked.txt \
    && pip install --no-cache-dir -c /tmp/locked.txt "skypilot[aws]==0.14.1" \
    && pip check

COPY src/ src/
COPY alembic/ alembic/
COPY alembic.ini pyproject.toml ./

ENV PYTHONPATH=/app/src

# The protops commit, recorded on every run (`runs.git_sha`): .git isn't copied in.
#   docker compose build --build-arg GIT_SHA=$(git rev-parse HEAD)
ARG GIT_SHA=""
ENV PROTOPS_GIT_SHA=$GIT_SHA
# Also as an OCI label, readable without running the image (docker inspect, the registry); empty when built without GIT_SHA.
LABEL org.opencontainers.image.revision=$GIT_SHA

ENTRYPOINT ["python", "-m", "protops_app.entrypoint"]
CMD ["serve"]
