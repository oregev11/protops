# build (context = repo root): scripts/build_model.sh openfold3
# Container option 2 (models/README.md): OpenFold3 installed as-is from PyPI; the adapter calls its `run_openfold` command.
# openfold3 0.5.1 needs Python >= 3.12 (the other model images use 3.11), so this image has its own base.
# torch comes from PyPI with its CUDA 13 libraries as wheels: the same image runs on a GPU host (NVIDIA runtime,
# driver new enough for CUDA 13) or on a CPU (about half an hour for 76 residues).
FROM python:3.12.8-slim@sha256:2199a62885a12290dc9c5be3ca0681d367576ab7bf037da120e564723292a2f0
WORKDIR /app

# Pinned: openfold3 0.5.1 (Apache-2.0).
RUN pip install --no-cache-dir --default-timeout=120 --retries 10 "openfold3==0.5.1"   # several GB of CUDA wheels: tolerate a slow link

# Bake the weights in (weights are part of the image, never fetched at run time): the OpenBind-0
# checkpoint (~2.3 GB) and the chemical component dictionary, into OPENFOLD_CACHE.
ENV OPENFOLD_CACHE=/opt/openfold3
# (--non-interactive ignores OPENFOLD_CACHE and writes to /root/.openfold3, so the folder goes in a --config file.)
RUN echo '{"openfold_cache": "/opt/openfold3", "param_directory": "/opt/openfold3"}' > /tmp/setup.json \
 && setup_openfold --config /tmp/setup.json && rm /tmp/setup.json && find "$OPENFOLD_CACHE" -name '*.pt' | grep -q .

# System packages the slim base lacks. Below the pip layers on purpose: they take ~40 min to rebuild.
# - rdkit (pulled in by openfold3) imports X11 libraries.
# - triton (torch's GPU kernel compiler, used by openfold3 on a GPU) compiles a small C stub at run time and
#   fails with "Failed to find C compiler" without gcc (RUN-55 on a T4).
RUN apt-get update && apt-get install -y --no-install-recommends libxrender1 libxext6 libsm6 libexpat1 gcc libc6-dev \
 && rm -rf /var/lib/apt/lists/*

# The harness and the adapter come last, so editing either rebuilds only these layers.
COPY src/protops_core           protops_core
COPY src/protops_model_harness  protops_model_harness
RUN pip install --no-cache-dir -r protops_model_harness/requirements.txt && pip check
COPY models/openfold3  openfold3
ENV PYTHONPATH=/app
EXPOSE 8000
CMD ["python", "-m", "openfold3.main"]
