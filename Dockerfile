# syntax=docker/dockerfile:1
# PLCwright web UI with the matiec compiler built in.
#   docker build -t plcwright .
#   docker run --rm -p 8765:8765 plcwright                 # offline mode; prints an access token + link
#   docker run --rm -p 8765:8765 -e GROQ_API_KEY=... plcwright

FROM debian:bookworm-slim AS matiec
ARG MATIEC_REF=
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates git build-essential autoconf automake libtool bison flex \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 ${MATIEC_REF:+--branch "$MATIEC_REF"} https://github.com/beremiz/matiec.git /src/matiec \
    && cd /src/matiec && autoreconf -i && ./configure && make -j"$(nproc)" \
    && mkdir -p /opt/matiec && cp iec2c /opt/matiec/ && cp -r lib /opt/matiec/lib

FROM python:3.12-slim-bookworm
LABEL org.opencontainers.image.title="PLCwright" \
      org.opencontainers.image.description="AI automation engineer: plain English -> tested IEC 61131-3 Structured Text" \
      org.opencontainers.image.licenses="Apache-2.0"
RUN apt-get update && apt-get install -y --no-install-recommends libstdc++6 && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 app
COPY --from=matiec /opt/matiec /opt/matiec
ENV MATIEC_PATH=/opt/matiec/iec2c \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml README.md LICENSE NOTICE ./
COPY src ./src
RUN pip install --no-cache-dir . && rm -rf /app/src
USER app
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8765/healthz')" || exit 1
# 0.0.0.0 is needed inside the container; publish the port on localhost only if you
# share the machine: docker run -p 127.0.0.1:8765:8765 ...
CMD ["plcwright", "serve", "--host", "0.0.0.0", "--port", "8765"]
