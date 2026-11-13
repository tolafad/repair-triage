<#
.SYNOPSIS
  Deploys the account cost guardrails (budget + anomaly detection) to one AWS account.

.EXAMPLE
  .\infra\setup-account-guardrails.ps1 -AwsProfile personal -AlertEmail you@example.com
  .\infra\setup-account-guardrails.ps1 -AwsProfile class -AlertEmail you@example.com -MonthlyLimitUsd 50

.NOTES
  Safe to re-run: CloudFormation updates the existing stack instead of creating a second one.
  Remove everything with:
    aws cloudformation delete-stack --stack-name gde-account-guardrails --region us-east-1 --profile <aws-profile>
#>
param(
    [Parameter(Mandatory = $true)] [string] $AwsProfile,   # not "$Profile": that name is a PowerShell automatic variable
    [Parameter(Mandatory = $true)] [string] $AlertEmail,
    [int] $MonthlyLimitUsd = 20,
    [int] $AnomalyThresholdUsd = 5
)

$ErrorActionPreference = "Stop"
$Region    = "us-east-1"   # Billing / Cost Explorer are homed here regardless of where the app runs
$StackName = "gde-account-guardrails"
$Template  = Join-Path $PSScriptRoot "account-guardrails.yaml"

# Runs the AWS CLI and returns its output as one string. stderr is not redirected:
# in Windows PowerShell 5.1 redirecting a native command's stderr under "Stop" turns
# harmless warnings into terminating errors. Failure is detected from the exit code.
function Invoke-Aws {
    $out = & aws @args
    if ($LASTEXITCODE -ne 0) { throw "aws $($args -join ' ') failed (exit $LASTEXITCODE)" }
    return ($out -join "`n")   # 5.1's ConvertFrom-Json needs one string, not an array of lines
}

# 1. Confirm which account we are about to change. Stop if it's not the one you meant.
$identity = Invoke-Aws sts get-caller-identity --profile $AwsProfile --output json | ConvertFrom-Json
Write-Host "Account : $($identity.Account)"
Write-Host "Caller  : $($identity.Arn)"
$answer = Read-Host "Deploy cost guardrails to this account? (y/n)"
if ($answer -ne "y") { Write-Host "Cancelled."; exit 0 }

# 2. AWS allows only one per-service anomaly monitor. Reuse it if one already exists
#    (outside this stack), otherwise let the template create it.
$existingArn = ""
$monitors = Invoke-Aws ce get-anomaly-monitors --region $Region --profile $AwsProfile --output json | ConvertFrom-Json
# On a re-run, the monitor this stack created must not count as "existing".
# This call fails harmlessly on the first run (no stack yet), so its error output is hidden.
$ourStackMonitor = $null
$ErrorActionPreference = "Continue"
$probe = & aws cloudformation describe-stack-resource --stack-name $StackName `
    --logical-resource-id ServiceAnomalyMonitor --region $Region --profile $AwsProfile --output json 2>$null
$probeOk = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = "Stop"
if ($probeOk) {
    $ourStackMonitor = (($probe -join "`n") | ConvertFrom-Json).StackResourceDetail.PhysicalResourceId
}

$serviceMonitor = $monitors.AnomalyMonitors |
    Where-Object { $_.MonitorType -eq "DIMENSIONAL" -and $_.MonitorDimension -eq "SERVICE" -and $_.MonitorArn -ne $ourStackMonitor } |
    Select-Object -First 1
if ($serviceMonitor) {
    $existingArn = $serviceMonitor.MonitorArn
    Write-Host "Reusing existing service anomaly monitor: $($serviceMonitor.MonitorName)"
}

# 3. Deploy (creates the stack, or updates it if it already exists).
Invoke-Aws cloudformation deploy `
    --stack-name $StackName `
    --template-file $Template `
    --region $Region --profile $AwsProfile `
    --no-fail-on-empty-changeset `
    --tags project=gde-course `
    --parameter-overrides `
        "AlertEmail=$AlertEmail" `
        "MonthlyLimitUsd=$MonthlyLimitUsd" `
        "AnomalyThresholdUsd=$AnomalyThresholdUsd" `
        "ExistingAnomalyMonitorArn=$existingArn" | Out-Host

# 4. Verify by reading back what AWS actually holds, not what we asked for.
Write-Host "`n--- Budget ---"
Invoke-Aws budgets describe-budget --account-id $identity.Account --budget-name gde-monthly-cost `
    --region $Region --profile $AwsProfile `
    --query "Budget.{Name:BudgetName,Limit:BudgetLimit.Amount,Unit:BudgetLimit.Unit,SpentThisMonth:CalculatedSpend.ActualSpend.Amount}" `
    --output table | Out-Host

Write-Host "--- Budget notifications ---"
Invoke-Aws budgets describe-notifications-for-budget --account-id $identity.Account --budget-name gde-monthly-cost `
    --region $Region --profile $AwsProfile `
    --query "Notifications[].{Type:NotificationType,Over:Threshold}" --output table | Out-Host

Write-Host "--- Anomaly subscriptions ---"
Invoke-Aws ce get-anomaly-subscriptions --region $Region --profile $AwsProfile `
    --query "AnomalySubscriptions[].{Name:SubscriptionName,Frequency:Frequency,Email:Subscribers[0].Address}" `
    --output table | Out-Host

Write-Host "Done. Alerts go to $AlertEmail."
