<#
.SYNOPSIS
  Removes the Knowledge Base stack and everything in it from one account.

.EXAMPLE
  .\infra\teardown-kb.ps1 -AwsProfile class

.NOTES
  CloudFormation can't delete a non-empty S3 bucket, so the documents bucket is emptied first.
  The data source's DataDeletionPolicy is DELETE, so its vectors go with the stack; the vector
  index and bucket are then deleted by the stack itself.
#>
param(
    [Parameter(Mandatory = $true)] [string] $AwsProfile,
    [string] $Region = "eu-west-2",
    [string] $StackName = "gde-project2-kb"
)

$ErrorActionPreference = "Stop"

function Invoke-Aws {
    $out = & aws @args
    if ($LASTEXITCODE -ne 0) { throw "aws $($args -join ' ') failed (exit $LASTEXITCODE)" }
    return ($out -join "`n")
}

$identity = Invoke-Aws sts get-caller-identity --profile $AwsProfile --output json | ConvertFrom-Json
Write-Host "Account : $($identity.Account)  ($AwsProfile, $Region)  stack $StackName"
if ((Read-Host "DELETE the Knowledge Base and its documents from this account? (yes/no)") -ne "yes") {
    Write-Host "Cancelled."; exit 0
}

$bucket = Invoke-Aws cloudformation describe-stacks --stack-name $StackName --region $Region --profile $AwsProfile `
    --query "Stacks[0].Outputs[?OutputKey=='DocsBucketName'].OutputValue" --output text
if ($bucket -and $bucket -ne "None") {
    Write-Host "Emptying s3://$bucket ..."
    Invoke-Aws s3 rm "s3://$bucket" --recursive --region $Region --profile $AwsProfile | Out-Host
}

Write-Host "Deleting stack $StackName ..."
Invoke-Aws cloudformation delete-stack --stack-name $StackName --region $Region --profile $AwsProfile | Out-Null
Invoke-Aws cloudformation wait stack-delete-complete --stack-name $StackName --region $Region --profile $AwsProfile | Out-Null

Write-Host "`nAnything still tagged project=gde-project2 in $Region (should be empty apart from other stacks):"
Invoke-Aws resourcegroupstaggingapi get-resources --tag-filters "Key=project,Values=gde-project2" `
    --region $Region --profile $AwsProfile --query "ResourceTagMappingList[].ResourceARN" --output table | Out-Host
