# Run live builds here: the tests gate executes model-written code.
FROM python:3.12-slim
RUN useradd --create-home factory
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .
USER factory
WORKDIR /work
ENTRYPOINT ["factory"]
# docker build -t software-factory .
# docker run --rm -e ANTHROPIC_API_KEY -v "$PWD:/work" software-factory run evals/cases/slugify/spec.toml
