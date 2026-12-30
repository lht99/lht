FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
LABEL org.opencontainers.image.title="LHTunnel" org.opencontainers.image.licenses="MIT" org.opencontainers.image.source="https://github.com/lht99/lhtpunch"
RUN apt-get update && apt-get install -y --no-install-recommends wireguard-tools iproute2 iptables procps && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY . /app/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8 TZ=Asia/Ho_Chi_Minh
HEALTHCHECK --interval=30s --timeout=8s --start-period=30s --retries=3 CMD ["python", "/app/healthcheck.py"]
ENTRYPOINT ["python", "-m", "wgpunch.start"]
