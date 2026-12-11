# syntax=docker/dockerfile:1.7
# deid-lake-flow: web app + API + job runner, with Java 11 and Spark NLP for Healthcare.
#
# Build (the JSL licence is a BuildKit secret: it installs spark-nlp-jsl and is never stored in the image):
#   docker build --secret id=jsl_license,src=secrets/license.json -t deid-lake-flow .
# Run (everything the app keeps is in the /data volume; port on this machine only):
#   docker run -d --name deid-lake-flow -p 127.0.0.1:8765:8765 -v deidlake-data:/data deid-lake-flow
# or: JSL_LICENSE=/path/to/licence.json docker compose up -d --build

FROM oven/bun:1 AS web
WORKDIR /web
COPY web/package.json ./
RUN bun install
COPY web/ ./
RUN bun run build

FROM ubuntu:24.04
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_PYTHON_INSTALL_DIR=/opt/python JAVA_HOME=/usr/lib/jvm/java-11-openjdk-amd64 \
    DEIDLAKE_HOME=/data VIRTUAL_ENV=/opt/venv PATH=/opt/venv/bin:$PATH
RUN apt-get update && apt-get install -y --no-install-recommends openjdk-11-jre-headless procps tini ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
RUN uv python install 3.10 && uv venv --seed --python 3.10 /opt/venv && pip install --upgrade pip
COPY requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt
# Spark NLP + Spark NLP for Healthcare, the versions of the licence
RUN --mount=type=secret,id=jsl_license,required=true \
    L=/run/secrets/jsl_license; k() { python -c "import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])" "$L" "$1"; }; \
    S=$(k SECRET); pip install "spark-nlp==$(k PUBLIC_VERSION)" "spark-nlp-jsl==$(k JSL_VERSION)" pyspark \
        --extra-index-url "https://pypi.johnsnowlabs.com/$S" 2>&1 | sed "s#$S#***#g"
WORKDIR /app
COPY deidlake/ deidlake/
COPY server/ server/
COPY stages/ stages/
COPY tools/ tools/
COPY config.default.yaml run.sh ./
COPY docker/entrypoint.sh /entrypoint.sh
COPY --from=web /web/dist web/dist
RUN chmod +x /entrypoint.sh && python -c "import sparknlp, sparknlp_jsl, fastapi; print('spark-nlp', sparknlp.version())"
VOLUME /data
EXPOSE 8765
ENTRYPOINT ["tini", "--", "/entrypoint.sh"]
