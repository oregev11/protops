# build (context = repo root): scripts/build_base.sh hf-base && scripts/build_model.sh esmfold
# Container option 1 (models/README.md): a Hugging Face Hub model, pip-installed next to the harness.
FROM protops-hf-base
WORKDIR /app

# EsmForProteinFolding ships in transformers (no OpenFold install needed).
RUN pip install --no-cache-dir transformers==4.44.2

# Bake the weights in (weights are part of the image, never fetched at run time), at a pinned revision
#: a rebuild gets the same files. Plain curl with retries, not huggingface_hub: its download of the
# 8.4 GB file stalled at 0 KB/s during the image build (twice, with and without Xet) while curl in the same
# image moves 5 MB/s.
ENV ESMFOLD_DIR=/opt/esmfold_v1
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates && rm -rf /var/lib/apt/lists/*
RUN mkdir -p $ESMFOLD_DIR && cd $ESMFOLD_DIR && for f in config.json special_tokens_map.json tokenizer_config.json vocab.txt pytorch_model.bin; do \
      curl -fL --retry 10 --retry-delay 5 --retry-all-errors -C - -o $f \
        https://huggingface.co/facebook/esmfold_v1/resolve/75a3841ee059df2bf4d56688166c8fb459ddd97a/$f; done \
 && echo "2ee07356b125d1e3e57503c204111fd7323347fc4735d41d3caac57c2a78e116  pytorch_model.bin" | sha256sum -c -   # a truncated download fails the build, not the load
ENV HF_HUB_OFFLINE=1

# The harness and the adapter come last, so editing either rebuilds only these layers.
COPY src/protops_core           protops_core
COPY src/protops_model_harness  protops_model_harness
RUN pip install --no-cache-dir -r protops_model_harness/requirements.txt
COPY models/esmfold  esmfold
ENV PYTHONPATH=/app
EXPOSE 8000
CMD ["python", "-m", "esmfold.main"]
