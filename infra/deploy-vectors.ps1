<#
.SYNOPSIS
  Creates (or updates) the S3 Vectors bucket and index for our own ingestion pipeline.

.EXAMPLE
  .\infra\deploy-vectors.ps1 -AwsProfile personal

.NOTES
  Steps: confirm account -> deploy stack -> show the index settings.
  Safe to re-run: the stack updates in place. Filterable/non-filterable metadata keys can't
  change on an existing index; changing them means teardown and redeploy (and re-sync).
  Remove everything with .\infra\teardown-vectors.ps1 -AwsProfile <profile>.
#>
param(
    [Parameter(Mandatory = $true)] [string] $AwsProfile,
    [string] $Region = "eu-west-2",
    [string] $StackName = "gde-final-vectors"
)

$ErrorActionPreference = "Stop"

function Invoke-Aws {
    $out = & aws @args
    if ($LASTEXITCODE -ne 0) { throw "aws $($args -join ' ') failed (exit $LASTEXITCODE)" }
    return ($out -join "`n")
}

# 1. Which account?
$identity = Invoke-Aws sts get-caller-identity --profile $AwsProfile --output json | ConvertFrom-Json
Write-Host "Account : $($identity.Account)  ($AwsProfile, $Region)"
if ((Read-Host "Deploy the vector index to this account? (y/n)") -ne "y") { Write-Host "Cancelled."; exit 0 }

# 2. Stack.
Write-Host "`nDeploying stack $StackName ..."
Invoke-Aws cloudformation deploy --stack-name $StackName --template-file (Join-Path $PSScriptRoot "vectors.yaml") `
    --no-fail-on-empty-changeset --tags project=gde-final `
    --region $Region --profile $AwsProfile | Out-Host

$outputs = @{}
(Invoke-Aws cloudformation describe-stacks --stack-name $StackName --region $Region --profile $AwsProfile `
    --query "Stacks[0].Outputs" --output json | ConvertFrom-Json) | ForEach-Object { $outputs[$_.OutputKey] = $_.OutputValue }
$bucket = $outputs["VectorBucketName"]; $index = $outputs["IndexName"]

# 3. Show what was created, so the settings can be checked against app/ingest/index.py.
Write-Host "`nIndex settings:"
Invoke-Aws s3vectors get-index --vector-bucket-name $bucket --index-name $index `
    --region $Region --profile $AwsProfile --output json | Out-Host

Write-Host "`nVector index ready: bucket $bucket, index $index (also in SSM /gde-final/vector-bucket and /gde-final/vector-index)."
