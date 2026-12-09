# The image the quality gates run model-written code in (factory --sandbox docker).
# It holds only the gate tools: no factory code, no SDK, no credentials.
FROM python:3.12-slim
RUN pip install --no-cache-dir "pytest>=8" "coverage>=7" "ruff>=0.6"
ENV HOME=/tmp PYTHONDONTWRITEBYTECODE=1
USER 1000:1000
WORKDIR /work
