<#
.SYNOPSIS
  Builds the app image, pushes it to ECR and deploys the app stack (infra/app.yaml).

.EXAMPLE
  .\infra\deploy-app.ps1 -AwsProfile personal

.NOTES
  Needs: Docker Desktop running; the KB and Guardrail stacks already deployed.
  Steps: confirm account -> unit tests -> find your IP and the default VPC -> ECR repository ->
  build and push the image -> SSM parameters (image; password and session key, first time only) ->
  deploy stack -> wait until /health serves this version (restarting the container through
  SSM Run Command on an update).
  Safe to re-run: each run deploys a new image tag. Costs money while it exists (EC2 + public IP):
  remove with .\infra\teardown-app.ps1 -AwsProfile <profile>.
#>
param(
    [Parameter(Mandatory = $true)] [string] $AwsProfile,
    [string] $Region = "eu-west-2",
    [string] $StackName = "gde-project2-app",
    [string] $Repository = "gde-project2-triage",
    [string] $MyIp = "",
    [ValidateSet("t3.micro", "t3.small")] [string] $InstanceType = "t3.small",
    # For when the local test run cannot start (11 Nov: Windows Smart App Control blocked a
    # compiled file in .venv). The image is built and run on Linux, so it is unaffected.
    [switch] $SkipTests
)

$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent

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

function Test-Parameter([string] $Name) {
    return (Test-Native { aws ssm get-parameter --name $Name --region $Region --profile $AwsProfile })
}

# 1. Which account?
$identity = Invoke-Aws sts get-caller-identity --profile $AwsProfile --output json | ConvertFrom-Json
$account = $identity.Account
Write-Host "Account : $account  ($AwsProfile, $Region)"
if ((Read-Host "Deploy the app (EC2, about 0.70 USD a day while it runs) to this account? (y/n)") -ne "y") {
    Write-Host "Cancelled."; exit 0
}

# 2. Prerequisites.
if (-not (Test-Native { docker info })) { throw "Docker is not running. Start Docker Desktop and try again." }
foreach ($p in @("/gde-project2/kb-id", "/gde-project2/guardrail-id", "/gde-project2/guardrail-version")) {
    if (-not (Test-Parameter $p)) { throw "SSM parameter $p is missing: deploy the KB and Guardrail stacks first." }
}
if ($SkipTests) { Write-Host "Skipping the unit tests (-SkipTests)." -ForegroundColor Yellow }
else {
    Push-Location $Root
    try { uv run python -m pytest -q; if ($LASTEXITCODE -ne 0) { throw "Unit tests failed: not deploying (see -SkipTests)." } }
    finally { Pop-Location }
}

# 3. Network: your public IP (the only one allowed in) and the default VPC.
if (-not $MyIp) { $MyIp = (Invoke-RestMethod -Uri "https://checkip.amazonaws.com").Trim() + "/32" }
$vpcId = Invoke-Aws ec2 describe-vpcs --filters "Name=isDefault,Values=true" --query "Vpcs[0].VpcId" `
    --output text --region $Region --profile $AwsProfile
if (-not $vpcId -or $vpcId -eq "None") { throw "No default VPC in $Region." }
Write-Host "Allowing $MyIp only | VPC $vpcId"

# 4. Image repository (scan on push), then build and push.
if (-not (Test-Native { aws ecr describe-repositories --repository-names $Repository --region $Region --profile $AwsProfile })) {
    Invoke-Aws ecr create-repository --repository-name $Repository --image-scanning-configuration scanOnPush=true `
        --tags "Key=project,Value=gde-project2" --region $Region --profile $AwsProfile | Out-Null
    Write-Host "Created ECR repository $Repository"
}
$registry = "$account.dkr.ecr.$Region.amazonaws.com"
$tag = Get-Date -Format "yyyyMMdd-HHmmss"
$image = "$registry/${Repository}:$tag"

Push-Location $Root
try {
    uv export --frozen --no-dev --no-emit-project -o requirements.txt | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "uv export failed" }
    docker build --platform linux/amd64 --build-arg APP_VERSION=$tag -t $image .
    if ($LASTEXITCODE -ne 0) { throw "docker build failed" }
}
finally { Pop-Location }
(Invoke-Aws ecr get-login-password --region $Region --profile $AwsProfile) |
    docker login --username AWS --password-stdin $registry
if ($LASTEXITCODE -ne 0) { throw "docker login to ECR failed" }
docker push $image
if ($LASTEXITCODE -ne 0) { throw "docker push failed" }

# 5. Parameters the app reads at start-up. Secrets are SecureStrings (CloudFormation cannot create those).
Invoke-Aws ssm put-parameter --name /gde-project2/app-image --type String --value $image --overwrite `
    --region $Region --profile $AwsProfile | Out-Null
if (-not (Test-Parameter "/gde-project2/app-password")) {
    $secure = Read-Host "Choose the demo sign-in password" -AsSecureString
    $plain = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
    if ($plain.Length -lt 10) { throw "Use at least 10 characters." }
    Invoke-Aws ssm put-parameter --name /gde-project2/app-password --type SecureString --value $plain `
        --region $Region --profile $AwsProfile | Out-Null
    $plain = $null
    Write-Host "Saved the password as SSM SecureString /gde-project2/app-password"
}
if (-not (Test-Parameter "/gde-project2/flask-secret-key")) {
    $key = -join ((1..32) | ForEach-Object { "{0:x2}" -f (Get-Random -Maximum 256) })
    Invoke-Aws ssm put-parameter --name /gde-project2/flask-secret-key --type SecureString --value $key `
        --region $Region --profile $AwsProfile | Out-Null
}

# 6. Stack.
Write-Host "`nDeploying stack $StackName ..."
Invoke-Aws cloudformation deploy --stack-name $StackName --template-file (Join-Path $PSScriptRoot "app.yaml") `
    --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset --tags project=gde-project2 `
    --parameter-overrides "MyIp=$MyIp" "VpcId=$vpcId" "ImageRepository=$Repository" "InstanceType=$InstanceType" `
    --region $Region --profile $AwsProfile | Out-Host

$outputs = @{}
(Invoke-Aws cloudformation describe-stacks --stack-name $StackName --region $Region --profile $AwsProfile `
    --query "Stacks[0].Outputs" --output json | ConvertFrom-Json) | ForEach-Object { $outputs[$_.OutputKey] = $_.OutputValue }
$url = $outputs["AppUrl"]; $instance = $outputs["InstanceId"]

# 7. Wait for this version to serve. A new instance starts it from user data (a few minutes);
#    an existing one is told to restart with the new image through SSM Run Command.
function Get-Version {
    try { return (Invoke-RestMethod -Uri "$url/health" -TimeoutSec 5).version } catch { return $null }
}
$restarted = $false
$deadline = (Get-Date).AddMinutes(10)
while ((Get-Date) -lt $deadline) {
    $v = Get-Version
    if ($v -eq $tag) { break }
    if ($v -and -not $restarted) {
        Write-Host "Serving $v; restarting with $tag ..."
        Invoke-Aws ssm send-command --instance-ids $instance --document-name AWS-RunShellScript `
            --parameters "commands=/usr/local/bin/run-app" --region $Region --profile $AwsProfile | Out-Null
        $restarted = $true
    }
    else { Write-Host "  waiting for $url/health ..." }
    Start-Sleep -Seconds 15
}
if ((Get-Version) -ne $tag) { throw "The app did not start serving $tag within 10 minutes. Check CloudWatch log group /gde-project2/app." }

Write-Host "`nApp ready: $url   (version $tag, reachable from $MyIp only)"
Write-Host "Costs about 0.70 USD a day while it runs. Remove with: .\infra\teardown-app.ps1 -AwsProfile $AwsProfile"
