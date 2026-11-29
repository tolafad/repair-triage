<#
.SYNOPSIS
  Removes everything the app stack and deploy-app.ps1 created, and lists what is left.

.EXAMPLE
  .\infra\teardown-app.ps1 -AwsProfile personal

.NOTES
  Deletes: uploaded photos, the app stack (EC2 with its disk, so users, documents registry and
  assistant memory too; DynamoDB table with every case; bucket, role, security group, log
  group), the ECR repository and images, and the app's SSM parameters.
  Keeps: the vectors stack and this project's Guardrail (teardown-vectors.ps1,
  teardown-guardrail.ps1). Never touches Project 2's resources (gde-project2-*), which are
  removed from the Project 2 folder. Cases are deleted for good: export anything needed first.
#>
param(
    [Parameter(Mandatory = $true)] [string] $AwsProfile,
    [string] $Region = "eu-west-2",
    [string] $StackName = "gde-final-app",
    [string] $Repository = "gde-final-triage"
)

$ErrorActionPreference = "Stop"

function Invoke-Aws {
    $out = & aws @args
    if ($LASTEXITCODE -ne 0) { throw "aws $($args -join ' ') failed (exit $LASTEXITCODE)" }
    return ($out -join "`n")
}

# Windows PowerShell 5.1 turns a native command's redirected stderr into an error under
# "Stop" (found 8 Nov), so yes/no probes run with "Continue" and report only the exit code.
function Test-Native([scriptblock] $Command) {
    $old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try { & $Command *> $null; return ($LASTEXITCODE -eq 0) }
    finally { $ErrorActionPreference = $old }
}

$identity = Invoke-Aws sts get-caller-identity --profile $AwsProfile --output json | ConvertFrom-Json
Write-Host "Account : $($identity.Account)  ($AwsProfile, $Region)"
if ((Read-Host "Delete the app, every stored case and photo, and its image? (type DELETE)") -ne "DELETE") {
    Write-Host "Cancelled."; exit 0
}

# 1. The bucket must be empty before CloudFormation can delete it.
if (Test-Native { aws cloudformation describe-stacks --stack-name $StackName --region $Region --profile $AwsProfile }) {
    $bucket = Invoke-Aws cloudformation describe-stacks --stack-name $StackName --region $Region --profile $AwsProfile `
        --query "Stacks[0].Outputs[?OutputKey=='UploadsBucket'].OutputValue" --output text
    if ($bucket -and $bucket -ne "None") {
        Write-Host "Emptying s3://$bucket ..."
        Invoke-Aws s3 rm "s3://$bucket" --recursive --region $Region --profile $AwsProfile | Out-Host
    }
    Write-Host "Deleting stack $StackName (several minutes) ..."
    Invoke-Aws cloudformation delete-stack --stack-name $StackName --region $Region --profile $AwsProfile | Out-Null
    Invoke-Aws cloudformation wait stack-delete-complete --stack-name $StackName --region $Region --profile $AwsProfile | Out-Null
    Write-Host "Stack deleted."
}
else { Write-Host "Stack $StackName not found (already deleted)." }

# 2. Image repository and the parameters deploy-app.ps1 created.
if (Test-Native { aws ecr delete-repository --repository-name $Repository --force --region $Region --profile $AwsProfile }) { Write-Host "ECR repository $Repository deleted." }
foreach ($p in @("/gde-final/app-image", "/gde-final/flask-secret-key")) {
    if (Test-Native { aws ssm delete-parameter --name $p --region $Region --profile $AwsProfile }) { Write-Host "Deleted SSM parameter $p" }
}

# 3. Proof for the write-up: everything still tagged with the project.
Write-Host "`nResources still tagged project=gde-final in $Region (expected: the vectors and Guardrail stacks only):"
Invoke-Aws resourcegroupstaggingapi get-resources --tag-filters "Key=project,Values=gde-final" `
    --query "ResourceTagMappingList[].ResourceARN" --output text --region $Region --profile $AwsProfile |
    ForEach-Object { $_ -split "\s+" } | Where-Object { $_ } | ForEach-Object { Write-Host "  $_" }
