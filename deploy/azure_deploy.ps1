# Deploy the cloud demo to Azure Container Apps (Azure for Students subscription only).
# Run from the repo root:  powershell -ExecutionPolicy Bypass -File deploy\azure_deploy.ps1
# Prints no secrets. Re-running updates the app with a new image.
$ErrorActionPreference = "Continue"   # native az warnings on stderr must not abort; failures are caught by exit code
$env:AZURE_CONFIG_DIR = "E:\Tools\azcli\.azure"
function az { & E:\Tools\azcli\Scripts\python.exe -m azure.cli @args; if ($LASTEXITCODE -ne 0) { throw "az $($args[0..1] -join ' ') failed" } }

$rg = "rg-ops-agent-hub"; $loc = "germanywestcentral"; $app = "oah-demo"; $envName = "oah-env"
if ((az account show --query name -o tsv) -ne "Azure for Students") { throw "Not on the Azure for Students subscription; stopping." }

# Read settings from .env (values never printed)
$dotenv = @{}
Get-Content .env | Where-Object { $_ -match '^\s*([A-Z_]+)=(.*)$' } | ForEach-Object { $dotenv[$Matches[1]] = $Matches[2].Trim() }
function New-Secret { -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 40 | ForEach-Object { [char]$_ }) }
$changed = $false
foreach ($k in "OAH_CLOUD_API_KEY", "OAH_CLOUD_WEBHOOK_SECRET") {
  if (-not $dotenv[$k]) { $dotenv[$k] = New-Secret; Add-Content .env "$k=$($dotenv[$k])"; $changed = $true }
}
if ($changed) { "generated cloud API key and webhook secret (saved in .env)" }

"registering resource providers..."
foreach ($p in "Microsoft.App", "Microsoft.OperationalInsights") { az provider register -n $p --wait | Out-Null }
az extension add -n containerapp --upgrade --only-show-errors | Out-Null

# The image is built by GitHub Actions (.github/workflows/image.yml) and published to ghcr.io,
# because student subscriptions don't allow ACR Tasks. Use the image of the current commit.
$sha = (git rev-parse --short=7 HEAD).Trim()
$image = "ghcr.io/mohammedalbaruni-ctrl/ops-agent-hub-demo:sha-$sha"
"using image $image"

if (-not (az containerapp env list -g $rg --query "[?name=='$envName'].name" -o tsv)) {
  "creating Container Apps environment..."
  az containerapp env create -n $envName -g $rg -l $loc --logs-destination none -o none
}
$envVars = @("OAH_PROVIDER=azure_openai", "OAH_AZURE_ENDPOINT=$($dotenv['OAH_AZURE_ENDPOINT'])",
  "OAH_AZURE_API_KEY=secretref:azkey", "OAH_DEFAULT_MODEL=gpt-4.1-mini", "OAH_KB_SEARCH=keyword",
  "OAH_API_KEY=secretref:apikey", "OAH_WEBHOOK_SECRET=secretref:whsecret", "OAH_DASHBOARD_READONLY=true",
  "OAH_TICKETING=mock")
$secrets = @("azkey=$($dotenv['OAH_AZURE_API_KEY'])", "apikey=$($dotenv['OAH_CLOUD_API_KEY'])",
  "whsecret=$($dotenv['OAH_CLOUD_WEBHOOK_SECRET'])")

if (az containerapp list -g $rg --query "[?name=='$app'].name" -o tsv) {
  "updating app..."
  az containerapp secret set -n $app -g $rg --secrets @secrets -o none
  az containerapp update -n $app -g $rg --image $image --set-env-vars @envVars -o none
} else {
  "creating app..."
  az containerapp create -n $app -g $rg --environment $envName --image $image `
    --target-port 8080 --ingress external --min-replicas 0 --max-replicas 1 --cpu 0.5 --memory 1.0Gi `
    --secrets @secrets --env-vars @envVars -o none
}
$fqdn = az containerapp show -n $app -g $rg --query properties.configuration.ingress.fqdn -o tsv
if (-not $dotenv["OAH_CLOUD_URL"]) { Add-Content .env "OAH_CLOUD_URL=https://$fqdn" }
"DONE: https://$fqdn   (API under /api/, e.g. https://$fqdn/api/health)"
