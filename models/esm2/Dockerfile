# build (context = repo root): scripts/build_model.sh esm2   (it builds protops-hf-base first if missing)
# Container option 1 (models/README.md): a Hugging Face Hub model, pip-installed next to the harness.
FROM protops-hf-base
WORKDIR /app

# ESM-2 needs only transformers on top of the base's torch.
RUN pip install --no-cache-dir transformers==4.44.2

# Bake the weights in (weights are part of the image, never fetched at run time): the whole
# model repo (safetensors only), so any Auto class load() picks finds its files offline.
ENV HF_HOME=/opt/hf
# the weights are fetched at build time, so the revision is pinned: a rebuild gets the same files
RUN python -c "from huggingface_hub import snapshot_download; \
snapshot_download('facebook/esm2_t33_650M_UR50D', revision='08e4846e537177426273712802403f7ba8261b6c', ignore_patterns=['*.h5', '*.msgpack', '*.onnx', '*.ot', '*.bin'])"
ENV HF_HUB_OFFLINE=1

# The harness and the adapter come last, so editing either rebuilds only these layers.
COPY src/protops_core           protops_core
COPY src/protops_model_harness  protops_model_harness
RUN pip install --no-cache-dir -r protops_model_harness/requirements.txt
COPY models/esm2  esm2
ENV PYTHONPATH=/app
EXPOSE 8000
CMD ["python", "-m", "esm2.main"]
