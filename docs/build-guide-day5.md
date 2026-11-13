# Build guide, Day 5: deploy to AWS

> **Build log, kept as written on 10 Nov.** It records how this part was built at the time, including steps later changed (for example the class account, before the build moved to the personal account on 8 Nov, D9). The current setup, run and deploy instructions are in the README; counts here (tests, cases) are as of that day.

One EC2 instance runs the app in Docker. Cases go to DynamoDB, photos to S3, logs to CloudWatch.
Everything is CloudFormation (`infra/app.yaml`) plus two scripts. Same account and region as the KB
and Guardrail (personal, eu-west-2).

## What gets created
| Resource | Why | Cost |
|---|---|---|
| EC2 t3.small, Amazon Linux 2023, 10 GB encrypted gp3 | Runs the container (gunicorn, 2 workers x 4 threads) | about $0.024/hour |
| Public IPv4 address | Reach the app from your browser | $0.005/hour |
| DynamoDB `cases` table, on-demand, GSI `status-index` | One item per case; the review queue queries open statuses; the decision is a conditional write (R3) | pennies |
| S3 uploads bucket: private, encrypted, TLS-only, photos deleted after 90 days | Tenant photos | pennies |
| ECR repository (scan on push) | The image | pennies |
| CloudWatch log group `/gde-project2/app`, 14 days | Container logs, one JSON line per case and decision | pennies |
| IAM role | The app may: invoke **this** model, retrieve from **this** KB, apply **this** Guardrail, use **this** table and bucket prefix, read `/gde-project2/*` parameters, pull **this** image, write **this** log group. Nothing else | free |
| Security group | In: port 80 from **your IP only**. Out: HTTPS (443) only. No SSH: Session Manager instead | free |
| SSM SecureStrings | Sign-in password and session key (the deploy script creates them; CloudFormation can't create SecureStrings) | free |

**About $0.70 a day while it exists** (check against the EC2 pricing page for eu-west-2 when you write the cost estimate). Tear down after the demo.

## One-off setup
```powershell
uv add --dev "moto[dynamodb,s3]"     # in-memory AWS fake for the DynamoStore tests
uv run pytest -q                     # expect 183 passed
```
Start **Docker Desktop**.

## Deploy
```powershell
.\infra\deploy-app.ps1 -AwsProfile personal
```
It runs the unit tests, finds your IP and the default VPC, builds and pushes the image, asks for a sign-in password the first time (10+ characters; stored as a SecureString), deploys the stack and waits until `/health` reports the new version. First deploy: about 8 to 12 minutes. A re-run deploys a new version to the same instance (restart through SSM Run Command).

If your IP changes (another network), re-run the script: it updates the security group.

## Check
1. Open the printed URL, sign in, submit N2 with the mould photo.
2. From another network (phone on mobile data): the page must **not** load.
3. CloudWatch -> Log groups -> `/gde-project2/app`: a `case_created` line with priority and cost.
4. DynamoDB -> `gde-project2-app-CasesTable-...` -> explore items: the case. S3 bucket -> `uploads/`: the photo.

## Tear down
```powershell
.\infra\teardown-app.ps1 -AwsProfile personal
```
Type `DELETE` to confirm. It empties the bucket, deletes the stack, the ECR repository and the app's SSM parameters, then lists what is still tagged `project=gde-project2` (expected: KB and Guardrail only). Save that output as evidence.

## Known limitations (for the write-up)
HTTP, not HTTPS (an ALB + ACM certificate, or CloudFront, would add it); one shared demo password, not per-user accounts (Cognito); one instance, no autoscaling; triage runs inside the web request (a queue + worker would be the production design); property records come from a seed file baked into the image.
