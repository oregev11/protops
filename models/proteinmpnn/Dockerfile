# build (context = repo root): scripts/build_base.sh hf-base && scripts/build_model.sh proteinmpnn
# Container option 2 (models/README.md): a research repo's own code, used in-process. ProteinMPNN needs only torch and numpy,
# which protops-hf-base already pins; its weights (26 MB per set) are files in the repo.
FROM protops-hf-base
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*

# Pinned commit: a rebuild gets the same code and weights. MIT licence (dauparas/ProteinMPNN).
ENV PROTEINMPNN_DIR=/opt/ProteinMPNN
RUN git clone https://github.com/dauparas/ProteinMPNN $PROTEINMPNN_DIR \
 && git -C $PROTEINMPNN_DIR checkout 8907e6671bfbfc92303b5f79c4b5e6ce47cdef57 \
 && rm -rf $PROTEINMPNN_DIR/.git

# The harness and the adapter come last, so editing either rebuilds only these layers.
COPY src/protops_core           protops_core
COPY src/protops_model_harness  protops_model_harness
RUN pip install --no-cache-dir -r protops_model_harness/requirements.txt
COPY models/proteinmpnn  proteinmpnn
ENV PYTHONPATH=/app
EXPOSE 8000
CMD ["python", "-m", "proteinmpnn.main"]
