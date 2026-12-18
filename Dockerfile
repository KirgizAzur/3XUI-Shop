FROM python:3.12-slim

ARG SHOP_BUILD_COMMIT=""
LABEL org.opencontainers.image.revision=$SHOP_BUILD_COMMIT

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    SHOP_DATA_DIR=/data \
    SHOP_BIND_HOST=0.0.0.0 \
    SHOP_PORT=1488 \
    SHOP_BUILD_COMMIT=${SHOP_BUILD_COMMIT}

WORKDIR /app

COPY pyproject.toml README.md MANIFEST.in ./
COPY src ./src

RUN pip install --upgrade pip setuptools wheel && pip install .

RUN useradd --system --uid 10001 --home /app --shell /usr/sbin/nologin shop \
    && mkdir -p /data && chown -R shop:shop /data /app

USER shop

VOLUME ["/data"]
EXPOSE 1488

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:1488/healthz', timeout=4)"

CMD ["python", "-m", "shopweb"]
