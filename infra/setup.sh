#!/usr/bin/env bash
# One-off setup for VertiOps on your existing AKS lab cluster:
#   1. a container registry (ACR) attached to the cluster
#   2. an Entra ID identity that GitHub Actions signs in as, using OIDC (no secrets)
# Run it from the repo root:  bash infra/setup.sh
set -euo pipefail

# ---- edit these ---------------------------------------------------------------
GH_USER="SwiggityFister"        # case-sensitive, as in the repo URL
GH_REPO="vertiops"
AKS_RG="rg-lab-aks"                   # resource group of your AKS cluster
AKS_NAME="aks-lab"
LOCATION="malaysiawest"
ACR_NAME="acrvertiops$RANDOM"         # must be globally unique, lowercase letters/digits
# ------------------------------------------------------------------------------

SUB_ID=$(az account show --query id -o tsv)
TENANT_ID=$(az account show --query tenantId -o tsv)

echo "==> Checking the cluster exists"
az aks show -g "$AKS_RG" -n "$AKS_NAME" --query "{name:name, state:powerState.code, version:currentKubernetesVersion}" -o table

echo "==> Creating container registry $ACR_NAME"
az acr create -g "$AKS_RG" -n "$ACR_NAME" -l "$LOCATION" --sku Basic --admin-enabled false -o none
ACR_ID=$(az acr show -n "$ACR_NAME" --query id -o tsv)

echo "==> Letting AKS pull from the registry (managed identity, no passwords)"
az aks update -g "$AKS_RG" -n "$AKS_NAME" --attach-acr "$ACR_NAME" -o none

echo "==> Creating the GitHub Actions identity"
APP_ID=$(az ad app create --display-name "gh-$GH_REPO" --query appId -o tsv)
az ad sp create --id "$APP_ID" -o none || true   # may already exist on reruns
sleep 20                                           # let Entra ID replicate the new identity

echo "==> Trusting only this repo's 'production' environment (OIDC federated credential)"
az ad app federated-credential create --id "$APP_ID" --parameters "{
  \"name\": \"gh-$GH_REPO-production\",
  \"issuer\": \"https://token.actions.githubusercontent.com\",
  \"subject\": \"repo:$GH_USER/$GH_REPO:environment:production\",
  \"audiences\": [\"api://AzureADTokenExchange\"]
}" -o none

echo "==> Least-privilege roles: push images to ACR, get credentials for this one cluster"
AKS_ID=$(az aks show -g "$AKS_RG" -n "$AKS_NAME" --query id -o tsv)
az role assignment create --assignee "$APP_ID" --role AcrPush --scope "$ACR_ID" -o none
az role assignment create --assignee "$APP_ID" --role "Azure Kubernetes Service Cluster User Role" --scope "$AKS_ID" -o none

cat <<EOF

Done. Add these as GitHub repo VARIABLES (Settings > Secrets and variables > Actions > Variables):

  AZURE_CLIENT_ID        = $APP_ID
  AZURE_TENANT_ID        = $TENANT_ID
  AZURE_SUBSCRIPTION_ID  = $SUB_ID
  ACR_NAME               = $ACR_NAME
  AKS_RESOURCE_GROUP     = $AKS_RG
  AKS_NAME               = $AKS_NAME

Then create the environment: Settings > Environments > New environment > "production".
EOF
