# build (context = repo root): scripts/build_model.sh esm_if   (it builds protops-hf-base first if missing)
FROM protops-hf-base
WORKDIR /app

# ESM-IF's own dependencies: fair-esm, plus PyTorch Geometric's scatter
# ops for its GVP layers. biotite stays on 0.x: fair-esm 2.0.0 uses its pre-1.0 API.
RUN pip install --no-cache-dir torch_scatter==2.1.2 -f https://data.pyg.org/whl/torch-2.2.0+cu121.html \
 && pip install --no-cache-dir torch_geometric==2.5.3 fair-esm==2.0.0 biotite==0.39.0

# Bake the weights in (weights are part of the image, never fetched at run time).
ENV TORCH_HOME=/opt/torch
RUN python -c "import esm; esm.pretrained.esm_if1_gvp4_t16_142M_UR50()"

# The harness and the adapter come last, so editing either rebuilds only these layers.
COPY src/protops_core           protops_core
COPY src/protops_model_harness  protops_model_harness
RUN pip install --no-cache-dir -r protops_model_harness/requirements.txt
COPY models/esm_if              esm_if
ENV PYTHONPATH=/app
EXPOSE 8000
CMD ["python", "-m", "esm_if.main"]
