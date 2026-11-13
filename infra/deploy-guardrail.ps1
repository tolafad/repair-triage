<#
.SYNOPSIS
  Builds (or updates) the Bedrock Guardrail in one account and checks it on known texts.

.EXAMPLE
  .\infra\deploy-guardrail.ps1 -AwsProfile personal
  .\infra\deploy-guardrail.ps1 -AwsProfile personal -PromptAttackStrength HIGH

.NOTES
  Changing a setting publishes a new guardrail version (the version's description includes
  the settings), and SSM /gde-project2/guardrail-version is updated to point at it.
  Remove with .\infra\teardown-guardrail.ps1 -AwsProfile <profile>.
#>
param(
    [Parameter(Mandatory = $true)] [string] $AwsProfile,
    [string] $Region = "eu-west-2",
    [string] $StackName = "gde-project2-guardrail",
    [ValidateSet("LOW", "MEDIUM", "HIGH")] [string] $PromptAttackStrength = "LOW",
    [string] $GroundingThreshold = "0.75",
    [string] $RelevanceThreshold = "0"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent

function Invoke-Aws {
    $out = & aws @args
    if ($LASTEXITCODE -ne 0) { throw "aws $($args -join ' ') failed (exit $LASTEXITCODE)" }
    return ($out -join "`n")
}

$identity = Invoke-Aws sts get-caller-identity --profile $AwsProfile --output json | ConvertFrom-Json
Write-Host "Account : $($identity.Account)  ($AwsProfile, $Region)"
if ((Read-Host "Deploy the Guardrail to this account? (y/n)") -ne "y") { Write-Host "Cancelled."; exit 0 }

Invoke-Aws cloudformation deploy --stack-name $StackName --template-file (Join-Path $PSScriptRoot "guardrail.yaml") `
    --no-fail-on-empty-changeset --tags project=gde-project2 --region $Region --profile $AwsProfile `
    --parameter-overrides "PromptAttackStrength=$PromptAttackStrength" "GroundingThreshold=$GroundingThreshold" `
    "RelevanceThreshold=$RelevanceThreshold" | Out-Host

$outputs = @{}
(Invoke-Aws cloudformation describe-stacks --stack-name $StackName --region $Region --profile $AwsProfile `
    --query "Stacks[0].Outputs" --output json | ConvertFrom-Json) | ForEach-Object { $outputs[$_.OutputKey] = $_.OutputValue }
Write-Host "Guardrail $($outputs['GuardrailId']) version $($outputs['GuardrailVersion'])"

Push-Location $Root
try {
    $env:AWS_PROFILE = $AwsProfile; $env:AWS_REGION = $Region
    uv run python tools\check_guardrail.py
    if ($LASTEXITCODE -ne 0) { throw "Guardrail smoke test failed" }
}
finally { Pop-Location }
