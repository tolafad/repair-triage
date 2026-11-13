<#
.SYNOPSIS
  Builds (or updates) the Knowledge Base in one account and proves it indexed every document.

.EXAMPLE
  .\infra\deploy-kb.ps1 -AwsProfile class
  .\infra\deploy-kb.ps1 -AwsProfile personal

.NOTES
  Steps: confirm account -> check documents have text -> deploy stack -> build and upload build\kb ->
  ingest -> fail unless every document is indexed -> retrieval smoke test.
  Safe to re-run: the stack updates in place and unchanged documents are skipped.
  Remove everything with .\infra\teardown-kb.ps1 -AwsProfile <profile>.
#>
param(
    [Parameter(Mandatory = $true)] [string] $AwsProfile,
    [string] $Region = "eu-west-2",
    [string] $StackName = "gde-project2-kb"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent

function Invoke-Aws {
    $out = & aws @args
    if ($LASTEXITCODE -ne 0) { throw "aws $($args -join ' ') failed (exit $LASTEXITCODE)" }
    return ($out -join "`n")
}

# 1. Which account?
$identity = Invoke-Aws sts get-caller-identity --profile $AwsProfile --output json | ConvertFrom-Json
Write-Host "Account : $($identity.Account)  ($AwsProfile, $Region)"
if ((Read-Host "Deploy the Knowledge Base to this account? (y/n)") -ne "y") { Write-Host "Cancelled."; exit 0 }

# 2. Every document must contain text (a 'Microsoft Print to PDF' file indexes nothing).
Push-Location $Root
try { uv run --with pypdf python tools\check_kb_docs.py kb; if ($LASTEXITCODE -ne 0) { throw "Document check failed" } }
finally { Pop-Location }

# 3. Stack.
Write-Host "`nDeploying stack $StackName ..."
Invoke-Aws cloudformation deploy --stack-name $StackName --template-file (Join-Path $PSScriptRoot "kb.yaml") `
    --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset --tags project=gde-project2 `
    --region $Region --profile $AwsProfile | Out-Host

$outputs = @{}
(Invoke-Aws cloudformation describe-stacks --stack-name $StackName --region $Region --profile $AwsProfile `
    --query "Stacks[0].Outputs" --output json | ConvertFrom-Json) | ForEach-Object { $outputs[$_.OutputKey] = $_.OutputValue }
$bucket = $outputs["DocsBucketName"]; $kbId = $outputs["KnowledgeBaseId"]; $dsId = $outputs["DataSourceId"]
Write-Host "Bucket $bucket | KB $kbId | data source $dsId"

# 4. Build the upload folder (PDFs as they are; Riverside policy split into one file per
#    section, see tools/build_kb.py) and upload it. --delete removes anything no longer built.
Push-Location $Root
try { uv run python tools\build_kb.py; if ($LASTEXITCODE -ne 0) { throw "Building build\kb failed" } }
finally { Pop-Location }
$buildDir = Join-Path $Root "build\kb"
Invoke-Aws s3 sync $buildDir "s3://$bucket/kb/" --delete --region $Region --profile $AwsProfile | Out-Host
$expected = (Get-ChildItem $buildDir -Recurse -File).Count

# 5. Ingest, then check the numbers rather than trusting "COMPLETE"
#    (practical exercise 4: a sync reported complete with nothing indexed).
$jobId = (Invoke-Aws bedrock-agent start-ingestion-job --knowledge-base-id $kbId --data-source-id $dsId `
    --region $Region --profile $AwsProfile --output json | ConvertFrom-Json).ingestionJob.ingestionJobId
Write-Host "Ingestion job $jobId started"
do {
    Start-Sleep -Seconds 10
    $job = (Invoke-Aws bedrock-agent get-ingestion-job --knowledge-base-id $kbId --data-source-id $dsId `
        --ingestion-job-id $jobId --region $Region --profile $AwsProfile --output json | ConvertFrom-Json).ingestionJob
    Write-Host "  status: $($job.status)"
} while ($job.status -in @("STARTING", "IN_PROGRESS"))

$s = $job.statistics
# Work out "unchanged" first: in PowerShell the comma (list) binds tighter than minus,
# so arithmetic inside a -f argument list breaks the list (bug found on 8 Nov).
$unchanged = [int]$s.numberOfDocumentsScanned - [int]$s.numberOfNewDocumentsIndexed `
    - [int]$s.numberOfModifiedDocumentsIndexed - [int]$s.numberOfDocumentsFailed
$fields = @($s.numberOfDocumentsScanned, $s.numberOfNewDocumentsIndexed, $s.numberOfModifiedDocumentsIndexed,
            $unchanged, $s.numberOfDocumentsFailed, $s.numberOfDocumentsDeleted)
Write-Host ("Scanned {0} | new {1} | modified {2} | unchanged {3} | failed {4} | deleted {5}" -f $fields)
if ($job.status -ne "COMPLETE" -or $s.numberOfDocumentsFailed -gt 0 -or $s.numberOfDocumentsScanned -ne $expected) {
    if ($job.failureReasons) { $job.failureReasons | ForEach-Object { Write-Host "  reason: $_" } }
    throw "Ingestion did not index all $expected documents."
}

# 6. Retrieval smoke test: one known passage per document must come back from the right source.
Push-Location $Root
try {
    $env:AWS_PROFILE = $AwsProfile; $env:AWS_REGION = $Region; $env:KB_ID = $kbId
    uv run python tools\check_kb.py
    if ($LASTEXITCODE -ne 0) { throw "Retrieval smoke test failed" }
}
finally { Pop-Location }

Write-Host "`nKnowledge Base ready. KB ID $kbId (also in SSM parameter /gde-project2/kb-id)."
