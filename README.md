# Repair Triage Assistant

GDE AI Engineering course, final project (a continuation of Project 2) · Tola Fadahunsi · December 2026

![A tenant reports black mould and a coughing three-year-old; Repair Triage answers P1 Emergency, make safe within 24 hours, citing policy RHP-6](docs/hero.svg)

A staff tool for the repairs officers of a UK social landlord. A tenant's repair report (their own words, up to three photos) goes in. Out comes a triage case for a person to decide: the **priority and legal deadline**, the **hazards found in the text and photos**, a **summary that cites the policy it relies on**, the **questions to ask the tenant**, and **why a person needs to look**. The officer approves or overrides. A separate **policy assistant** answers officers' follow-up questions from the same documents.

The landlord, **Riverside Homes, is fictional** and so are its tenants and homes. The law is real: Awaab's Law sets deadlines for social landlords in England (emergency hazards made safe within 24 hours, significant hazards investigated within 10 working days).

**Plan and decisions:** `docs/PLAN-final.md` · **Test plan:** `docs/test-plan.md` · **Evaluation:** `docs/evaluation.md` · **Cost and cleanup:** `docs/cost-estimate.md`

**Evidence:** the docs cite run outputs and screenshots as `evidence/NN-...`. That folder is shared separately (the link is in the submission email) and is not tracked in git, so those paths do not open from this repository alone.

## Architecture

![Architecture: prepare the evidence, triage a report, ask the policy assistant](docs/architecture-card.svg)

The two diagrams below show more detail: what happens to a report, then where it runs. On GitHub they can be zoomed and moved. The full single diagram is [`docs/architecture.png`](docs/architecture.png) (source `docs/architecture.mmd`).

### Request flow

Green steps are code, orange steps use Claude Haiku 4.5, blue are stores.

```mermaid
flowchart TD
    officer["Repairs officer<br/>report + up to 3 photos"] --> val
    val["1 Validate<br/>file type, size, property"] --> guard
    guard["2 Prompt-attack check<br/>Bedrock Guardrail, flags only"] --> ext
    ext["3 Extract facts<br/>forced tool call, schema"] --> vis
    ext -. "not a repair" .-> stop(["Case closed"])
    vis["4 Read photos"] --> rules
    rules["5 Priority and deadline rules<br/>RHP-1 to 15, Awaab's Law phase"] --> agent
    agent["6 Agent with tools<br/>max 3 searches"] --> chk
    agent -- "search_policy" --> ret
    ret["Retrieval<br/>top 20, phase and status filter<br/>Haiku rerank to 4"] --> vec[("S3 Vectors index")]
    chk["7 Output checks<br/>dates and priority match rules<br/>citations were retrieved"] --> case
    case[("DynamoDB case")] --> review{"Officer approves<br/>or overrides"}

    docs["Documents page<br/>PDF or DOCX upload"] --> ing
    ing["Ingestion<br/>extract, label, chunk by heading<br/>embed only changed chunks"] --> vec
    asst["Policy assistant<br/>follow-ups, context budget, memory"] --> ret

    classDef code fill:#e8f4ea,stroke:#2e7d32,color:#1b3d1f
    classDef model fill:#fff4e5,stroke:#b26a00,color:#4a2c00
    classDef store fill:#e8eef9,stroke:#2f5aa8,color:#14284d
    class val,rules,chk code
    class guard,ext,vis,agent,ret,ing,asst model
    class vec,case store
```

### Where it runs

```mermaid
flowchart LR
    user["Officer's browser"] -- "HTTP<br/>my IP only" --> ec2
    subgraph aws["AWS eu-west-2 London"]
        ecr["ECR image"] -. "pull" .-> ec2
        ec2["EC2 t3.small<br/>Docker, Flask, LangGraph<br/>IAM role, no keys"]
        ec2 --> bedrock["Bedrock: Haiku 4.5,<br/>Titan Embeddings V2, Guardrail"]
        ec2 --> vec[("S3 Vectors index")]
        ec2 --> ddb[("DynamoDB cases")]
        ec2 --> s3["S3 uploads<br/>private, 90-day expiry"]
        ec2 --> disk[("Instance disk, SQLite<br/>users, documents, cache, memory")]
        ec2 -. "config, secrets" .-> ssm["SSM Parameter Store"]
        ec2 -. "logs" .-> cw["CloudWatch Logs"]
    end
    ec2 -. "masked traces" .-> ls["LangSmith EU"]
```

Deployed with 3 CloudFormation stacks (vectors, guardrail, app) and watched by AWS Budgets and Cost Anomaly Detection.

## What the final project adds

| Requirement | What was built | Code | Evidence |
|---|---|---|---|
| **R1 Reranking** | Vector search returns 20 passages; Claude Haiku scores each and the best 4 are kept. If the reply is invalid or the model unavailable, vector order is used and the fallback recorded. The assistant also keeps one of the 4 places for the landlord's policy | `app/retrieval.py` | Test plan O and R7; rerank on against off in `docs/evaluation.md` |
| **R2 Automated ingestion and labelling** | Upload a PDF or DOCX: text extracted to Markdown, a validated JSON metadata file, labels from Haiku from fixed lists, chunks by heading, embeddings, index update. Retrieval is filtered by status and Awaab's Law phase; a person can correct labels (never overwritten) and the page shows processing state, errors and a "needs label review" warning | `app/ingest/`, Documents page, `docs/labels.md` | Test plan H to L, N, AA to AC; `evidence/29`, `32`, `33` |
| **R3 Context and memory** | Assistant threads owned by one user, follow-ups rewritten as standalone questions, a context budget, summaries of older turns (never treated as evidence), saved preferences, clear memory | `app/assistant.py`, Assistant and Settings pages | Test plan P; user isolation in `docs/evaluation.md` |
| **R4 Observability** | LangSmith EU traces with spans for each step, search, tool call and model call: tokens, cost, latency, prompt version, request ID. Identifiers are masked before sending | `app/tracing.py` | Test plan Q (one poor result explained from its trace: Q12) |
| **R5 Evaluation** | 31 cases, seven retrieval configurations on the same questions (the first six also in LangSmith as experiments, `tools/eval_upload.py`; `hybrid-policy` was added on 16 Dec and is not uploaded), predictions written before each run | `tools/eval.py`, `tests/eval_cases.json` | `docs/evaluation.md`, test plan R |
| **R6 Document updates and re-embedding** | Replace, archive, restore or delete a document. A chunk is re-embedded when its embedding input changes and reused otherwise (an insertion in a long section moves the later chunk boundaries, so those are re-embedded too); the same file uploaded again is refused | `app/ingest/service.py`, `embed.py`, `index.py` | Test plan K, L, R8 and AD; `evidence/30`, `31`, `docs/evaluation.md` (U1 to U5) |

## The one design rule

**The model reads and explains; code decides.** Priority and deadlines come from the landlord's rules written in Python (`app/rules/`), tested without any model. The model extracts facts, reads photos and writes the explanation; code then removes any priority, date or timescale in that explanation that the rules did not produce, and any citation to a passage that was never retrieved. A photo can raise a priority but never lower it.

## How a report is processed

A LangGraph workflow (`app/workflow.py`, drawn in `docs/workflow.png`).

| Step | What happens | Code |
|---|---|---|
| 1. Validate | File type checked from the bytes (not the name), 5 MB and 3-photo limits, text length, property reference must exist. Bad input never reaches a model, so it costs nothing | `app/validation.py` |
| 2. Prompt-attack check | Bedrock Guardrail on the tenant's text. **Flags for a person; never blocks**, so a real emergency written with "ignore your instructions" in it is not lost | `app/guard.py` |
| 3. Extract | Claude Haiku 4.5 turns the report into structured facts (forced tool call, pydantic-validated). "Not a repair" stops here | `app/extraction.py`, `app/prompts/extraction_v3.md` |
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

Links, download steps and the facts the code relies on: `kb/README.md`. Documents are ingested by our own pipeline (`app/ingest/`, `tools/docs.py`, or the Documents page); chunks keep their heading, so citations name the section ("Riverside Homes repairs policy, RHP-8 Water leaks"). Project 2 used a Bedrock Knowledge Base instead; it belongs to Project 2 and stays selectable here for comparison only (`RETRIEVAL=kb`).

## Technology choices

| Choice | Why |
|---|---|
| **Python 3.14, Flask, gunicorn** | Quick route to a working app; boto3 and LangGraph are Python-first |
| **Claude Haiku 4.5 on Bedrock**, EU inference profile `eu.anthropic.claude-haiku-4-5-20251001-v1:0` | Cheapest current Claude model that reads images; reliable forced tool use for structured output (D6). The EU profile keeps tenant data in Europe (D13, F3) |
| **Own ingestion pipeline on S3 Vectors**, Titan Text Embeddings V2 | Labels, versions, re-embedding only chunks whose text changed (with the limit in `PLAN-final.md` section 9) and a phase filter under our control (F1, F9, F11). S3 Vectors avoids OpenSearch Serverless's standing cost |
| **Haiku as the reranker** | The class pattern: a strict score schema and a recorded fallback, with no second model supplier (F2) |
| **pypdf and the standard library** for PDF and DOCX | No `python-docx`: Windows Smart App Control blocks its `lxml` dependency (F6) |
| **LangGraph**, traced to **LangSmith EU** | An explicit graph with early exits (D7). Traces go to the EU region with identifiers masked first; the report text itself is sent (F3) |
| **Per-user sign-in** with `officer` and `editor` roles | Only editors change documents; passwords are stored as salted hashes (F5) |
| **No answer caching** | A cached answer could outlive the document or date it came from (F16) |
| **Bedrock Guardrails** via `ApplyGuardrail` | Prompt-attack detection and a grounding score without a second model call (D17) |
| **EC2 + Docker** | Simplest hosting for a synchronous web app; the same image runs locally and on AWS |
| **DynamoDB + S3**, SQLite on the instance disk | Cases and photos in DynamoDB and S3; users, document registry, embedding cache and assistant memory in SQLite |
| **CloudFormation + PowerShell scripts** | Each stack is built or removed with one command; nothing account-specific in the code (D11) |

Decisions and their reasons: `docs/PLAN-final.md` (F1 to F16) and `docs/PLAN.md` (D1 to D17).

## Repository layout

```
app/            web app (web.py, web_documents.py, web_assistant.py, templates/), workflow, model steps, prompts/, rules/, ingest/, retrieval.py, bm25.py, assistant.py, tracing.py, users.py
infra/          CloudFormation templates and deploy/teardown scripts (vectors, guardrail, app, account budget)
kb/             source documents (policy + 3 GOV.UK PDFs)
tests/unit/     536 unit tests (no AWS, no model calls)
tests/cases.json       34 triage cases run against the real model by tools/triage_local.py
tests/eval_cases.json  31 assistant evaluation cases run by tools/eval.py
tests/docs/     test documents for updates and injection
tests/photos/   test photos (AI-generated, see SOURCES.md) and generated bad files
tools/          triage_local.py, eval.py, eval_upload.py, docs.py, users.py, sync_docs.py, label_docs.py, make_eval_docs.py, check_*.py smoke tests, draw_workflow.py
data/           GOV.UK bank holidays (England and Wales)
docs/           plans and decisions, test plan, evaluation, labels, cost estimate, architecture, build guides
evidence/       NOT in the Git repository (see below)
```

### About `evidence/`

The docs cite files such as `evidence/59-full-run-extraction-v3/`. That folder holds run output and screenshots from my own testing, which contain account identifiers, local paths and IP addresses, so it is git-ignored. To produce your own, run the commands below and save the output; wording, token counts and costs will differ a little.

## Run it locally

Needs: PowerShell (or any shell), [uv](https://docs.astral.sh/uv/), the AWS CLI with a **named profile** for an account with Bedrock access to Claude Haiku 4.5 and Titan Text Embeddings V2 in eu-west-2, and the vectors and Guardrail stacks deployed (see "Deploy to AWS"). No keys go in the project: boto3 reads the profile.

```powershell
uv sync                                   # installs the locked dependencies into .venv
uv run python -m pytest -q                # 536 passed; no AWS needed

$env:AWS_PROFILE = "personal"             # your profile name
uv run python tools/users.py add <username> --role editor    # once per user; hidden password prompt
uv run flask --app "app.web:create_default_app()" run        # http://127.0.0.1:5000

uv run python tools\triage_local.py --case N2   # one triage case end to end, saved to runs\
uv run python tools\triage_local.py --all       # all 34 triage cases, about $0.85
uv run python tools\eval.py --config all        # assistant evaluation, the four main configurations; changes the policy and puts it back
```

On a new account the index is empty: sign in as an editor and upload the policy DOCX in `kb/` and the three PDFs in `kb/govuk/` on the **Documents** page.

Locally everything is stored under `runs\` (git-ignored): cases in `runs\web`, users in `runs\users.sqlite`, assistant threads and preferences in `runs\assistant.sqlite`, and the document registry and files. The vector bucket and index names and the Guardrail ID are read from SSM Parameter Store, where their stacks publish them. `RETRIEVAL` chooses the triage retrieval: `improved` (default), `improved-k10`, `filtered` (no rerank), `baseline`, `improved-policy`, `hybrid`, or `kb` (Project 2's Knowledge Base, for comparison only).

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

Everything is CloudFormation in **eu-west-2**, named and tagged `gde-final`. The scripts show the account and ask you to confirm before changing anything.

**Once per account:** enable Bedrock model access for Claude Haiku 4.5 (Anthropic's use-case form) and Titan Text Embeddings V2; set up cost alerts with `infra\setup-account-guardrails.ps1` (`docs/aws-account-setup.md`); install the AWS Session Manager plugin; for tracing, store the LangSmith key as shown above.

```powershell
.\infra\deploy-vectors.ps1   -AwsProfile personal   # S3 Vectors bucket and index
.\infra\deploy-guardrail.ps1 -AwsProfile personal   # Guardrail; checks two attacks are flagged and two reports are not
.\infra\deploy-app.ps1       -AwsProfile personal -SeedDocuments   # first deploy; needs Docker Desktop
```

`deploy-app.ps1` runs the unit tests, finds your public IP and the default VPC, builds and pushes the image to ECR, deploys `infra/app.yaml` and waits until `/health` reports the new version. `-SeedDocuments` copies your local document registry, files and embedding cache to a new instance (it refuses if the instance already has documents). Re-run without it to deploy a new version or after your IP changes.

**Then add users** on the instance (the script prints the instance ID):

```powershell
aws ssm start-session --target <instance-id> --region eu-west-2 --profile personal
sudo docker exec -it triage python tools/users.py add <username> --role editor
```

What `infra/app.yaml` creates: one EC2 t3.small running the container (IMDSv2, encrypted disk, no SSH); a security group allowing port 80 from your IP and HTTPS outbound only; a least-privilege IAM role (Haiku, Titan, this vector index, this Guardrail, this table, the bucket's `uploads/` prefix, `/gde-final/` parameters, this image, this log group); the DynamoDB cases table; a private, encrypted, TLS-only uploads bucket that deletes photos after 90 days; and a CloudWatch log group (14 days). Users, documents and assistant memory are on the instance disk: they survive a redeploy, but **not** a teardown.

## Clean up

```powershell
.\infra\teardown-app.ps1       -AwsProfile personal   # type DELETE; the app stack, ECR repository and app parameters
.\infra\teardown-guardrail.ps1 -AwsProfile personal
.\infra\teardown-vectors.ps1   -AwsProfile personal
```

`teardown-app.ps1` finishes by listing what is still tagged `project=gde-final`. The app was deployed on 7 Dec and torn down on 8 Dec (test plan T6 to T15); the vectors and Guardrail stacks have little or no idle cost and were kept. While deployed the app costs about $0.72 a day. Project 2's Knowledge Base is not managed from this repository.

## Evaluation in brief

Same index, answer prompt and four passages per answer; only how the four are chosen differs (`docs/evaluation.md`).

| Assistant, 23 turns | baseline | filtered | improved (triage default) | improved-k10 |
|---|---|---|---|---|
| Turns passed | 17 | 21 | **22** | 21 |
| Expected source kept (of 19) | 13 | 17 | **19** | 18 |
| Mean reciprocal rank | 0.487 | 0.689 | **0.974** | 0.895 |
| Wrong-phase passages kept | 28 | 0 | 0 | 0 |
| Cost per answer | $0.0032 | $0.0032 | $0.0111 | $0.0077 |

- **The phase filter does most of the work on pass rate.** Rerank moves the right passage to the top and nets one more correct answer, for 3.5 times the cost.
- **Two later configurations** also passed 22: `improved-policy` (one passage kept for the landlord's policy), now the **assistant's default**, and `hybrid` (keyword plus vector), which ranked lower and was slower, so it is not used. A third, `hybrid-policy` (both together), was tried on 16 Dec: it also passed 22 and also ranked lower (MRR 0.864), so the default stays `improved-policy`.
- **Behaviour cases passed:** document replacement changes the answer, no duplicates on re-upload, injection inside a document, failures and user isolation.
- **Triage:** all 34 cases passed on 8 Dec (`evidence/59-full-run-extraction-v3/`).
- **Prompts changed for measured failures:** `assistant_v2` (the model was not told today's date) and `extraction_v3` (a health condition was read as a symptom, giving P1 instead of P2).
- **Limits of these numbers:** a small set of cases written by the builder, graded by patterns, mostly one run each.

## Known limitations

- **Summaries can state a rule wrongly while the priority is right** (test plan section V). The checks confirm a citation was retrieved, not that it says what the sentence claims.
- **The assistant can leave out the deciding rule.** On the follow-up "And if a child under 5 lives there?" it answers the investigation timescale without saying that symptoms would make it an emergency. Keeping a policy passage among its sources (RHP-6) did not change the answer, and neither did an added prompt instruction, which was removed (test plan X7, X10).
- **The output date check can remove a true sentence** about past repairs, because the date did not come from the rules. The officer sees it listed as removed.
- **Masking covers identifiers only.** Report text, including health details, is sent to LangSmith EU.
- **The grounding score is recorded, not used:** it did not separate good summaries from bad ones.
- **HTTP only,** with access limited to one IP address. Production would add HTTPS.
- **Users, documents and memory live on one instance's disk,** with no backup.
- **Triage runs inside the web request** (10 to 30 s). Production would queue reports.
- **Photos are AI-generated** and cleaner than real tenant photos.
- **Double submission** is prevented in the browser only.
- **Property records** come from a seed file of three fictional homes.
- **No CloudWatch alarm** on errors; logs only.
