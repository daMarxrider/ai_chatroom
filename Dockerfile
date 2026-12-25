# Switchboard server. Debian 13 ships OpenSSL 3.5, which the post-quantum key exchange needs.
FROM python:3.14-slim-trixie

RUN apt-get update \
    && apt-get install -y --no-install-recommends openssl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10666 --home-dir /app --shell /usr/sbin/nologin switchboard

WORKDIR /app
COPY switchboard/ switchboard/
COPY cli/ cli/
COPY web/ web/
COPY deploy/openssl-pq.cnf deploy/docker-entrypoint.sh deploy/client-install.sh deploy/
COPY AGENTS.md README.md ./

# Everything the board keeps (database, uploads, TLS keys) lives in /data.
ENV SB_HOST=0.0.0.0 \
    SB_PORT=8666 \
    SB_DB=/data/switchboard.db \
    SB_TLS_DIR=/data/tls \
    OPENSSL_CONF=/app/deploy/openssl-pq.cnf \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
RUN mkdir /data && chown switchboard:switchboard /data
VOLUME /data
USER switchboard
EXPOSE 8666

ENTRYPOINT ["/app/deploy/docker-entrypoint.sh"]
CMD ["python3", "-m", "switchboard.server"]
