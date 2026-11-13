# Cost estimate and cleanup

All prices USD, region eu-west-2 (London), on-demand, checked November 2026. Model prices from the AWS Bedrock pricing page saved 8 Nov (`evidence/10-bedrock-pricing-2026-11-08.pdf`); EC2 price from a third-party price listing (doit.com, t3.small eu-west-2: $0.0236/hour), to be confirmed in the AWS Pricing Calculator for a real budget.

## 1. Cost per report: measured, not estimated

From full run 2 (9 Nov, 26 cases, every feature on; `evidence/18-full-run-2.txt`). The app computes each call's cost from the token counts Bedrock returns (`app/bedrock.py`), at $1.10 per million input tokens and $5.50 per million output tokens for Haiku 4.5 on the EU profile.

| Report type | Model calls | Measured cost |
|---|---|---|
| Rejected by validation (bad file, too large, unknown property) | 0 | **$0.0000** |
| Not a repair (stops after extraction) | 1 | $0.0033 |
| Full triage, no photo | 3 to 4 | $0.010 to $0.014, mean **$0.0125** (11 cases) |
| Full triage, one photo | 4 to 5 | $0.016 to $0.019, mean **$0.0170** (10 cases) |
| Guardrail checks included in the above | 2 per case | about $0.0009 per case |

**About 1.5 cents per triaged report.** The agent is the largest share (two calls, about $0.007 to $0.010); each photo adds about $0.004. The planning estimate was $0.03, so the measured cost is half of it; the cap of three Knowledge Base searches (added after N5 cost $0.031 with six) keeps the agent bounded.

## 2. Hosting: cost per day while deployed

| Resource | Price | Per day |
|---|---|---|
| EC2 t3.small (on-demand, Linux) | $0.0236/hour | $0.57 |
| Public IPv4 address | $0.005/hour | $0.12 |
| EBS 10 GB gp3, encrypted | about $0.09/GB-month | $0.03 |
| DynamoDB on-demand, S3, ECR (one ~250 MB image), CloudWatch Logs, SSM | per request / per GB | under $0.01 at demo volume |
| **Total while the app is up** | | **about $0.72/day (about $22 for 30 days)** |

The app stack was up from 10 Nov 23:30 to 11 Nov 23:50, about one day.

**Kept after teardown, no meaningful idle cost:** the Knowledge Base (S3 Vectors storage for a few hundred vectors, S3 documents of about 3 MB), the Guardrail (billed per use only), and the SSM parameters for their IDs. Re-ingesting the Knowledge Base embeds about 75,000 words with Titan Text Embeddings V2: well under one cent.

## 3. Scenarios

| Scenario | Assumption | Per month |
|---|---|---|
| **Course build and demo** (this project) | One day hosted; about 150 test triages across the week | about $0.75 hosting + about $2 model = **under $3** for this project's AWS resources |
| **Pilot at Riverside Homes** | App up 24/7; 30 reports a day (900 a month) at $0.015 | $22 hosting + $14 model = **about $36** |
| **Full use** | 4,200 homes at about 3 repair reports per home per year: about 1,050 a month | $22 hosting + $16 model = **about $38** |

Model cost grows with volume; hosting does not until one instance is no longer enough. At these volumes the dominant cost is the always-on server, so a production version would look at stopping it out of hours or moving to a scale-to-zero service.

**Check against the bill:** Billing and Cost Management, then Cost Explorer, filtered by service (Bedrock, EC2) for 5 to 12 Nov. The personal account has a $20 monthly budget with alerts at 50, 80 and 100% and a daily anomaly alert at $5 (`docs/aws-account-setup.md`, `evidence/01`).

## 4. Traps avoided

- **OpenSearch Serverless** as the vector store costs about $350 a month even when idle. The Knowledge Base uses **S3 Vectors** instead (`infra/kb.yaml`).
- **Elastic IP or stopped instance:** a public IPv4 address is charged even while the instance is stopped, so the app is **deleted**, not stopped, when not in use.
- **Leftover images and buckets:** the teardown deletes the ECR repository and empties the uploads bucket before deleting the stack.

## 5. Cleanup

```powershell
.\infra\teardown-app.ps1       -AwsProfile personal   # EC2, table, uploads bucket, role, security group, logs, ECR repo, app secrets
.\infra\teardown-guardrail.ps1 -AwsProfile personal   # Guardrail and its SSM parameters
.\infra\teardown-kb.ps1        -AwsProfile personal   # Knowledge Base, S3 Vectors, docs bucket
```

The app was torn down on 11 Nov after the demo. The script's own check listed what was still tagged `project=gde-project2`: only the Knowledge Base and Guardrail stacks and their parts, as intended, plus the terminated instance, which AWS keeps listing for about an hour (confirmed `terminated`). `evidence/27-teardown.png`.

The account-level budget and anomaly alerts (`infra/account-guardrails.yaml`) are deliberately kept: they protect the account, not this project.
