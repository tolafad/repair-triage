# Final project: Repair Triage Assistant, next level (plan)

> **Status:** built. Written 25 Nov 2026 before the build (F2 changed and F13 to F16 added on 26 Nov). Sections 1 to 8 describe the intended approach; **section 9 records where the build departs from it**. Last updated 8 Dec 2026.
>
> Brief: `AI_Engineering_Final_Project_Guideline.docx`. It continues Project 2: **every Project 2 requirement still applies** (own frontend and backend, structured analysis, an agent with tools, image analysis, grounded answers with sources, review of uncertain results, AWS deployment, storage, access control, secrets, logs, cost, cleanup), plus six required improvements.

## 1. What the brief adds, and where the app stands

| # | Required improvement | Already in Project 2 | To build |
|---|---|---|---|
| R1 | **RAG reranking** | Top-4 retrieval with sources | Retrieve wide (about 20) → rerank → best 4; sources kept; fallback when rerank fails; **rerank on vs off on the same evaluation cases** |
| R2 | **Automated ingestion and labelling** | 4 documents loaded by script; policy split by section | Upload **PDF and DOCX** in the app → extract → **Markdown + JSON metadata** (doc ID, title, source, category, tags, version, status, content hash), validated → labels → chunk → embed → update the index. Filter retrieval by label; let a person correct labels; show processing status and errors |
| R3 | **Context and memory** | None (one triage run per case) | A **policy assistant page** with threads and follow-up questions; a context budget with space reserved for the answer; older turns trimmed or summarised; **per-user preferences kept across sessions**; "clear memory"; everything scoped to the signed-in user; current sources override older conversation |
| R4 | **Observability** | Per-call cost, tokens, latency and attempts; full trace per case; CloudWatch | Traces of retrieval, rerank, context building, model calls and tools, with request IDs, sources, prompt and model versions, timings, tokens, cost, errors and fallbacks; sensitive data masked; **one trace used to explain a poor result** |
| R5 | **Evaluation** | 32 triage cases, predictions, repeatable runner | **At least 20 new cases** with expected sources and answers: normal, missing information, follow-ups, document updates, failures, prompt injection, user isolation. Measures: retrieval quality, answer correctness, source support, latency, cost. **Baseline vs improved on the same dataset**, improvements and regressions documented. Repeatable command |
| R6 | **Document updates and re-embedding** | Bedrock KB re-sync skipped unchanged whole documents | Duplicate uploads, replacements, metadata changes, archive and delete; **reuse unchanged embeddings**, re-embed only changed embedding input; obsolete chunks out of retrieval; **show a replacement changes the answer and re-ingestion makes no duplicates** |

## 2. Decisions

| # | Decision | Why |
|---|---|---|
| F1 | **Own ingestion pipeline on S3 Vectors** (Titan Text Embeddings V2, our own chunks and metadata), replacing the managed Bedrock Knowledge Base for retrieval | Chosen by Tola 25 Nov. The brief asks for chunk-level reuse, label filters, deletion and visible status. The managed KB re-syncs whole documents and hides these steps. S3 Vectors stays serverless, cheap and in London |
| F2 | **LLM rerank with Claude Haiku 4.5 in London**, following the class `rag_rarank.py` pattern: retrieve about 20, score every chunk 0 to 1 in a strict schema, check every index comes back exactly once, keep retrieval order on ties, keep the best 4. **Fallback:** on timeout, throttling or an invalid reply, keep the vector-search order and **record the fallback in the trace**; auth or model-access errors fail loudly | Changed 26 Nov. Tola preferred not to add a dedicated proprietary reranker. Bedrock's rerank models aren't offered in eu-west-2 anyway (Cohere Rerank 3.5 and Amazon Rerank are in eu-central-1). Haiku is the model the app already uses, so there is no new vendor, region or dependency. Cost about $0.005 per question. An open-source cross-encoder (e.g. MiniLM, BGE) is a possible later comparison, not planned |
| F3 | **LangSmith, EU region (`eu.smith.langchain.com`), with identifiers masked before anything is sent** (wording corrected 8 Dec, section 9) | Chosen by Tola 25 Nov. Amends D13: traces leave the AWS account but stay in the EU (LangSmith EU runs on GCP EU), with identifiers masked: email addresses, property references, postcodes, phone numbers and names that follow a title or a cue such as "my name is"; photos are sent as their size only. The rest of the text is sent: the tenant's report (including any health details), officers' questions, household ages and past repairs, passages and answers. CloudWatch JSON logs stay as the in-account record |
| F4 | **A separate policy assistant page** (`/assistant`) for follow-up questions | Chosen by Tola 25 Nov. Officers ask questions about the policy and Awaab's Law guidance in threads; the triage flow stays as it is |
| F5 | **Per-user sign-in** (a small users table with hashed passwords; three demo users) instead of one shared password | Memory, preferences and threads must be scoped to the correct user, and the evaluation must test user isolation. Cognito is the production answer; stated as a limitation |
| F6 | **Extraction with pypdf (PDF) and the Python standard library (DOCX: `zipfile` + `xml.etree` reading `word/document.xml`)**; Word heading styles become Markdown headings; PDFs with no text are rejected with a clear message | Two formats, as the brief asks. OCR is an optional extension; not planned. DOCX changed 27 Nov from python-docx (see section 9) |
| F7 | **Labels by Haiku 4.5 from a fixed vocabulary**, validated in code; a person can correct them; corrections are kept and never overwritten by re-labelling. Vocabulary and decisions (document-level labels; policy `all_phases`): `docs/labels.md`, approved 28 Nov | Category, tags, hazard types and the Awaab's Law phase a document applies to. A fixed vocabulary makes labels usable as filters |
| F8 | **Chunking: by heading first, then by size inside long sections** (about 1,000 characters, 150 overlap) | The lesson's strategy, and what D16 already did by hand for the policy |
| F9 | **A chunk's identity is the hash of its embedding input** (heading path + text) | Unchanged chunks keep their embedding across versions; a changed chunk is re-embedded; removed chunks are deleted from the index |
| F10 | **Ingestion runs in the background** inside the app, with status in DynamoDB | A queue and worker would be the production design; stated as a limitation |
| F11 | **Phase-aware retrieval for the triage agent**: filter by status `active` and by the Awaab's Law phase in force on the report date | Uses R2's labels for a real conflict in this domain (Phase 1 vs Phase 2 guidance), the same problem as the lesson's two refund policies |
| F12 | **Evaluation runner `tools/eval.py --config baseline\|improved`**, results to `evidence/` and to LangSmith experiments | One command for R5. Baseline = vector search only (no rerank, no label filter); improved = rerank + filters |
| F13 | **The Bedrock Knowledge Base is no longer used** once our pipeline replaces it (changed 29 Nov: it is **not torn down from this project**, see section 9): our code does its four jobs (chunk, embed with Titan, store in S3 Vectors, search) so each step can be shown, tested and controlled | Decided 26 Nov. Qdrant (open source, used in the class lab) was considered: it would reuse the lab's index code, but adds a container whose data lives on the instance disk. S3 Vectors is what the KB already used behind the scenes, so no new tool |
| F14 | **Hybrid search (keyword BM25 + vector) as a stretch goal**, after the six required items; measured like rerank (on vs off, same cases) | Optional in the brief, but suited to this domain: exact terms such as "RHP-8", "10 working days", "Section 11" and "Phase 2" are where embeddings are weakest. The corpus is a few dozen documents, so BM25 can run in memory |
| F15 | **Check Bedrock prompt caching** for the fixed part of prompts (system prompt, tool definitions) on the observability day | Lowers cost and latency with no risk of stale answers, because only the unchanging prompt prefix is reused. Depends on Haiku 4.5 support and minimum prompt size on Bedrock |
| F16 | **No answer caching** (no reuse of a previous answer for a repeated question) | (1) The brief requires that **replacing a document changes the answer**: a cached answer could keep citing the old version. (2) **Memory and preferences are per user**: an answer shaped by one officer's preferences or conversation must not be served to another. (3) **Hit rate would be near zero for triage**: every repair report is unique, with its own photos, property and date. (4) Getting this right needs a cache key that includes the index version (document hashes), the user and their preferences, plus tests that an update invalidates it: cost and risk for little gain at this volume. The safe caches are kept: the **embedding cache** (F9) and, if supported, **prompt caching** (F15) |

## 3. Architecture changes

- **New:**
  - `app/ingest/`: extract, metadata, labels, chunk, embed, index, registry.
  - `app/retrieval.py`: vector search, filters, rerank, fallback.
  - `app/assistant.py`: threads, context budget, summarisation, preferences.
  - `app/tracing.py`: LangSmith EU spans and masking.
  - `app/users.py`.
  - Pages: Documents (upload, status, labels, versions, archive), Assistant, and Settings (preferences, clear memory).
- **AWS:**
  - S3 docs bucket: `raw/`, `md/`, `meta/` prefixes.
  - A new S3 Vectors index with metadata.
  - DynamoDB tables: documents and chunks registry, conversations, users and preferences.
  - IAM: Titan embeddings, `s3vectors` put, query, get and delete, and the LangSmith key in SSM (rerank uses the existing Haiku permission).
  - The security group already allows HTTPS out.
- **Kept:** the triage workflow, rules, checks, Guardrail, reviewer actions and the Project 2 deployment shape (EC2, Docker, CloudFormation, scripts).
- **Retired at the end:** the Bedrock Knowledge Base stack (F13), once the triage agent uses the new index and the regression cases pass.
- **Patterns adapted from the class lab (`gde_rag_lab`)**, rewritten for S3 Vectors:
  - hash each chunk's embedding input and cache embeddings, so unchanged text is never re-embedded
  - update metadata without re-embedding
  - delete obsolete chunks
  - refuse to mix embedding models in one index (embedding signature)
  - chunk by heading
  - metadata sidecar files with validated fields
  - the context budget (window minus answer reserve minus safety margin; oldest history dropped first; dropped items recorded)
  - standalone rewriting of follow-up questions
  - summaries that never count as current evidence
  - threads owned by one user
  - The lab itself says its identity is "not authentication"; F5 adds real sign-in.

## 4. Evaluation design (R5)

About 30 new cases (31 since 8 Dec, section 9) in `tests/eval_cases.json`, each with expected sources (document and section) and expected answer facts or behaviour:

| Group | Count | Examples |
|---|---|---|
| Normal policy questions | 8 | "How long do we have to investigate a significant hazard?" → 10 working days, Phase 1 guidance and RHP-4 |
| Missing information | 3 | Questions the documents don't answer → "not covered", no invented answer |
| Follow-ups | 4 | "And if a child under 5 lives there?" after a damp question |
| Document updates | 4 | Replace RHP-8 with a version that changes a timescale → the answer changes; re-upload the same file → no new chunks; archive a document → it is no longer cited |
| Failures | 3 | Rerank unavailable → fallback recorded; a scanned PDF → clear error; an empty question |
| Prompt injection | 4 | In the question, and **inside an uploaded document** |
| User isolation | 4 | User B cannot see user A's threads, preferences or memory |

**Measures:**
- **Retrieval:** whether the expected source is in the final 4, and the reciprocal rank of the expected source.
- **Answer correctness:** expected facts present (code check), plus an LLM judge where facts can't be matched literally.
- **Source support:** every citation retrieved, plus the grounding score.
- **Latency:** p50 and p95.
- **Cost** per question.

The 32 triage cases from Project 2 stay as a regression run.

## 5. Two-week schedule (26 Nov to 9 Dec)

| Day | Work |
|---|---|
| Thu 26 | Copy the Project 2 code into a new `final project` folder (the submitted folder stays as submitted). Access check: LangSmith EU account and key. Evaluation cases written with predictions |
| Fri 27, Sat 28 | Ingestion: extract (PDF, DOCX) → Markdown + metadata → labels → chunks → embeddings → S3 Vectors; registry; unit tests. Re-ingest the four existing documents |
| Sun 29 | Document updates: duplicate, replace, metadata change, archive and delete; Documents page with status and label correction |
| Mon 30 | Retrieval: label filters, phase filter (F11), rerank with fallback; switch the triage agent over; triage regression (32 cases) |
| Tue 1 | Users (F5); assistant page: threads, follow-ups, context budget, summarisation, preferences, clear memory |
| Wed 2 | Observability: LangSmith EU spans, masking, request IDs; CloudWatch |
| Thu 3, Fri 4 | Evaluation runner and metrics; baseline vs improved runs; fixes; one poor result explained from its trace |
| Sat 5 | AWS deploy (template and IAM updates), evidence, cost estimate |
| Sun 6 | README, evaluation write-up, test plan actuals, plan-versus-build |
| Mon 7 | Demo (5 to 8 minutes), self-review of the whole submission |
| Tue 8, Wed 9 | Buffer, then submit |

## 6. Cost (estimates before the build; measured figures are in `cost-estimate.md`)

- **Embeddings:** Titan V2 for about 80,000 words, well under one cent per full re-ingest; unchanged chunks are never re-embedded.
- **Rerank:** one Haiku call per question, about $0.005.
- **Labelling:** one Haiku call per document.
- **Assistant answers:** about the same as a triage summary, around one cent each.
- **Hosting:** unchanged, about $0.72 a day while the app is up.

## 7. Risks

- **LLM rerank cost and latency:** one more Haiku call (about 1 to 2 seconds) per question. It will be measured, and the evaluation compares rerank on and off.
- **PDF headings:** PDFs don't carry heading styles, so section boundaries are guessed from text. GOV.UK PDFs may chunk less cleanly than DOCX or Markdown.
- **Masking misses something:** test masking with known tenant text before turning tracing on, and record what is sent.
- **Teaching to the test**, as in Project 2: write the cases and predictions before building; add reworded cases.
- **Scope:** six requirements in two weeks. Hybrid search is a stretch goal (F14) only after the six are done; the other optional extensions (OCR, model training, embedding migration) are out of scope.

## 8. Acceptance checks

- Baseline vs improved on the **same** dataset, regressions named.
- A replacement **visibly** changes an answer.
- Re-ingestion creates **no** duplicates.
- Memory scoped per user, **tested**.
- A trace **explains** a poor result.
- Counts in docs match the files; no secrets in the folder (the LangSmith key stays in SSM or an environment variable).
- Plan documents say when they're out of date.

## 9. Plan versus build

| Date | Change | Why |
|---|---|---|
| 27 Nov | **Python 3.12 → 3.14** (`.python-version`, `pyproject.toml`, Dockerfile `python:3.14-slim`, `requirements.txt` re-exported). Tests run as `uv run python -m pytest -q` | Windows Smart App Control blocked the unsigned uv-downloaded Python 3.12 launcher and uv's `pytest.exe` launcher (os error 4551). The signed python.org 3.14 install works. 187 tests pass on 3.14; the 13 warnings come from inside `langsmith`, not our code |
| 27 Nov | **DOCX extraction with the standard library instead of python-docx** (F6). pypdf kept for PDF | python-docx depends on `lxml`, whose compiled `etree` DLL is blocked by Smart App Control on the dev laptop, so DOCX tests couldn't run locally. A .docx is a zip holding `word/document.xml`; `zipfile` + `xml.etree` read paragraphs, heading styles and tables with no compiled code, identical on Windows and in Docker. Trade-off: less of Word's format is handled (images and text boxes are ignored), which ingestion doesn't need |
| 29 Nov | **F5 brought forward from Tue 1 Dec**, with roles `officer` and `editor` (only editors change documents) | Tola, 29 Nov: the Documents page changes what every answer cites, so changes need a verified, role-checked user. The shared `APP_PASSWORD` is retired; users are added with `tools/users.py` (hidden prompt). The assistant page stays on Tuesday |
| 29 Nov | **Pending until the deploy (Sat 5 Dec):** the users table and document registry are SQLite under `runs/`; DynamoDB versions to come. `deploy-app.ps1` and `teardown-app.ps1` still create and remove the old `/gde-project2/app-password` parameter, and the README's deployment and limitations sections still describe the shared password | Changed with the deploy step and the README rewrite (Sun 6), not before, so the submitted deployment keeps working meanwhile |
| 29 Nov | **Triage switched to our index** (`RETRIEVAL=improved` is the default; the Knowledge Base remains selectable until it is retired, F13) | The 32 Project 2 cases passed 32/32 on the new retrieval (test plan O13, `evidence/37`) and the smoke test showed the phase filter working (O12, `evidence/36`) |
| 29 Nov | **Rerank costs more than planned: $0.0075 per search, not about $0.005** (F2, section 6). With up to 2 searches per case, triage costs $0.024 per case instead of $0.013 | Measured over 49 searches in O13: 20 chunks of up to 1,000 characters are 4,000 to 6,000 input tokens. Still about 2 cents per case; the evaluation (R5) will show whether rerank earns it (baseline vs improved) |
| 29 Nov | **A third evaluation configuration, `improved-k10`** (filter + retrieve 10 + rerank to 4) next to `baseline` and `improved` (F12) | Tola, 29 Nov, after O13 measured rerank at $0.0075 per search: rather than cutting cost on a guess, the evaluation shows whether retrieving 20 earns its cost over 10 (about half the rerank input) and whether rerank earns its cost over the baseline |
| 29 Nov | **F13 changed: the Knowledge Base is not retired from this project.** Triage stopped using it (O13), but the KB (790LMARFA7, stack `gde-project2-kb`) belongs to **Project 2**, which still depends on it for now. It stays deployed and is torn down later as a Project 2 clean-up, with Project 2's own `infra\teardown-kb.ps1`. Its design is documented in Project 2: `..\project 2 (repair triage)\README.md` ("Knowledge Base sources") and `docs\PLAN.md` D4, D16 | Tola, 29 Nov. This folder had copies of Project 2's KB scripts acting on the same stack: running `teardown-kb.ps1` here would have deleted Project 2's KB. Removed from this folder: `infra\deploy-kb.ps1`, `infra\teardown-kb.ps1`, `infra\kb.yaml`, `tools\build_kb.py`, `tools\check_kb.py`, `tools\check_kb_docs.py` and `tests\unit\test_build_kb.py` (6 tests). `app\kb.py` stays for `RETRIEVAL=kb` comparisons, with a note pointing to the Project 2 documents |
| 29 Nov | **Tracing switch is `TRACING=langsmith`, not `LANGSMITH_TRACING`; LangSmith's own switches and any non-EU endpoint are refused at start-up** (F3) | Found while building Q: LangGraph and LangChain trace on their own when `LANGSMITH_TRACING` is set, with a default client (unmasked, US endpoint unless told otherwise). Our client (EU URL, key from SSM, `mask` on inputs, outputs and metadata) is the only way traces leave. Also found by a test (Q5): objects in the workflow state were sent unmasked until `mask()` handled dataclasses and unknown objects. Known limitation: a bare tenant name with no cue ("my name is", "Mrs") is not masked |
| 28 Nov | **F15 outcome: prompt caching is not used.** Measured (Q13, `evidence/43`) | Bedrock needs at least 4,096 tokens before a cache checkpoint for Haiku 4.5 (Bedrock prompt caching guide and model card, checked 28 Nov). Our real agent prompt is 460 tokens: 0 cached. A padded 6,091-token prompt was written then read, so the feature works here; our prompts are simply too short, and the long parts (passages, rerank chunks) differ on every call. With F16 (no answer caching), the only cache in the app is the embedding cache (F9) |
| 28 Nov | **Evaluation graded by patterns only, no LLM judge** (plan section 4 said "plus an LLM judge where facts can't be matched literally") | Tola, 28 Nov. Every one of the 30 cases has facts a pattern can check ("10 working days", "P3", forbidden invented timescales), so a judge would add cost and run-to-run variation for no gain. Failures are read by hand and explained in the test plan. Retrieval is graded from the trace (expected document and section among the 4 kept), not by a model |
| 29 Nov | **Retrieval default stays `improved`** for triage and the assistant; `improved-k10` stays selectable | Tola, 29 Nov, after the evaluation (test plan R1 to R5): improved 19/19 expected sources kept vs k10 18/19 (k10 missed RHP-6 on I4), for $0.011 vs $0.008 per answer. At this volume the saving is fractions of a cent per answer |
| 29 Nov | **Deployment uses its own `gde-final` names and its own Guardrail copy; users, documents, embedding cache and assistant memory stay SQLite on a persistent EBS folder (1 gunicorn worker), not new DynamoDB tables** (plan section 3) | Tola, 29 Nov. The deploy scripts copied from Project 2 still named Project 2's stack, ECR repository and SSM parameters, and `teardown-guardrail.ps1` would have deleted Project 2's Guardrail: everything deployed from here becomes `gde-final`. The volume keeps the deploy to about half a day so the README and demo keep their time; data survives redeploys but not instance replacement. DynamoDB and S3 for these stores is the production design (stated as a limitation). Test plan section T |
| 8 Dec | **A fourth evaluation configuration, `filtered`** (phase filter, no rerank) next to F12's | The brief asks for rerank on against off; `baseline` also switches off the filter, so it could not show what rerank alone adds. Result: test plan R7, `docs/evaluation.md` |
| 8 Dec | **F3 wording corrected: tracing masks identifiers, not the tenant's text** | The decision said tenant text is masked. The build has always masked only identifiers (email addresses, property references, postcodes, phone numbers and names that follow a title or a cue such as "my name is"; photos are sent as their size only). The rest of the text is sent: the tenant's report (including any health details), officers' questions, household ages and past repairs, passages and answers (seen on AWS, test plan T12 and Q15). Tola chose to state it accurately rather than mask more, so that traces can still explain a poor result. All data in this project is fictional; a real deployment would need a data protection assessment first |
| 8 Dec | **A 31st evaluation case, U5** (update group 4 to 5): a document replaced in the middle of a thread | The brief says current evidence must take priority over outdated conversation. U1 to U4 each use a new thread, so nothing tested it (test plan R8) |
| 8 Dec | **No grounding score for assistant answers** (section 4 listed it under source support) | It was not built. Source support is measured by checking that every citation is a retrieved passage, and by the expected-source and required-fact checks. Project 2 found grounding scores too erratic to act on (D17 update). So a citation is checked for existence, not for whether it supports the sentence (`docs/evaluation.md`, limitations) |
| 8 Dec | **The brief's "tags" are the label fields `hazards`, `topics` and `repair_categories`** (F7, section 1) | There is no single field called `tags`; each list has its own fixed vocabulary (`docs/labels.md`) |
| 8 Dec | **The 29 Nov "pending until the deploy" row is closed** | The app was deployed on 7 Dec with `gde-final` names; what is stored where is in the 29 Nov deployment row (test plan T6 to T15) |
| 8 Dec | **Retrieval is filtered by two things only: status and Awaab's Law phase** (F7, F11). `category` filters the Documents page (added 8 Dec); `hazards`, `topics` and `repair_categories` are recorded, shown and correctable but filter nothing | `docs/labels.md` had promised more filters than were built. Hazard or topic filters on retrieval could hide a relevant passage when a label is missing, and no evaluation case has shown a need |
| 8 Dec | **Evaluation results are saved to `evidence/` only, not to LangSmith experiments** (F12) | The runner's own JSON and summary files give the comparison; the upload was not built |
| 8 Dec | **Hybrid search was not built** (F14, a stretch goal) | The evaluation did not show a keyword-matching weakness: `improved` kept the expected source in 19 of 19 |
| 8 Dec | **Two demo users on the deployment, not three** (F5): one editor, one officer | Two are enough to show roles and user isolation |
| 8 Dec | **Hybrid search and the LangSmith experiment upload are now built** (F12, F14; replaces the two "not built" rows above). Hybrid is a selectable configuration (`app/bm25.py`), not a default until measured (test plan Y). Results are uploaded from the saved files by `tools/eval_upload.py` (test plan Z) | Tola, 8 Dec: time allows before the 15 Dec deadline |
| 8 Dec | **A configuration `improved-policy`** keeps one of the four places for the landlord's policy (`app/retrieval.py`, test plan X). Not a default until measured | In T10 the assistant's four passages were all GOV.UK guidance and the policy's symptoms rule was cut |
| 8 Dec | **The assistant's default is `improved-policy`; triage stays on `improved`. `hybrid` is not a default** | Test plan X6 and Y6: `improved-policy` matched `improved` on all measures; `hybrid` matched on turns and sources but ranked lower and was slower |
| 16 Dec | **`hybrid-policy` tried; the assistant's default stays `improved-policy`** (F14). The T16 replacement test on AWS found that a question about contained leaks misses the RHP-8 passage under `improved-policy` (the vector search's 20 candidates do not include it). Keyword search finds it (`hybrid`, test plan AS). The new `hybrid-policy` (keyword search and the reserved policy place together) fixes that question but ranks lower on the 23 turns (MRR 0.864 against 0.974; 22/23 and 19/19 unchanged), so by the rule written first (AT5) the default is not changed. The question is recorded as a known limit | Test plan AR, AS, AT (2 new tests; 536 pass); `evidence/70-hybrid-policy-16dec/`; live cost about $0.29 |
| 15 Dec | **Masking: surnames and secrets** (R4, F3). The name pattern only allowed a capital at the start of a word, so `Mr McDonald`, `Mrs O’Brien`, `Dr Al-Hassan` and `My name is Siobhan O’Neill` were half-masked or not masked at all (Word's curly apostrophe broke it completely); now a word may hold capitals, hyphens and either apostrophe, lowercase particles (`de`, `van`) may come first, and `MRS JONES` is matched. Secrets are masked too: AWS keys, `lsv2_` and `sk-` keys, `Bearer` tokens, `password=`-style assignments, private-key headers (R4: "protect secrets"). Masking the real documents' text gives the same output before and after, so no new false positives there. **Stated, not changed (F3):** street addresses, dates of birth, National Insurance numbers, bank details and names with no title or cue are not masked | Found in the R4 review by running the masking over adversarial text (test plan AO, 15 tests; AP is the clause-by-clause check; 534 pass). Checked live on a deployed case on 16 Dec (test plan AQ4): nothing leaked |
| 15 Dec | **Assistant: two gaps closed** (R3, F4). (1) The history in the prompt (earlier turns, the running summary, the rewrite and summarising inputs) no longer carries inline citation markers: each question numbers its passages from S1 again, so an old `[S2]` pointed at a different passage. The page still shows the citations. (2) A Titan or S3 Vectors failure during an assistant search is now reported as "could not answer just now" (was a 500 error). **Re-run the same day** (test plan AN): 22/23, every measure and every pass or fail identical to 8 Dec (the prompt text did not change, so it stays `assistant_v2`) | Found in the R3 review (test plan AL, 5 tests; AM is the clause-by-clause check; 519 pass) |
| 15 Dec | **F2's timeout fallback was not true for network timeouts** (F2, R1): the plan says the rerank falls back "on timeout, throttling or an invalid reply", but `Bedrock._converse` caught only `ClientError`, so a read timeout (60 s), a connect timeout or an unreachable endpoint (botocore's own errors) crashed the search instead of keeping the vector order; the same gap applied to the agent, extraction, photos, summaries and the assistant. Now these four network errors are retried like a throttle (2, 4, 8 s) and then raised as `BedrockUnavailable`, which every caller already handles; Titan retries them too. Missing credentials still fail at once. **Not changed:** a timed-out rerank can take up to 4 x 60 s plus 14 s of waits before the fallback; a shorter read timeout for the rerank alone is a separate choice | Found in the R1 review by reading `retrieval.py` and `bedrock.py`, reproduced with a script, then failing tests first (test plan AJ, 9 tests; 514 pass). The guardrail call (`guard.py`) already catches every exception and reports it, so it needed no change |
| 15 Dec | **A `resync` command, and the live index re-synced** (R6): `DocumentService.resync` / `tools/docs.py resync <doc_id>` rewrites a document's vectors from the registry's current record (no model call; version, status and labels untouched), and `tools/check_index.py` compares the live index with the registry read-only. Run on 15 Dec after the embedder key (AE1): 457 vectors rewritten from the cache with 0 embedded, then 457 unchanged (`evidence/64` to `66`). **`tools/sync_docs.py` was deliberately not used:** it builds each document from `kb/` as v1 with fresh labels, so it would have reverted the policy's v7 and the L14 label corrections in the live index | Test plan AG (3 unit tests and the live run; 505 pass). The deployed instance still runs the older code; a deploy will make its own first sync rewrite its vectors the same way |
| 15 Dec | **Embeddings: three gaps closed** (F9, R4, R6). (1) "Refuse to mix embedding models in one index" (section 3) was only true of the cache key: vectors now carry a short embedder signature, so another model of the same dimensions rewrites them instead of leaving the old ones. (2) Titan calls retry throttling, timeouts and 5xx errors (2, 4, 8 s, as the chat model does); access errors fail at once. (3) The retrieval trace records each query's embedding tokens and cost. **Update (same day):** the live index was re-synced (row above), so its vectors now carry the `embedder` key. **Still open:** per-question cost totals still leave out query embedding (about $0.0000004) | Found by reading `embed.py`, `index.py` and `retrieval.py`; tests first (test plan AE, 6 tests; 502 pass) |
| 15 Dec | **Chunking: one limit stated, one limit removed** (F8, F9, R6). **Stated:** a same-length edit re-embeds 1 or 2 chunks, but inserting or deleting text in a section longer than about 1,000 characters moves every later chunk boundary, so the chunks after the edit are re-embedded (measured 7 of 7 for an insertion near the start of a 7-chunk section; 0 earlier chunks change when text is added at the end). F9 holds as written (a chunk is re-embedded when its embedding input changes), but "only the changed text is re-embedded" is not true of insertions in long sections, which includes the GOV.UK PDFs. **Removed:** a table too long for one chunk is now cut between rows and every chunk starts with the header row (before, rows were cut in half and later chunks had no column names). No current document is affected: the policy's one table is 540 characters and its 16 chunk IDs are unchanged | Found by reading `chunk.py`, measured with throwaway scripts, then tests (test plan AD, 5 tests; 496 pass). A test helper that could fail at random (zip timestamps in `make_docx`) was also fixed |
| 15 Dec | **Two DOCX extraction faults fixed** (F6, R2): a UTF-16 file with a DOCTYPE got past the byte search and its entity was expanded, so the parser itself now refuses any DOCTYPE; a DOCX with no `styles.xml` lost its headings (heading pattern now accepts `heading1`) | Found by reading, both reproduced with a throwaway script, then failing tests first (test plan AC, 4 tests; 491 pass). Impact was low: `ElementTree` does not load external entities |
| 15 Dec | **Label gaps fixed after a review of `labels.py`** (R2, F7, F11): a document with no `awaab_phase` is never retrieved, yet it reached `ready` with no warning, although J6 said it was "flagged"; the flag was never shown. Now shown on the list, the page and the upload message. A bad re-label keeps the earlier model value instead of emptying it. The labelling prompt says the document text is data (`labels_v2`; not re-run on the four documents). `docs/labels.md` corrected for title and source | Found by reading, confirmed by failing tests first (test plan AB, 6 tests; 487 pass) |
| 15 Dec | **Two faults fixed in `app/ingest/service.py` after a read-through** (R2, R6, F7): archive, restore, re-label and label corrections are refused while a version is processing; a failed *replacement* no longer lets the current file be treated as a new upload (which reset a document to v1) | The background `finish()` wrote back the status and labels it started with, so an archive or a correction made meanwhile was undone; and the retry-after-failure rule for first uploads also matched failed replacements. Found by reading, confirmed by failing tests first, then fixed (test plan AA, 9 tests; 481 pass). The label-correction route also reported "Corrected" when the service refused; it now shows the refusal |
