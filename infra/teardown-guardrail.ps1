<#
.SYNOPSIS
  Removes the Guardrail stack (guardrail, its versions and the SSM parameters).
.EXAMPLE
  .\infra\teardown-guardrail.ps1 -AwsProfile personal
#>
param(
    [Parameter(Mandatory = $true)] [string] $AwsProfile,
    [string] $Region = "eu-west-2",
    [string] $StackName = "gde-project2-guardrail"
)

$ErrorActionPreference = "Stop"
$identity = (& aws sts get-caller-identity --profile $AwsProfile --output json | Out-String) | ConvertFrom-Json
Write-Host "Account : $($identity.Account)  ($AwsProfile, $Region)  stack $StackName"
if ((Read-Host "DELETE the Guardrail from this account? (yes/no)") -ne "yes") { Write-Host "Cancelled."; exit 0 }
& aws cloudformation delete-stack --stack-name $StackName --region $Region --profile $AwsProfile
& aws cloudformation wait stack-delete-complete --stack-name $StackName --region $Region --profile $AwsProfile
if ($LASTEXITCODE -ne 0) { throw "Stack deletion did not complete" }
Write-Host "Deleted."
