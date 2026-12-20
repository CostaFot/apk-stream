# The front door as a Railway service: the page, the APK checks, and the
# Railway CLI it drives to start a sandbox per player. Railway builds it from
# GitHub on every push that changes frontdoor/; by hand, from the repo root:
#   railway up --service frontdoor
# The service needs RAILWAY_TOKEN (a project token for the environment the
# sandboxes run in) and a volume at /data, which keeps the day's phone time
# across deploys (USAGE_FILE in frontdoor.py). FRONTDOOR_PASSWORD, when set,
# lets the phones of those who give it reach the internet.
FROM docker.io/library/python:3.13-slim

ARG RAILWAY_CLI=5.71.0
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates gzip \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir /tmp/cli \
    && curl -fsSL "https://github.com/railwayapp/cli/releases/download/v${RAILWAY_CLI}/railway-v${RAILWAY_CLI}-x86_64-unknown-linux-musl.tar.gz" \
       | tar -xz -C /tmp/cli \
    && find /tmp/cli -name railway -type f -exec install -m 755 {} /usr/local/bin/railway \; \
    && rm -rf /tmp/cli && railway --version

WORKDIR /app
COPY frontdoor.py backends.py agent.py phonetools.py index.html qa.html og.png ./
# The QA page's pictures
COPY qa/ ./qa/
# The samples (SAMPLES in frontdoor.py). A split set's folder comes along too,
# though a phone installs it from the checkpoint, where refresh.sh puts it.
COPY samples/ ./samples/
ENV HOST=0.0.0.0 BACKEND=railway PYTHONUNBUFFERED=1
CMD ["python3", "frontdoor.py"]
