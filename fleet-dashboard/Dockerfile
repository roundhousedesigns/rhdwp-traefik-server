FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends openssh-client \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 1000 fleet \
    && useradd --uid 1000 --gid 1000 --home-dir /home/gaswirth --create-home --shell /usr/sbin/nologin fleet \
    && mkdir -p /home/gaswirth/.ssh /home/gaswirth/.config \
    && chown -R 1000:1000 /home/gaswirth

WORKDIR /opt/fleet-dashboard
COPY app /opt/fleet-dashboard/app

USER 1000:1000
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/home/gaswirth \
    DASH_BIND=0.0.0.0 \
    DASH_PORT=8080 \
    LINODE_CLI_CONFIG=/home/gaswirth/.config/linode-cli \
    SSH_IDENTITY=/home/gaswirth/.ssh/id_ed25519 \
    SSH_KNOWN_HOSTS=/home/gaswirth/.ssh/known_hosts \
    LINODE_DOMAIN=roundhouse-designs.com

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3).read()"

CMD ["python", "-m", "app"]
