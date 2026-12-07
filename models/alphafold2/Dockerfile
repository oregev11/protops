# build (context = repo root): scripts/build_model.sh alphafold2
# Container option 2 (models/README.md): ColabFold (AlphaFold2 in JAX) installed as-is; the adapter calls its `colabfold_batch` command.
# Single-sequence mode needs no sequence databases, so the only weights are the AlphaFold2 parameters (~3.5 GB).
# jax[cuda12] brings its own CUDA libraries as wheels: the same image runs on a GPU host (with the NVIDIA runtime)
# or falls back to the CPU.
FROM python:3.11.7-slim@sha256:53d6284a40eae6b625f22870f5faba6c54f2a28db9027408f4dee111f1e885a2
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git build-essential && rm -rf /var/lib/apt/lists/*

# Pinned: ColabFold v1.6.1 (MIT) and jax 0.5.3. The AlphaFold2 parameters are CC BY 4.0.
RUN pip install --no-cache-dir "colabfold[alphafold] @ git+https://github.com/sokrypton/ColabFold@v1.6.1" "jax[cuda12]==0.5.3"
# on a T4 JAX said "Error loading CUDA libraries" (DNN library initialization failed): the image had the jax CUDA plugin but not the
# nvidia cuDNN/CUDA wheels it loads. `with-cuda` pulls them in.
RUN pip install --no-cache-dir "jax-cuda12-plugin[with-cuda]==0.5.3"

# Bake the parameters in (weights are part of the image, never fetched at run time).
ENV COLABFOLD_DATA=/opt/colabfold
RUN python -c "from pathlib import Path; from colabfold.download import download_alphafold_params; \
download_alphafold_params('alphafold2_ptm', Path('$COLABFOLD_DATA'))"

# The harness and the adapter come last, so editing either rebuilds only these layers.
COPY src/protops_core           protops_core
COPY src/protops_model_harness  protops_model_harness
RUN pip install --no-cache-dir -r protops_model_harness/requirements.txt
COPY models/alphafold2  alphafold2
ENV PYTHONPATH=/app
EXPOSE 8000
CMD ["python", "-m", "alphafold2.main"]
