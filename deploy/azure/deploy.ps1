# Deploy the demo to Azure Container Apps: one container (FastAPI + Streamlit), retrieval on CPU, photo upload off.
# Needs: Azure CLI logged in (az login), Docker Desktop, and in .env the Azure OpenAI values:
#   OPENAI_BASE_URL=https://<resource>.openai.azure.com/openai/v1/
#   OPENAI_API_KEY=<key>
#   OPENAI_MODEL=<deployment name>
# Run from the repo root:  powershell -ExecutionPolicy Bypass -File deploy\azure\deploy.ps1
# Run it again after a code change: it rebuilds, pushes and points the app at the new image.
param(
    [string]$ResourceGroup = "smb-accounting-rg",
    [string]$Location = "southeastasia",
    [string]$App = "smb-accounting",
    [string]$Registry = "",      # default: smbacct + start of the subscription id (registry names are global)
    [switch]$CloudBuild          # build in Azure (az acr build) instead of docker build + push from this machine
)
$ErrorActionPreference = "Stop"

function Invoke-Az {  # stop on the first failing az/docker call (PowerShell 5.1 does not for native commands)
    & $args[0] $args[1..($args.Count - 1)]
    if ($LASTEXITCODE -ne 0) { throw "failed: $($args -join ' ')" }
}
function Test-Az {  # does this resource exist? (stderr hidden; with Stop, 5.1 would turn it into an error)
    $ErrorActionPreference = "Continue"
    & az @args -o none 2>$null
    return $LASTEXITCODE -eq 0
}

$envValues = @{}
Get-Content .env | Where-Object { $_ -match '^\s*([A-Z_]+)\s*=\s*(.*)$' } | ForEach-Object {
    $envValues[$Matches[1]] = $Matches[2].Trim().Trim('"')
}
foreach ($k in "OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL") {
    if (-not $envValues[$k]) { throw "$k is empty in .env" }
}
if ($envValues["OPENAI_BASE_URL"] -match '//(localhost|127\.0\.0\.1)') {
    throw "OPENAI_BASE_URL points at this machine; Azure cannot reach it. Use the Azure OpenAI endpoint."
}

if (-not $Registry) {
    $sub = (az account show --query id -o tsv)
    if ($LASTEXITCODE -ne 0) { throw "run az login first" }
    $Registry = "smbacct" + ($sub -replace '-', '').Substring(0, 8)
}
$image = "$Registry.azurecr.io/smb-accounting:latest"

Invoke-Az az extension add --name containerapp --upgrade --only-show-errors
Invoke-Az az provider register --namespace Microsoft.App --wait
Invoke-Az az provider register --namespace Microsoft.OperationalInsights --wait
Invoke-Az az provider register --namespace Microsoft.ContainerRegistry --wait
Invoke-Az az group create -n $ResourceGroup -l $Location -o none
if (-not (Test-Az acr show -n $Registry)) { Invoke-Az az acr create -g $ResourceGroup -n $Registry --sku Basic --admin-enabled true -o none }

if ($CloudBuild) {
    Invoke-Az az acr build -r $Registry -t smb-accounting:latest -f Dockerfile.azure .
} else {
    Invoke-Az docker build -f Dockerfile.azure -t $image .
    Invoke-Az az acr login -n $Registry
    Invoke-Az docker push $image
}

if (-not (Test-Az containerapp env show -n "$App-env" -g $ResourceGroup)) { Invoke-Az az containerapp env create -n "$App-env" -g $ResourceGroup -l $Location -o none }

$envVars = @(
    "OPENAI_BASE_URL=$($envValues['OPENAI_BASE_URL'])",
    "OPENAI_API_KEY=secretref:openai-key",
    "OPENAI_MODEL=$($envValues['OPENAI_MODEL'])",
    "DEMO_MAX_TURNS_PER_DAY=150",   # the page has no login: cap LLM calls per day
    "SHOP_TAX_ID=9900000001"        # fake shop that buys every demo invoice
)
if (Test-Az containerapp show -n $App -g $ResourceGroup) {
    Invoke-Az az containerapp secret set -n $App -g $ResourceGroup --secrets "openai-key=$($envValues['OPENAI_API_KEY'])" -o none
    Invoke-Az az containerapp update -n $App -g $ResourceGroup --image $image --set-env-vars @envVars -o none
} else {
    $acrPassword = (az acr credential show -n $Registry --query "passwords[0].value" -o tsv)
    # max 1 replica: the ledger and chat state are SQLite files inside the container.
    # min 0: scale to zero when idle (pay only while used); the first visit after that waits 2-3 minutes.
    Invoke-Az az containerapp create -n $App -g $ResourceGroup --environment "$App-env" `
        --image $image --registry-server "$Registry.azurecr.io" `
        --registry-username $Registry --registry-password $acrPassword `
        --target-port 8501 --ingress external --cpu 4 --memory 8Gi --min-replicas 0 --max-replicas 1 `
        --secrets "openai-key=$($envValues['OPENAI_API_KEY'])" --env-vars @envVars -o none
}

$fqdn = (az containerapp show -n $App -g $ResourceGroup --query properties.configuration.ingress.fqdn -o tsv)
Write-Host "Demo: https://$fqdn  (first start loads the retrieval models, about 2-3 minutes)"
