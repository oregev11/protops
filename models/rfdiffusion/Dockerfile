# build (context = repo root): scripts/build_model.sh rfdiffusion
# Container option 2 (models/README.md): RFdiffusion installed as-is; the adapter calls its scripts/run_inference.py.
# Dependencies follow the repo's own docker/Dockerfile (torch 1.12.1 + CUDA 11.3 wheels, DGL, its SE3Transformer),
# which a T4 (compute 7.5) runs. The build needs no GPU (built and served on a laptop); a run does.
FROM python:3.10.13-slim@sha256:1326d0fd281d283b077fd249e618339a44c9ca5aae6e05cb4f069a087e827922
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git wget bzip2 && rm -rf /var/lib/apt/lists/*

# Pinned commit: v1.1.0 code (BSD licence, RosettaCommons/RFdiffusion).
ENV RFDIFFUSION_DIR=/opt/RFdiffusion
RUN git clone https://github.com/RosettaCommons/RFdiffusion $RFDIFFUSION_DIR \
 && git -C $RFDIFFUSION_DIR checkout 86507b6538f51fce57b5a72477165f03999ed7ae \
 && rm -rf $RFDIFFUSION_DIR/.git

RUN pip install --no-cache-dir torch==1.12.1+cu113 --extra-index-url https://download.pytorch.org/whl/cu113 \
 && pip install --no-cache-dir "numpy<1.24" scipy networkx psutil requests tqdm hydra-core==1.3.2 omegaconf==2.3.0 icecream pyrsistent e3nn==0.3.3 \
        wandb==0.12.0 pynvml==11.0.0 decorator==5.1.0 \
 && pip install --no-cache-dir --no-deps $RFDIFFUSION_DIR/env/SE3Transformer \
 && pip install --no-cache-dir --no-deps $RFDIFFUSION_DIR

# DGL 1.0.2 for CUDA 11.3: its pip index (data.dgl.ai) is gone and the S3 mirror refuses downloads (403), so take
# the same build from DGL's conda channel and unpack it into site-packages (pinned by sha256). Its dependencies are above.
RUN wget -q -O /tmp/dgl.tar.bz2 https://conda.anaconda.org/dglteam/label/cu113/linux-64/dgl-1.0.2.cu113-py310_0.tar.bz2 \
 && echo "2f8ebb18734f00346936b3c74db4f71ece25b903335cd0418f07c3d55abd0bf4  /tmp/dgl.tar.bz2" | sha256sum -c - \
 && tar -xjf /tmp/dgl.tar.bz2 -C /usr/local --wildcards 'lib/python3.10/site-packages/*' && rm /tmp/dgl.tar.bz2

# Bake the checkpoints in (weights are part of the image): Base for every mode, Complex_base for binders.
RUN mkdir -p $RFDIFFUSION_DIR/models && cd $RFDIFFUSION_DIR/models \
 && wget -q http://files.ipd.uw.edu/pub/RFdiffusion/6f5902ac237024bdd0c176cb93063dc4/Base_ckpt.pt \
 && wget -q http://files.ipd.uw.edu/pub/RFdiffusion/e29311f6f1bf1af907f9ef9f44b8328b/Complex_base_ckpt.pt

# DGL's compiled library (libdgl.so, CUDA 11.3 build) needs these CUDA 11 libraries and OpenMP at run time; the slim base has none
# of them and the NVIDIA runtime only mounts the driver (RUN-59: `OSError: libcusparse.so.11: cannot open shared object file`).
# Below the heavy layers on purpose: adding to them only rebuilds from here.
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir --no-deps nvidia-cuda-runtime-cu11 nvidia-cublas-cu11 nvidia-cusparse-cu11 nvidia-curand-cu11
ENV LD_LIBRARY_PATH=/usr/local/lib/python3.10/site-packages/nvidia/cuda_runtime/lib:/usr/local/lib/python3.10/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.10/site-packages/nvidia/cusparse/lib:/usr/local/lib/python3.10/site-packages/nvidia/curand/lib

# The harness and the adapter come last, so editing either rebuilds only these layers.
COPY src/protops_core           protops_core
COPY src/protops_model_harness  protops_model_harness
RUN pip install --no-cache-dir -r protops_model_harness/requirements.txt
COPY models/rfdiffusion  rfdiffusion
ENV PYTHONPATH=/app
EXPOSE 8000
CMD ["python", "-m", "rfdiffusion.main"]
