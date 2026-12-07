# build (context = repo root): scripts/build_model.sh proteina
# Container option 2 (models/README.md): NVIDIA Proteina installed as-is (pinned commit); the adapter calls its Proteina class directly.
# Dependencies follow the repo's environment.yaml, as pip wheels: torch 2.4.1 + CUDA 12.1 (it bundles the CUDA libraries, a T4 runs it),
# torch-geometric 2.6.1 and its scatter/sparse/cluster extensions from the PyG wheel index.
# LICENCE: the code, the weights and the data files are NVIDIA's non-commercial licence (research or evaluation only).
FROM python:3.11.9-slim@sha256:8fb099199b9f2d70342674bd9dbccd3ed03a258f26bbd1d556822c6dfc60c317
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git curl unzip libgomp1 && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir torch==2.4.1 --index-url https://download.pytorch.org/whl/cu121 \
 && pip install --no-cache-dir torch-geometric==2.6.1 \
 && pip install --no-cache-dir torch-scatter==2.1.2 torch-sparse==0.6.18 torch-cluster==1.6.3 -f https://data.pyg.org/whl/torch-2.4.0+cu121.html

# The repo's own pins (environment.yaml). numpy stays 1.23.5 as upstream has it; pandas/biopandas follow.
RUN pip install --no-cache-dir python-dotenv==1.0.1 einops==0.6 dm-tree==0.1.8 lightning==2.5.0 loguru==0.7.2 hydra-core==1.3.1 \
        numpy==1.23.5 pandas==1.5.3 biopandas==0.5.1 wandb==0.17.0 wget==3.2 tqdm==4.66.4 ml-collections==0.1.1 jaxtyping \
        cpdb-protein loralib biopython biotite==0.41.0 transformers==4.48.3

# Pinned commit: NVIDIA-Digital-Bio/proteina main of 2025-07-24, NVIDIA non-commercial licence.
ENV PROTEINA_DIR=/opt/proteina
RUN git clone https://github.com/NVIDIA-Digital-Bio/proteina $PROTEINA_DIR \
 && git -C $PROTEINA_DIR checkout a44b407daf6a5358e43cd68907f3e3f1cbc65fdc \
 && rm -rf $PROTEINA_DIR/.git \
 && pip install --no-cache-dir --no-deps -e $PROTEINA_DIR

# The checkpoints' saved config reads ${DATA_PATH}/pdb_raw/cath_label_mapping.pt, for every mode (fold-conditioned or not).
# It is one small file of NVIDIA's proteina_additional_files.zip (209 MB, the rest is for training and metrics): keep only that.
ENV DATA_PATH=/opt/proteina_data
RUN mkdir -p $DATA_PATH/pdb_raw && cd /tmp \
 && curl -sSfL -o addl.zip "https://api.ngc.nvidia.com/v2/resources/org/nvidia/team/clara/proteina_additional_files/1.0/files?redirect=true&path=proteina_additional_files.zip" \
 && unzip -j -o addl.zip proteina_additional_files/pdb_raw/cath_label_mapping.pt -d $DATA_PATH/pdb_raw && rm addl.zip

# Bake the checkpoints in (weights are part of the image), one layer each so a push resumes layer by layer.
ENV PROTEINA_CKPT_DIR=/opt/proteina_ckpt
ARG NGC=https://api.ngc.nvidia.com/v2/resources/org/nvidia/team/clara
RUN mkdir -p $PROTEINA_CKPT_DIR \
 && curl -sSfL -o $PROTEINA_CKPT_DIR/proteina_v1.3_DFS_60M_notri.ckpt "$NGC/proteina_v1.3_dfs_60m_notri/1.0/files?redirect=true&path=proteina_v1.3_DFS_60M_notri.ckpt"
RUN curl -sSfL -o $PROTEINA_CKPT_DIR/proteina_v1.7_DFS_60M_notri_motif_scaffolding.ckpt "$NGC/proteina_v1.7_dfs_60m_notri_motif_scaffolding/1.0/files?redirect=true&path=proteina_v1.7_DFS_60M_notri_motif_scaffolding.ckpt"
RUN curl -sSfL -o $PROTEINA_CKPT_DIR/proteina_v1.1_DFS_200M_tri.ckpt "$NGC/proteina_v1.1_dfs_200m_tri/1.0/files?redirect=true&path=proteina_v1.1_DFS_200M_tri.ckpt"

# scipy: an unpinned one (1.17) is newer than numpy 1.23.5 allows and breaks the upstream import; 1.10.1 is the last that fits.
RUN pip install --no-cache-dir scipy==1.10.1

# Autoguidance (v1.4 + its weak v1.8) and long chains (v1.6). These NGC files carry the optimizer state too (4.8 GB each); inference never
# reads it, so each is downloaded and stripped in ONE layer: the layer keeps only the weights and hyper-parameters.
RUN printf 'import sys, torch\nc = torch.load(sys.argv[1], map_location="cpu", weights_only=False)\nfor key in ("optimizer_states", "lr_schedulers"):\n    c.pop(key, None)\ntorch.save(c, sys.argv[1])\n' > /opt/strip_ckpt.py
RUN curl -sSfL -o $PROTEINA_CKPT_DIR/proteina_v1.4_D21M_400M_tri.ckpt "$NGC/proteina_v1.4_d21m_400m_tri/1.0/files?redirect=true&path=proteina_v1.4_D21M_400M_tri.ckpt" \
 && python /opt/strip_ckpt.py $PROTEINA_CKPT_DIR/proteina_v1.4_D21M_400M_tri.ckpt
RUN curl -sSfL -o $PROTEINA_CKPT_DIR/proteina_v1.8_D21M_400M_tri_autoguidance.ckpt "$NGC/proteina_v1.8_d21m_400m_tri_autoguidance/1.0/files?redirect=true&path=proteina_v1.8_D21M_400M_tri_autoguidance.ckpt" \
 && python /opt/strip_ckpt.py $PROTEINA_CKPT_DIR/proteina_v1.8_D21M_400M_tri_autoguidance.ckpt
RUN curl -sSfL -o $PROTEINA_CKPT_DIR/proteina_v1.6_DFS_200M_notri_long_chain_generation.ckpt "$NGC/proteina_v1.6_dfs_200m_notri_long_chain_generation/1.0/files?redirect=true&path=proteina_v1.6_DFS_200M_notri_long_chain_generation.ckpt" \
 && python /opt/strip_ckpt.py $PROTEINA_CKPT_DIR/proteina_v1.6_DFS_200M_notri_long_chain_generation.ckpt

# The harness and the adapter come last, so editing either rebuilds only these layers.
COPY src/protops_core           protops_core
COPY src/protops_model_harness  protops_model_harness
RUN pip install --no-cache-dir -r protops_model_harness/requirements.txt
COPY models/proteina  proteina
# No PYTHONPATH=/app for the upstream package: it is installed (-e), and this wrapper's folder is `proteina`, not `proteinfoundation`.
ENV PYTHONPATH=/app
EXPOSE 8000
CMD ["python", "-m", "proteina.main"]
