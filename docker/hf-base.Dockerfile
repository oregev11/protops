# protops-hf-base: the shared base for ML model images (Option 1).
# Heavy, rarely-changing dependencies only: Python + a pinned CUDA build of PyTorch (cu121: it bundles its CUDA libraries, so the same image runs on a GPU host with the NVIDIA runtime and,
# without one, on the CPU; the CPU-only build made every model on this base ignore the GPU it was rented for). It never
# contains protops code; each model Dockerfile copies the harness itself, so a harness change
# rebuilds only the model images, not this layer.
#
# Build: scripts/build_base.sh hf-base   ->  protops-hf-base:latest
# base image pinned by digest: the tag can move, the digest cannot. Refresh: docker buildx imagetools inspect python:3.11.7-slim
FROM python:3.11.7-slim@sha256:53d6284a40eae6b625f22870f5faba6c54f2a28db9027408f4dee111f1e885a2
RUN pip install --no-cache-dir torch==2.2.2 --index-url https://download.pytorch.org/whl/cu121 \
 && pip install --no-cache-dir numpy==1.26.4
