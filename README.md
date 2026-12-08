# Repair Triage Assistant

GDE AI Engineering course, Project 2 · Tola Fadahunsi · November 2026

A staff tool for the repairs officers of a UK social landlord. A tenant's repair report (their own words, up to three photos) goes in. Out comes a triage case for a person to decide: the **priority and legal deadline**, the **hazards found in the text and photos**, a **summary that cites the policy it relies on**, the **questions to ask the tenant**, and **why a person needs to look**. The officer approves or overrides.

The landlord, **Riverside Homes, is fictional** and so are its tenants and homes. The law is real: Awaab's Law sets deadlines for social landlords in England (emergency hazards made safe within 24 hours, significant hazards investigated within 10 working days).

**Demo video (about 8 min):** `GDEProject2.mp4` in this folder · **Architecture:** `docs/architecture.png` · **Evaluation:** `docs/evaluation.md` · **Cost and cleanup:** `docs/cost-estimate.md`

![Architecture](docs/architecture.png)

## The one design rule

**The model reads and explains; code decides.** Priority and deadlines come from the landlord's rules written in Python (`app/rules/`), tested without any model. The model extracts facts, reads photos and writes the explanation; code then removes any priority, date or timescale in that explanation that the rules did not produce, and any citation to a passage that was never retrieved. A photo can raise a priority but never lower it.

## How a report is processed

A LangGraph workflow (`app/workflow.py`, drawn in `docs/workflow.png`). Green steps in the diagram are code, orange steps use the model.

| Step | What happens | Code |
|---|---|---|
| 1. Validate | File type checked from the bytes (not the name), 5 MB and 3-photo limits, text length, property reference must exist. Bad input never reaches a model, so it costs nothing | `app/validation.py` |
| 2. Prompt-attack check | Bedrock Guardrail on the tenant's text. **Flags for a person; never blocks**, so a real emergency written with "ignore your instructions" in it is not lost | `app/guard.py` |
| 3. Extract | Claude Haiku 4.5 turns the report into structured facts (forced tool call, pydantic-validated). "Not a repair" stops here | `app/extraction.py`, `app/prompts/extraction_v2.md` |
| 4. Photos | Haiku reads each photo: matches the report? quality? hazards seen? | `app/vision.py`, `app/prompts/vision_v2.md` |
| 5. Rules | Priority P1 to P5 from policy RHP-1 to 15; Awaab's Law Phase 1 or 2 by report date; working days with England and Wales bank holidays | `app/rules/` |
| 6. Agent | Haiku with three tools: `search_policy` (our index: phase filter + Haiku rerank, `app/retrieval.py`), `get_property_history` (bound to this case, takes no ID), `submit_summary`. At most 3 searches, enforced in code | `app/agent.py`, `app/prompts/agent_v2.md` |
| 7. Checks | Sentences with a priority, date or timescale the rules didn't produce are removed (and listed for the officer); citations must be retrieved passages; a Guardrail grounding score is recorded | `app/checks.py`, `app/guard.py` |

Every case ends in one of: `rejected` (form shown again, nothing stored), `not_a_repair`, `triaged`, `needs_review`, or `manual_triage` (the AI service failed after 4 attempts; the case is kept for a person).

## Source documents

| Document | Source |
|---|---|
| Awaab's Law Phase 1 guidance (timeframes for repairs; in force from 27 Oct 2025) | GOV.UK, MHCLG, Open Government Licence v3.0 |
| Awaab's Law Phase 2 guidance (from 30 Nov 2026; adds excess cold, electrical, fire and other hazards) | GOV.UK, MHCLG, Open Government Licence v3.0 |
| Awaab's Law Phase 2: guidance to support triaging of hazards (scenarios, vulnerability) | GOV.UK, MHCLG, Open Government Licence v3.0 |
| Riverside Homes repairs policy, RHP-1 to 15 (fictional, written for this project) | Own work |

Links, download steps and the facts the code relies on: `kb/README.md`. Documents are ingested by our own pipeline (`app/ingest/`, `tools/docs.py`, or the Documents page); chunks keep their heading, so citations name the section ("Riverside Homes repairs policy, RHP-8 Water leaks"). Project 2 built a Bedrock Knowledge Base instead; that is documented in `..\project 2 (repair triage)`.

## Technology choices

| Choice | Why |
|---|---|
| **Python 3.14, Flask, gunicorn** | Fastest route to a working app in one week; boto3 and LangGraph are Python-first. A Spring Boot rebuild is planned separately |
| **Claude Haiku 4.5 on Bedrock**, EU inference profile `eu.anthropic.claude-haiku-4-5-20251001-v1:0` | Cheapest current Claude model that reads images; reliable forced tool use for structured output. Claude 5.x was not enabled for these accounts (D6). The EU profile keeps tenant data in Europe (D13) |
| **Own ingestion pipeline on S3 Vectors**, Titan Text Embeddings V2, Haiku rerank | Labels, versions, re-embedding only changed chunks and a phase filter, which a managed Knowledge Base doesn't give us (F1, F2, F11). S3 Vectors avoids OpenSearch Serverless's standing cost. Project 2 used a Bedrock Knowledge Base (D4, D16) |
| **LangGraph**, traced to **LangSmith EU** when `TRACING=langsmith` | The workflow as an explicit graph with early exits; reuses the course's LangGraph exercises (D7). Traces go to LangSmith's EU region with identifiers masked first (F3; the report text itself is sent); off by default |
| **Bedrock Guardrails** via `ApplyGuardrail` | Prompt-attack detection and grounding scores without a second model call (D17) |
| **EC2 + Docker** | Simplest hosting for a synchronous web app; one container image runs the same locally and on AWS |
| **DynamoDB + S3** | Cases (one item each, conditional write for decisions) and photos; no standing cost |
| **CloudFormation + PowerShell scripts** | The whole stack rebuilds or disappears with one command per stack; nothing account-specific in the code (D11) |

All decisions with their reasons: `docs/PLAN.md` section 4 (D1 to D17).

## Repository layout

```
app/            web app (web.py, web_documents.py, web_assistant.py, templates/), workflow, model steps, prompts/, rules/, ingest/, retrieval.py, assistant.py, tracing.py, users.py
infra/          CloudFormation templates and deploy/teardown scripts (vectors, guardrail, app, account budget)
kb/             source documents (policy + 3 GOV.UK PDFs), ingested by app/ingest/
tests/unit/     415 unit tests (no AWS, no model calls)
tests/cases.json  32 end-to-end cases run against the real model by tools/triage_local.py
tests/photos/   test photos (AI-generated, see SOURCES.md) and generated bad files
tools/          triage_local.py (test runner), docs.py, users.py, sync_docs.py, label_docs.py, check_*.py smoke tests, draw_workflow.py
data/           GOV.UK bank holidays (England and Wales)
docs/           plan and decisions, test plan, evaluation, cost estimate, architecture, build guides
evidence/       NOT in this repo (git-ignored): local test-run output, see note below
```

### About `evidence/`

The docs cite files such as `evidence/18-full-run-2.txt` and `evidence/27-teardown.png`. That folder is **not included in this repository**. It holds output from my own test runs (run transcripts and screenshots from the AWS console and terminal), which contain account identifiers, local paths and IP addresses, so it is git-ignored.

To reproduce it, run the test cases yourself and capture the output: `uv run python tools/triage_local.py --all` runs the 32 cases in `tests/cases.json` (this calls the real model and costs about $0.77), and you can save the console output or take screenshots into a local `evidence/` folder. Your results will differ in wording, token counts and cost from the numbers quoted in the docs.

## Run it locally

Needs: Windows PowerShell (or any shell), [uv](https://docs.astral.sh/uv/), the AWS CLI with a **named profile** for an account that has Bedrock access to Claude Haiku 4.5 in eu-west-2, Titan Text Embeddings V2, and the vector index (`infra\deploy-vectors.ps1`) and Guardrail deployed (next section). No keys go in the project: boto3 reads the profile.

```powershell
uv sync                                   # installs the locked dependencies into .venv
uv run python -m pytest -q                          # 415 passed; no AWS needed

$env:AWS_PROFILE = "personal"             # your profile name
uv run python tools\triage_local.py --case N2          # one case end to end, saved to runs\
uv run python tools\triage_local.py --all              # all 32 cases, about $0.77 (our index + rerank)

uv run python tools/users.py add tola --role editor   # once; hidden password prompt (F5)
uv run flask --app "app.web:create_default_app()" run  # http://127.0.0.1:5000 (also Documents and Assistant pages)
```

Locally, everything is stored under `runs\` (git-ignored): cases in `runs\web`, users in `runs\users.sqlite`, assistant threads and preferences in `runs\assistant.sqlite`, and the document registry and files. The vector bucket and index names and the Guardrail ID are read from SSM Parameter Store, where their stacks publish them; set `GUARDRAIL_ID` and `GUARDRAIL_VERSION` to override. `RETRIEVAL` chooses triage retrieval: `improved` (default), `improved-k10`, `baseline`, or `kb` (Project 2's Knowledge Base, for comparison only).

### Tracing (optional): LangSmith EU

Tracing is **off** by default. To switch it on (traces go to LangSmith's EU region only; plan F3, `app/tracing.py`). **Masked before sending:** email addresses, property references, postcodes, phone numbers and names that follow a title or a cue such as "my name is"; photos are sent as their size only. **Not masked:** the tenant's report (including any health details), officers' questions, household ages and past repairs, passages and answers.

```powershell
aws ssm put-parameter --name /gde-final/langsmith-api-key --type SecureString --value "<your key>"   # once
$env:TRACING = "langsmith"                 # the on switch for this app
$env:LANGSMITH_PROJECT = "gde-final-repair-triage"   # optional; this is the default
```

| Variable | Value |
|---|---|
| `TRACING` | `langsmith` to trace, `off` (default) not to |
| `LANGSMITH_API_KEY` | **Not used.** The key is read from SSM `/gde-final/langsmith-api-key`; never put it in a file here |
| `LANGSMITH_ENDPOINT` | Not needed (fixed in code). If set, it must be `https://eu.api.smith.langchain.com`, or the app refuses to start |
| `LANGSMITH_TRACING` / `LANGCHAIN_TRACING_V2` | **Leave unset or `false`.** If `true`, the app refuses to start: these make LangGraph trace with LangSmith's default client, which has no masking. Use `TRACING=langsmith` instead |

## Deploy to AWS

Everything is CloudFormation in **eu-west-2**, tagged `project=gde-project2`. Each script asks you to confirm the account before changing anything.

**Once per account (manual):** enable Bedrock model access for Claude Haiku 4.5 and submit Anthropic's use-case form; set up cost alerts with `infra\setup-account-guardrails.ps1` (`docs/aws-account-setup.md`).

```powershell
.\infra\deploy-vectors.ps1   -AwsProfile personal   # S3 Vectors bucket and index for our own ingestion pipeline
.\infra\deploy-guardrail.ps1 -AwsProfile personal   # Guardrail; checks two attacks are flagged and two reports are not
.\infra\deploy-app.ps1       -AwsProfile personal   # needs Docker Desktop running
```

`deploy-app.ps1` runs the unit tests, finds your public IP and the default VPC, builds and pushes the image to ECR, asks once for a sign-in password (stored as an SSM SecureString), deploys `infra/app.yaml` and waits until `/health` reports the new version. It prints the URL. Re-run it to deploy a new version or after your IP changes (the security group allows that one address only).

What `infra/app.yaml` creates: one EC2 t3.small running the container (IMDSv2, encrypted disk, no SSH; Session Manager instead); a security group allowing port 80 from your IP and HTTPS outbound only; a least-privilege IAM role (this model, this Knowledge Base, this Guardrail, this table and bucket prefix, this image, this log group); the DynamoDB cases table; a private, encrypted, TLS-only uploads bucket that deletes photos after 90 days; and a CloudWatch log group (14 days).

## Clean up

```powershell
.\infra\teardown-app.ps1       -AwsProfile personal   # type DELETE; empties the bucket, deletes the stack, ECR repo and app secrets
.\infra\teardown-guardrail.ps1 -AwsProfile personal
.\infra\teardown-vectors.ps1   -AwsProfile personal
```

`teardown-app.ps1` finishes by listing what is still tagged `project=gde-project2`, and `teardown-vectors.ps1` what is tagged `project=gde-final`. Project 2's Knowledge Base is not managed from this folder: it is removed with Project 2's own `infra\teardown-kb.ps1` in `..\project 2 (repair triage)` once Project 2 is marked (plan F13). The app was torn down on 11 Nov after the demo (`evidence/27-teardown.png`); the Knowledge Base and Guardrail have no meaningful idle cost and were kept. Costs: `docs/cost-estimate.md`.

## Evaluation in one paragraph

**Project 2 (as submitted):** 32 end-to-end cases (normal, edge, date boundaries, decision probes, reworded robustness cases) with expected outcomes and predictions written before the build; 187 unit tests. Three prompts went from v1 to v2, each for a measured failure (an insecure door read as routine; a bucket drip read as uncontrolled water; the agent restating home details). Full run 2 with everything on passed 23 of 26; the three failures were a test expectation, a lost summary and a grounding flag, all fixed. **Full run 3 on the final code passed 32 of 32**, including the six reworded cases, for $0.42 (`evidence/28-full-run-3.txt`). Two Guardrail settings were chosen by measurement: prompt-attack strength LOW (HIGH and MEDIUM flagged an ordinary report as an attack), and grounding recorded but not used to flag (correct summaries scored anywhere from 0.05 to 0.97). Details, prompt log and limitations: `docs/evaluation.md`.

**Final project so far:** the same 32 cases pass 32 of 32 on our own index with the phase filter and rerank ($0.77, `evidence/37-regression-improved/`); the retrieval smoke test found the expected source for 5 of 5 questions with the improved configuration and 4 of 5 with the baseline (`evidence/36`). The assistant evaluation (30 cases, three retrieval configurations, `docs/evaluation.md`): improved kept the expected source 19/19 times against 13/19 for plain vector search, with no wrong-phase guidance (baseline 28), 22/23 answers passing against 17/23, at $0.011 against $0.003 per answer; a document replacement changed the answer from 5 to 3 working days and back; user isolation, injection and failure cases 12/12 (`evidence/44-eval/`). Test plan sections H to Q: `docs/test-plan.md`.

## Known limitations

- **HTTP, one shared password.** Production would add HTTPS (load balancer + certificate) and per-user sign-in (Cognito). The network lock to one IP is the compensating control for the demo.
- **Triage runs inside the web request** (10 to 30 s). Production would queue reports and process them in a worker.
- **Photos are AI-generated** and cleaner than real tenant photos, so photo results may overstate real-world accuracy.
- **Citations are checked for existence, not meaning**: a cited passage can be real but a weak fit (N2's [S2] cites a kitchen scenario). The officer can open every passage from the case page.
- **Double submission** is prevented in the browser only (the button disables); there is no server-side idempotency key.
- **Property records** come from a seed file of three fictional homes, not a housing system.
- **No CloudWatch alarm** on errors; logs only.
- **Data retention**: photos expire after 90 days; case records are kept until teardown. A real landlord's UK GDPR retention policy would set this.
