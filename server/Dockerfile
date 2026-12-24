# SMS Gateway server image. Build context: this directory (server/).
#   docker build -t smsgw:local server
# Run exactly ONE container (one process, one worker): the rate limiter is in-process and the
# scheduler lease assumes a single server. See docs/self-hosting.md.

FROM python:3.11.11-slim AS build
WORKDIR /src
ARG SMSGW_VERSION=
COPY pyproject.toml ./
COPY smsgw ./smsgw
# stamp the package version (reported by /healthz) when --build-arg SMSGW_VERSION=x.y.z is given
RUN if [ -n "$SMSGW_VERSION" ]; then sed -i "s/^version = .*/version = \"$SMSGW_VERSION\"/" pyproject.toml; fi
RUN pip install --no-cache-dir build && python -m build --wheel --outdir /wheels

FROM python:3.11.11-slim
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    HOST=0.0.0.0 \
    PORT=8080 \
    DATABASE_URL=sqlite:////data/smsgw.db \
    MASTER_KEY_FILE=/data/master.key \
    SERVER_KEY_FILE=/data/server.pem
RUN useradd --system --uid 10001 --user-group --home-dir /nonexistent --shell /usr/sbin/nologin smsgw \
    && mkdir /data && chown smsgw:smsgw /data && chmod 700 /data
COPY --from=build /wheels /wheels
RUN pip install /wheels/*.whl && rm -rf /wheels
USER smsgw
WORKDIR /data
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD ["python", "-c", "import os,sys,urllib.request as u; sys.exit(0 if u.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT','8080'), timeout=4).status == 200 else 1)"]
ENTRYPOINT ["python", "-m", "smsgw"]
