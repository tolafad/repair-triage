# Repair Triage web app. Built and pushed by infra/deploy-app.ps1; runs on the EC2 instance.
# No credentials in the image: boto3 uses the EC2 instance role; the session key and the
# LangSmith key come from SSM Parameter Store at start-up. Users are added on the instance
# with tools/users.py (hidden prompt). runs/ is a host folder mounted by app.yaml.
FROM python:3.14-slim

ARG APP_VERSION=dev
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 APP_VERSION=$APP_VERSION
WORKDIR /srv

# Exact, hash-checked versions exported from uv.lock by the deploy script.
COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements.txt

COPY app/ app/
COPY data/bank-holidays.json data/bank-holidays.json
COPY tests/seed/properties.json tests/seed/properties.json
# Tools run on the instance through Session Manager (adding users; document commands).
COPY tools/users.py tools/docs.py tools/

RUN useradd --uid 10001 --no-create-home appuser
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"

# 1 process x 8 threads: SQLite stores and the in-process document worker (F10) belong to one
# process (plan section 9, 29 Nov). A triage waits on Bedrock for 10-30 s, so threads keep the
# pages responsive. --timeout above the slowest triage seen (~30 s).
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "8", "--timeout", "120", \
     "--access-logfile", "-", "app.web:create_default_app()"]
