# Build guide: Day 3a — Knowledge Base on S3 Vectors

> **Build log, kept as written on 8 Nov.** It records how this part was built at the time, including steps later changed (for example the class account, before the build moved to the personal account on 8 Nov, D9). The current setup, run and deploy instructions are in the README; counts here (tests, cases) are as of that day.

**Goal:** the four policy documents in a Bedrock Knowledge Base in the class account (eu-west-2), and a `search_policy` function that returns numbered, sourced passages. Proven by numbers, not by a console saying "complete".

Built from one CloudFormation template (decision D11), so the same command rebuilds it in the personal account if the class account is wiped.

## Files (already in your folder)

| File | What it does |
|---|---|
| `infra/kb.yaml` | S3 bucket for `kb/` documents → Bedrock Knowledge Base (Titan Text Embeddings V2, 1,024 dimensions) → S3 Vectors index. KB role with least privilege. KB ID published to SSM `/gde-project2/kb-id` |
| `infra/deploy-kb.ps1` | Confirm account → check documents have text → deploy stack → upload `kb/` → ingest → **fail unless all documents were indexed** → retrieval smoke test |
| `infra/teardown-kb.ps1` | Empty the bucket → delete the stack → list anything still tagged `project=gde-project2` |
| `app/kb.py` | `PolicySearch.search(query)` → passages with case IDs (S1, S2…), friendly source name, PDF page, score, text |
| `tools/check_kb.py` | One question per document; passes only if that document comes back |
| `tests/unit/test_kb.py` | 4 tests with a fake Bedrock |

## Decision D16: chunking and retrieval settings

**Fixed-size chunks of 200 tokens, 20% overlap; top 4 passages per search.**

From practical exercise 8: small chunks lost names and context ("false not found"), large chunks diluted the match; k = 3–4 worked best. 200 tokens is roughly 800 characters: about one policy section (each RHP section is 300–900 characters) or two to three paragraphs of the GOV.UK guidance. 20% overlap keeps a sentence that straddles a boundary in both chunks. These are parameters in `kb.yaml`, so they can be changed and re-measured.

## Steps

### 1. Pre-checks (class account, 2 min)

```powershell
cd "<PROJECT_DIR>"
$env:AWS_PROFILE = "class"

# Titan Text Embeddings V2 offered in London?
aws bedrock list-foundation-models --region eu-west-2 --by-provider amazon --query "modelSummaries[?contains(modelId,'titan-embed-text-v2')].modelId" --output text

# S3 Vectors reachable in London? (an empty list is fine; an error is not)
aws s3vectors list-vector-buckets --region eu-west-2
```

### 2. Deploy (about 5 minutes)

```powershell
uv run pytest -q                       # expect 104 passed
.\infra\deploy-kb.ps1 -AwsProfile class
```

What to expect:
- `OK` for all four documents (text check)
- `Successfully created/updated stack - gde-project2-kb`
- the upload of 4 files
- `status: IN_PROGRESS` a few times, then `COMPLETE`
- `Scanned 4 · new 4 · … · failed 0`
- **4/4 retrieval checks passed**, each with the top passages, scores and sources

Screenshot the end of the output → `evidence\12-kb-deployed.png`.

### 3. If something fails

| Symptom | Likely cause |
|---|---|
| `AccessDenied` creating the role, the KB or S3 Vectors | The class IAM user lacks that permission: paste the message |
| KB creation fails mentioning the embedding model | Titan V2 not enabled for the account in eu-west-2 (step 1) |
| `Ingestion did not index all 4 documents` | The script prints Bedrock's failure reasons: paste them |
| A retrieval check FAILs | Not a deployment fault: the passages are printed, and we tune D16 or the question |

## Cost

Embedding about 75,000 tokens of documents with Titan V2: well under 1p. S3 Vectors storage and queries at this size: pennies per month. Nothing runs when idle. Remove with `.\infra\teardown-kb.ps1 -AwsProfile class`.

## Next (3b)

The LangGraph workflow: the agent uses `search_policy` and `get_property_history` to write the reviewer summary with citations (S1, S2…), and output checks confirm every citation was retrieved and every date matches the computed deadline.
