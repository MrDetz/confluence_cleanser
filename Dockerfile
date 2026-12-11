# Confluence Cleanser - runtime image
# Build on a machine WITH internet access, then move the image to the air-gapped host:
#   docker build -t confluence-cleanser:0.1.0 .
#   docker save confluence-cleanser:0.1.0 | gzip > confluence-cleanser-0.1.0.tar.gz
#   (copy the file)  ->  docker load < confluence-cleanser-0.1.0.tar.gz
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CLEANSER_HOME=/data

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . && useradd --create-home --uid 10001 cleanser

# Synthetic corpus and tests ship in the image so `cleanser selftest` works offline on the host.
COPY synthetic_corpus ./synthetic_corpus
COPY tests ./tests

USER cleanser
VOLUME ["/data"]
ENTRYPOINT ["cleanser"]
CMD ["--help"]
