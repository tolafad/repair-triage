# Cost estimate and cleanup

Final project. All prices in USD, region eu-west-2 (London), on demand.

| Price | Value | Checked |
|---|---|---|
| Claude Haiku 4.5, EU profile | $1.10 per million input tokens, $5.50 per million output | 8 Nov 2026, AWS Bedrock pricing page (`evidence/10-bedrock-pricing-2026-11-08.pdf`) |
| Titan Text Embeddings V2 | $0.02 per million tokens | 28 Nov 2026 |
| Guardrails | $0.15 per 1,000 content units, $0.10 per 1,000 grounding units | Project 2, November 2026 |
| EC2 t3.small, Linux | $0.0236 per hour | 8 Dec 2026, AWS Price List API (effective 1 Dec) |
| EBS gp3 | $0.0928 per GB-month | 8 Dec 2026, AWS Price List API |
| Public IPv4 address | $0.005 per hour | November 2026, not re-checked |
| LangSmith, Developer plan | $0 for 1 seat, up to 5,000 base traces a month (kept 14 days), then pay as you go | 8 Dec 2026, [langchain.com/pricing](https://www.langchain.com/pricing) (the page shows no date) |

Model and Guardrail costs below are **computed by the app from the usage AWS returns** for each call (`app/bedrock.py`, `app/guard.py`). They are not read from the bill.

## 1. Cost per triage report

From the full run on the final code (8 Dec, 34 cases, `evidence/59-full-run-extraction-v3/`, $0.85 in total).

| Report type | Cases | Measured cost |
|---|---|---|
| Rejected by validation (bad file, too large, unknown property) | 3 | **$0.0000** |
| Not a repair (stops after extraction) | 1 | $0.0031 |
| Full triage, no photo | 15 | $0.017 to $0.032, mean **$0.026** |
| Full triage, with a photo | 14 | $0.022 to $0.035, mean **$0.033** |

The other case is the injected model failure (E12), which costs $0.0001.

**About 3 cents per triaged report.** Where the money goes, over the whole run:

| Step | Share |
|---|---|
| Rerank | 48% |
| Agent (summary) | 31% |
| Extraction | 12% |
| Photo analysis | 6% |
| Guardrail | 3% |

**Rerank is the largest cost.** Each search sends 20 passages to Haiku to be scored. Project 2, with a Bedrock Knowledge Base and no rerank, averaged $0.013 a case; the same 32 cases on the new retrieval averaged $0.024 (`docs/evaluation.md`).

## 2. Cost per assistant answer

Mean over the same 23 turns for each retrieval configuration (`evidence/44-eval/assistant_v2/`).

| | baseline | filtered (no rerank) | improved (default) | improved-k10 |
|---|---|---|---|---|
| Cost per answer | $0.0032 | $0.0032 | **$0.0111** | $0.0077 |
| Turns passed | 17/23 | 21/23 | **22/23** | 21/23 |

The default costs 3.5 times `filtered` for one more correct answer in 23. Changing the `RETRIEVAL` setting is the first saving to make if volume made it matter. It has not been measured on the triage cases without rerank.

The two later configurations cost about the same as `improved`: `improved-policy`, the assistant's default, $0.0111 an answer, and `hybrid` $0.0109 (8 Dec).

## 3. Documents: labelling and embedding

| Action | Measured cost |
|---|---|
| Label the 4 documents with Haiku (28 Nov, `evidence/29-labels-first-run.json`) | about $0.019 |
| Embed all 457 chunks, 85,626 tokens (`evidence/30-sync-first-run.json`) | $0.0017 |
| Sync again with nothing changed (`evidence/31-sync-second-run.json`) | $0 embedded: 0 chunks |
| Replace the policy with a version that changes one timescale | only the 3 changed chunks embedded |

Unchanged text is never embedded twice (F9).

**Prompt caching (F15) saves nothing here:** Haiku 4.5 needs at least 4,096 tokens before a cache checkpoint, and our system prompts are about 250 to 450 tokens (test plan Q13, `evidence/43-prompt-cache.json`). There is no answer caching (F16).

## 4. Hosting: cost per day while deployed

| Resource | Per day |
|---|---|
| EC2 t3.small | $0.57 |
| Public IPv4 address | $0.12 |
| EBS 10 GB gp3, encrypted | $0.03 |
| DynamoDB on demand, S3, ECR, CloudWatch Logs, SSM | under $0.01 at demo volume (estimate) |
| **Total while the app is up** | **about $0.72 a day (about $22 for 30 days)** |

The final project's app was up for under 4 hours (7 to 8 Dec), about $0.11 of hosting by this rate.

**Kept after teardown:** the S3 Vectors index (457 vectors) and the Guardrail, which is billed per use. Their idle cost is negligible at this size (estimate).

## 5. Monthly scenarios

Assumptions, not measurements: the server runs all month; a report costs $0.029 (the mean of the 29 full triages above); an officer asks 20 assistant questions a day at $0.011. The test cases are not a sample of real reports.

| Scenario | Reports a month | Hosting | Triage | Assistant (600 questions) | Total |
|---|---|---|---|---|---|
| Pilot at Riverside Homes (30 reports a day) | 900 | $22 | $26 | $7 | **about $55** |
| Full use (4,200 homes, about 3 reports each a year) | 1,050 | $22 | $30 | $7 | **about $59** |

**LangSmith:** one trace per report or question, about 1,500 to 1,650 a month here, within the 5,000 included. A team would need more seats (Plus: $39 a seat a month).

Model cost grows with volume; hosting does not until one instance is no longer enough.

## 6. Traps avoided

- **OpenSearch Serverless** as the vector store carries a standing cost even when idle. **S3 Vectors** does not need a running service.
- **A stopped instance still costs money** (disk and any reserved address), so the app is deleted, not stopped, when not in use. This also deletes the users, documents and assistant memory held on its disk.
- **Leftover images and buckets:** the teardown deletes the ECR repository and empties the uploads bucket before deleting the stack.

## 7. Cleanup

```powershell
.\infra\teardown-app.ps1       -AwsProfile personal   # EC2, table, uploads bucket, role, security group, logs, ECR repository, app parameters
.\infra\teardown-guardrail.ps1 -AwsProfile personal   # Guardrail and its SSM parameters
.\infra\teardown-vectors.ps1   -AwsProfile personal   # S3 Vectors bucket and index
```

The app was torn down on 8 Dec (test plan T14); only the vectors and Guardrail stacks remain. Project 2's Knowledge Base is not managed from this repository.

The account-level budget and anomaly alerts (`infra/account-guardrails.yaml`) are deliberately kept: they protect the account, not this project.
