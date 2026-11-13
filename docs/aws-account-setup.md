# Personal AWS account: cost monitoring setup

Sets up cost alerts on an AWS account before anything billable is created. You can run it on any account (personal or class), and it is safe to re-run.

**What you get**
- A **$20/month cost budget** (`gde-monthly-cost`) that emails you when actual spend passes 50%, 80% and 100%, and when the *forecast* passes 100%.
- **Cost Anomaly Detection**: a per-service monitor, plus a daily email when an anomaly's impact reaches $5 or more.
- Everything sits in one CloudFormation stack, `gde-account-guardrails`, in `us-east-1`. Billing and Cost Explorer live there whichever region the app later runs in.

**What it is not:** a spending cap. AWS updates budget figures a few times a day, so an alert can arrive hours after the spend. The real protection is tearing resources down when you finish; these alerts catch whatever you forget.

Files: `infra/account-guardrails.yaml` (template), `infra/setup-account-guardrails.ps1` (deploy + verify).

---

## Part A: one-time console steps (sign in as the root user)

These can't be scripted, because they change who is allowed to do things.

1. **MFA on the root user.** Top-right account menu → *Security credentials* → *Multi-factor authentication*. Skip if it's already on.
   While you're there, check *Access keys*: the root user should have **none**. Delete any that exist.
2. **Let IAM identities see billing.** Account menu → *Account* → *IAM user and role access to Billing information* → *Edit* → tick *Activate IAM Access* → *Update*.
   Without this, the script fails with `AccessDenied` on the budget calls, even for an admin user.
3. **Turn on Cost Explorer.** Open *Billing and Cost Management* → *Cost Explorer* once. The first visit enables it. Data can take up to 24 hours to appear, and anomaly detection depends on it.
4. **Free Tier usage alerts (optional, free).** *Billing and Cost Management* → *Billing preferences* → *Alert preferences* → *Edit* → tick *Receive AWS Free Tier alerts*.

## Before anything: two accounts, no default

Your machine's existing credentials are the **class** account's, stored as the `default` profile. Any tool that isn't told otherwise uses `default` silently. That includes the AWS CLI, boto3, Docker with `~/.aws` mounted, and Claude Code. That is how the class demo ran in the class account without anyone choosing it.

The fix is to have **no default**: every account gets a name, and anything that forgets to pick one fails with `Unable to locate credentials` instead of quietly using the wrong account.

1. Note what `default` points at now:
   ```powershell
   aws sts get-caller-identity
   ```
   Write down the `Account` number. The class demo's deploy guide used `<CLASS_ACCOUNT_ID>`; if it matches, that's the class account.
2. Rename `default` to `class` in both files:
   ```powershell
   notepad $env:USERPROFILE\.aws\credentials   # change [default]          to [class]
   notepad $env:USERPROFILE\.aws\config        # change [default]          to [profile class]
   ```
   The config file uses `[profile class]`; the credentials file uses plain `[class]`.
3. Check:
   ```powershell
   aws sts get-caller-identity                    # should now FAIL: Unable to locate credentials
   aws sts get-caller-identity --profile class    # class account number
   ```
4. Pick the account per terminal window, at the start of each session:
   ```powershell
   $env:AWS_PROFILE = "class"        # or "personal"
   aws sts get-caller-identity       # always confirm before running anything
   ```
   `AWS_PROFILE` lasts only for that window, so a new window starts with no account again.
5. When Claude Code or any other assistant runs AWS commands for you, tell it the profile, and make sure it shows `get-caller-identity` before creating anything.

The project scripts take `-AwsProfile` and print the account number for confirmation before changing anything.

## Part B: CLI access for the personal account

Not needed until you move to the personal account; the class account comes first.

Skip this if `aws sts get-caller-identity --profile personal` already prints your personal account number.

Use the existing IAM user **`tola`** (already has admin rights). Never use the root user from the CLI.
1. Check which profiles already exist: `aws configure list-profiles`. If one already points at the personal account (check with `aws sts get-caller-identity --profile <name>`), use that name in Part C and skip the rest of this part.
2. Otherwise: *IAM* → *Users* → `tola` → *Security credentials* → *Access keys*. If an existing key has a "last used" date and you still have its secret, reuse it. If not, *Create access key* → *Command Line Interface (CLI)* → copy both values. A user can hold at most two keys; delete an old unused one first if needed.
3. In PowerShell:
   ```powershell
   aws configure --profile personal
   # Access key / secret: paste. Region: eu-west-2. Output: json
   aws sts get-caller-identity --profile personal
   ```
   Check that the `Account` number is your **personal** account, not the class one.

The key is stored only in `%USERPROFILE%\.aws\credentials`, never in the project folder.

## Part C: deploy the guardrails

From the `project 2` folder:

```powershell
.\infra\setup-account-guardrails.ps1 -AwsProfile personal -AlertEmail <your email>
```

The script:
1. Prints the account number and asks you to confirm. **Read it before typing `y`.**
2. Checks for an existing per-service anomaly monitor (AWS allows only one) and reuses it if there is one.
3. Deploys the stack. If the stack already exists, it updates it instead.
4. Reads the budget, its notifications and the anomaly subscription back from AWS and prints them.

If PowerShell refuses to run the script (`running scripts is disabled`), run this once in the same window:
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

Optional parameters: `-MonthlyLimitUsd 30`, `-AnomalyThresholdUsd 10`.

## Part D: check it worked

- The script's three tables show: limit 20 USD; notifications at 50/80/100 ACTUAL and 100 FORECASTED; one DAILY subscription to your email.
- Console: *Billing and Cost Management* → *Budgets* shows `gde-monthly-cost`. *Cost Anomaly Detection* shows the monitor and the `gde-anomaly-alerts` subscription.
- Budget alert emails come straight from AWS and need no confirmation click.

Save a screenshot of the Budgets page into `evidence/` for the project's cost section.

## Removing it

```powershell
aws cloudformation delete-stack --stack-name gde-account-guardrails --region us-east-1 --profile personal
```

Leave it in place after the project; the budget and alerts cost nothing to keep.

## If something fails

| Symptom | Cause / fix |
|---|---|
| `AccessDenied` on `budgets` or `ce` calls | Part A step 2 not done, or the profile's user lacks permissions |
| Stack fails on `ServiceAnomalyMonitor` with a limit error | A per-service monitor exists that the script didn't detect; pass its ARN as `ExistingAnomalyMonitorArn` (see `aws ce get-anomaly-monitors`) |
| `Unable to locate credentials` | Part B not done for that profile name |
| Budget shows `SpentThisMonth` empty | Normal on a fresh setup; figures appear after AWS's next billing refresh |
