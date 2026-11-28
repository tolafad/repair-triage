<#
.SYNOPSIS
  Removes the vector index stack (bucket, index and every vector in it) from one account.

.EXAMPLE
  .\infra\teardown-vectors.ps1 -AwsProfile personal

.NOTES
  Deleting the index deletes its vectors. The local embedding cache (runs\embeddings.sqlite)
  is kept, so a redeploy and re-sync costs no new Titan calls.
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

$identity = Invoke-Aws sts get-caller-identity --profile $AwsProfile --output json | ConvertFrom-Json
Write-Host "Account : $($identity.Account)  ($AwsProfile, $Region)  stack $StackName"
if ((Read-Host "DELETE the vector index and all its vectors from this account? (yes/no)") -ne "yes") {
    Write-Host "Cancelled."; exit 0
}

Write-Host "Deleting stack $StackName ..."
Invoke-Aws cloudformation delete-stack --stack-name $StackName --region $Region --profile $AwsProfile | Out-Null
Invoke-Aws cloudformation wait stack-delete-complete --stack-name $StackName --region $Region --profile $AwsProfile | Out-Null

Write-Host "`nAnything still tagged project=gde-final in $Region (should be empty apart from other stacks):"
Invoke-Aws resourcegroupstaggingapi get-resources --tag-filters "Key=project,Values=gde-final" `
    --region $Region --profile $AwsProfile --query "ResourceTagMappingList[].ResourceARN" --output table | Out-Host
