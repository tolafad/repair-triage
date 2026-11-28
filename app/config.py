"""All settings come from environment variables, with defaults for local runs.
No credentials here or anywhere in the project: boto3 finds them itself
(AWS_PROFILE locally, the EC2 instance role when deployed)."""
import os

AWS_REGION = os.environ.get("AWS_REGION", "eu-west-2")
MODEL_ID = os.environ.get("MODEL_ID", "eu.anthropic.claude-haiku-4-5-20251001-v1:0")

# USD per 1M tokens, Claude Haiku 4.5, Bedrock "Geo and In-region Cross-region
# Inference", Europe (London): $1.10 input / $5.50 output (Global profile: $1.00 / $5.00).
# Checked: 8 Nov 2026, aws.amazon.com/bedrock/pricing (evidence/10-bedrock-pricing-2026-11-08.pdf)
PRICE_INPUT_PER_M = float(os.environ.get("PRICE_INPUT_PER_M", "1.10"))
PRICE_OUTPUT_PER_M = float(os.environ.get("PRICE_OUTPUT_PER_M", "5.50"))

MAX_ATTEMPTS = int(os.environ.get("BEDROCK_MAX_ATTEMPTS", "4"))   # 1 call + 3 retries (waits 2, 4, 8 s)
RETRY_BASE_SECONDS = float(os.environ.get("BEDROCK_RETRY_BASE_SECONDS", "2.0"))

# Knowledge Base. KB_ID wins if set; otherwise the app reads the SSM parameter the
# Project 2 KB stack publishes (its infra/kb.yaml, in ..\project 2 (repair triage)), so no
# account-specific ID is written in the code. Used only when RETRIEVAL=kb.
KB_ID = os.environ.get("KB_ID", "")
KB_ID_PARAMETER = os.environ.get("KB_ID_PARAMETER", "/gde-project2/kb-id")
KB_RESULTS = int(os.environ.get("KB_RESULTS", "4"))   # top-k passages per search (D16)
# Which retrieval the triage agent uses: "kb" (Project 2 Knowledge Base), or our own index
# with "improved" (filter + rerank) or "baseline" (vector top 4) settings (F12, F13).
# Default "improved" since 29 Nov: the 32-case regression passed 32/32 on our index (test
# plan O13, evidence/37). "kb" (Project 2's Knowledge Base, owned and torn down by
# Project 2, see app/kb.py) stays selectable for comparison (F13).
RETRIEVAL = os.environ.get("RETRIEVAL", "improved")

# Bedrock Guardrail (infra/guardrail.yaml). Env vars win; otherwise the SSM parameters.
GUARDRAIL_ID = os.environ.get("GUARDRAIL_ID", "")
GUARDRAIL_VERSION = os.environ.get("GUARDRAIL_VERSION", "")
GUARDRAIL_ID_PARAMETER = os.environ.get("GUARDRAIL_ID_PARAMETER", "/gde-project2/guardrail-id")
GUARDRAIL_VERSION_PARAMETER = os.environ.get("GUARDRAIL_VERSION_PARAMETER", "/gde-project2/guardrail-version")
# USD per 1,000 text units (1 unit = up to 1,000 characters). AWS Bedrock pricing, Guardrails.
PRICE_GUARD_CONTENT_PER_1K_UNITS = float(os.environ.get("PRICE_GUARD_CONTENT_PER_1K_UNITS", "0.15"))
PRICE_GUARD_GROUNDING_PER_1K_UNITS = float(os.environ.get("PRICE_GUARD_GROUNDING_PER_1K_UNITS", "0.10"))
# Grounding score is recorded on every case; it sends a case to review only if this is on.
# Off since 9 Nov (D17): correct summaries scored 0.05-0.97, so no threshold separated them
# from a wrong one (0.00). One sentence of advice ("investigate why the repair failed")
# pulled a correct summary to 0.05. The code checks remain the guard on priority/dates/citations.
GROUNDING_FLAGS_REVIEW = os.environ.get("GROUNDING_FLAGS_REVIEW", "false").lower() == "true"

# Web app (app/web.py). Property records come from the seed file, locally and on AWS (three
# fictional homes; a housing system's API would replace it in production).
PROPERTIES_FILE = os.environ.get("PROPERTIES_FILE", "tests/seed/properties.json")
# Where cases are kept: "local" (SQLite + folder, git-ignored) or "dynamodb" (DynamoDB + S3, on AWS).
STORE = os.environ.get("STORE", "local")
LOCAL_STORE_DIR = os.environ.get("LOCAL_STORE_DIR", "runs/web")
CASES_TABLE = os.environ.get("CASES_TABLE", "")
UPLOADS_BUCKET = os.environ.get("UPLOADS_BUCKET", "")
# Per-user sign-in (F5): the users table. SQLite locally (git-ignored); DynamoDB with the deployment.
USERS_DB = os.environ.get("USERS_DB", "runs/users.sqlite")
# Assistant threads, summaries and preferences (F4, R3); DynamoDB with the deployment.
ASSISTANT_DB = os.environ.get("ASSISTANT_DB", "runs/assistant.sqlite")
# Observability (R4, F3): "off" or "langsmith" (EU endpoint, masked; key in SSM). Not
# LANGSMITH_TRACING, which app/tracing.py refuses because it would trace unmasked.
TRACING = os.environ.get("TRACING", "off")
LANGSMITH_PROJECT = os.environ.get("LANGSMITH_PROJECT", "gde-final-repair-triage")
# The Flask session key on AWS (SSM SecureString), shared by all gunicorn workers.
SECRET_KEY_PARAMETER = os.environ.get("SECRET_KEY_PARAMETER", "/gde-project2/flask-secret-key")
