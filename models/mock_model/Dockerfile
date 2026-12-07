# build (context = repo root): scripts/build_model.sh mock_model
# base image pinned by digest: the tag can move, the digest cannot. Refresh: docker buildx imagetools inspect python:3.11.7-slim
FROM python:3.11.7-slim@sha256:53d6284a40eae6b625f22870f5faba6c54f2a28db9027408f4dee111f1e885a2
WORKDIR /app
COPY src/protops_core           protops_core
COPY src/protops_model_harness  protops_model_harness
RUN pip install --no-cache-dir -r protops_model_harness/requirements.txt
COPY models/mock_model    mock_model
ENV PYTHONPATH=/app
EXPOSE 8000
CMD ["python", "-m", "mock_model.main"]
