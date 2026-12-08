"""Section T of docs/test-plan.md (T1 to T4): the deployment files, checked without AWS."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
INFRA = ROOT / "infra"
APP = (INFRA / "app.yaml").read_text(encoding="utf-8")
DEPLOY_FILES = ["app.yaml", "guardrail.yaml", "deploy-app.ps1", "teardown-app.ps1", "deploy-guardrail.ps1",
                "teardown-guardrail.ps1", "vectors.yaml", "deploy-vectors.ps1", "teardown-vectors.ps1"]


def code_lines(path: Path):
    """Lines without comments (# in YAML and PowerShell; <# #> help blocks skipped)."""
    in_help = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("<#"):
            in_help = True
        if in_help:
            in_help = "#>" not in line
            continue
        yield line.split("#", 1)[0] if not line.lstrip().startswith(("'", '"')) else line


def role_statements() -> dict[str, str]:
    """Sid -> the statement's text, from the instance role in app.yaml."""
    block = APP[APP.index("PolicyName: triage-app"):APP.index("AppInstanceProfile:")]
    parts = re.split(r"\n\s+- Sid: ", block)[1:]
    return {p.split()[0]: p for p in parts}


# --- T1: nothing named after Project 2 -----------------------------------------------------------


@pytest.mark.parametrize("name", DEPLOY_FILES)
def test_t1_no_project_2_names_outside_comments(name):
    offenders = [line for line in code_lines(INFRA / name) if "gde-project2" in line]
    assert not offenders, offenders


def test_t1_app_config_reads_this_projects_parameters():
    config = (ROOT / "app" / "config.py").read_text(encoding="utf-8")
    for p in ("/gde-final/guardrail-id", "/gde-final/guardrail-version", "/gde-final/flask-secret-key"):
        assert p in config
    assert "/gde-project2/guardrail" not in config and "/gde-project2/flask" not in config


# --- T2: least-privilege role ---------------------------------------------------------------------


def test_t2_role_has_titan_vectors_guardrail_and_no_kb():
    sids = role_statements()
    assert "RetrieveFromOurKb" not in sids and "bedrock:Retrieve" not in APP and "KbId" not in APP
    assert "foundation-model/${EmbeddingModel}" in sids["EmbedWithTitan"]
    vec = sids["OurVectorIndexOnly"]
    for action in ("QueryVectors", "GetVectors", "ListVectors", "PutVectors", "DeleteVectors"):
        assert f"s3vectors:{action}" in vec
    assert "bucket/${VectorBucket}/index/${VectorIndex}" in vec and "s3vectors:*" not in vec
    assert "guardrail/${GuardrailId}" in sids["ApplyOurGuardrail"] and "/gde-final/guardrail-id" in APP


def test_t2_wildcard_resources_only_where_aws_requires_them():
    wildcard = {sid for sid, text in role_statements().items() if 'Resource: "*"' in text}
    assert wildcard == {"DecryptSecureStringsViaSsmOnly", "EcrLogin"}
    assert "kms:ViaService" in role_statements()["DecryptSecureStringsViaSsmOnly"]


# --- T3: volume, settings, one worker --------------------------------------------------------------


def test_t3_user_data_mounts_the_volume_and_sets_retrieval_and_tracing():
    assert "mkdir -p /var/lib/triage" in APP and "chown 10001:10001 /var/lib/triage" in APP
    assert "-v /var/lib/triage:/srv/runs" in APP
    assert "-e RETRIEVAL=improved" in APP and "-e TRACING=${Tracing}" in APP
    assert "Default: gde-final" in APP


def test_t3_one_gunicorn_worker_and_the_app_runs_as_uid_10001():
    docker = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert '"--workers", "1"' in docker and "useradd --uid 10001" in docker and "WORKDIR /srv" in docker
    assert "COPY tools/users.py tools/docs.py tools/" in docker
    ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    assert "!kb/" not in ignore and "!runs" not in ignore and ".env" not in ignore.replace("!.env", "")


# --- T4: deploy script ---------------------------------------------------------------------------------


def test_t4_no_shared_password_and_seed_never_overwrites():
    deploy = (INFRA / "deploy-app.ps1").read_text(encoding="utf-8")
    assert "app-password" not in deploy and "Read-Host \"Choose the demo sign-in password\"" not in deploy
    assert "REFUSED: the instance already has documents" in deploy
    assert "users.sqlite" not in deploy.split("$SeedDocuments) {", 1)[1].split("Write-Host \"Documents seeded", 1)[0]
    assert "file://$paramsFile" in deploy
    teardown = (INFRA / "teardown-app.ps1").read_text(encoding="utf-8")
    assert '"Key=project,Values=gde-final"' in teardown and "app-password" not in teardown


def test_t16_seeded_folders_are_writable_by_the_app():
    """Folders packed on Windows arrive read-only (dr-xr-xr-x), so replacing a document failed."""
    script = (ROOT / "infra" / "deploy-app.ps1").read_text(encoding="utf-8")
    assert "chown -R 10001:10001 `$D; chmod -R u+rwX `$D;" in script
