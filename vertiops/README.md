# VertiOps – vertiport operations on Azure Kubernetes Service

A small operations platform for a fictional network of vertiports (helipad-style landing sites for electric air taxis): pad status, landing/take-off slot bookings with clash prevention, and live aviation weather with a simple GO / NO-GO call.

The applications are deliberately simple. The point of the project is the **platform around them**: AKS, Helm, a GitHub Actions pipeline that signs in to Azure with OIDC, image scanning, and Kubernetes reliability and security settings.

> Fictional vertiports, public weather data only. The GO / NO-GO thresholds are illustrative and must not be used for real flight operations.

## Architecture

```
                 Internet
                    │
          Azure Load Balancer (Service type LoadBalancer)
                    │
              ops-ui  (nginx, 2 replicas)
              ├── /             dashboard (static HTML)
              ├── /api/weather  ──► weather-api (FastAPI, 2 replicas) ──► aviationweather.gov METAR API
              └── /api/*        ──► pads-api    (FastAPI, 2 replicas) ──► PostgreSQL (StatefulSet + Azure Disk)

GitHub ──► GitHub Actions ──(OIDC)──► Azure Container Registry ──► AKS (Helm upgrade --atomic)
```

| Component | What it does |
| --- | --- |
| `services/pads-api` | Vertiports, pads and their status; slot bookings. Rejects overlapping bookings on the same pad (HTTP 409). |
| `services/weather-api` | Fetches METAR for KLIA (WMKK) and Subang (WMSA), caches it, and returns GO / NO-GO based on wind, gusts and flight category. Serves the last good report (marked stale) if the upstream API is down. |
| ops-ui | nginx serving the dashboard and routing `/api` calls to the two services. |
| PostgreSQL | Stores pads and bookings on an Azure Disk via a PersistentVolumeClaim. |
| `helm/vertiops` | One Helm chart for the whole platform. |
| `.github/workflows/ci-cd.yaml` | Lint, build, scan on every PR; build, push and deploy on merge to `main`. |
| `infra/setup.sh` | Creates the registry and the GitHub Actions identity. |

## Pipeline

| Stage | Runs on | What happens |
| --- | --- | --- |
| Lint | every PR and push | hadolint on each Dockerfile; `helm lint --strict` and `helm template` on the chart |
| Build & scan | every PR and push | Docker build; Trivy image scan (fails on fixable CRITICAL, reports HIGH) |
| Deploy | push to `main` | Waits for approval on the `production` environment, signs in to Azure with **OIDC** (no stored secrets), pushes images tagged with the commit SHA to ACR, runs `helm upgrade --install --wait --atomic` (automatic rollback if the release fails) |

## Reliability and security choices

- 2 replicas per service, rolling updates with `maxUnavailable: 0`, PodDisruptionBudgets, and topology spread constraints (spread across nodes and zones when there are several).
- Readiness vs liveness: `pads-api` reports not-ready when the database is unreachable (removed from traffic, not restarted); liveness checks only the process.
- Double bookings are prevented by a PostgreSQL **exclusion constraint**, so it holds even with several replicas writing at once.
- Containers run as non-root with a read-only root filesystem, no privilege escalation, all Linux capabilities dropped, the RuntimeDefault seccomp profile, and no service account token mounted.
- Images are tagged with the Git commit SHA, never `latest`, so every running version traces back to a commit.
- AKS pulls from ACR with its managed identity (no registry passwords). The pipeline identity has only AcrPush on the registry and Cluster User on the one cluster.
- The database password is generated on first install and kept on upgrades; nothing secret is stored in Git.

## Design decisions and trade-offs

*(Rewrite this section in your own words: why you made each choice and what you'd change for production.)*

- In-cluster PostgreSQL keeps the lab cheap; production would use Azure Database for PostgreSQL Flexible Server with zone-redundant HA and point-in-time restore.
- A LoadBalancer Service in front of nginx avoids running an ingress controller for a small lab; production would use Application Gateway for Containers or Gateway API with TLS.
- …

## Run it

Prerequisites: an AKS cluster you can reach with `kubectl`, the Azure CLI, Helm, and a GitHub repo for this code.

1. `bash infra/setup.sh` (edit the variables at the top first), then add the printed values as GitHub repo **variables** and create an environment called `production` (optionally with yourself as a required reviewer).
2. Push to `main`, or run the workflow manually. Approve the deployment when it pauses.
3. `kubectl get svc ops-ui -n vertiops` and open the EXTERNAL-IP in a browser.

Local development without Kubernetes:

```bash
cd services/pads-api && pip install -r requirements.txt && uvicorn app.main:app --reload --port 8001
# no DATABASE_URL = in-memory store; API docs at http://localhost:8001/docs
```

## What I'd add next

- GitOps with Flux (AKS extension) instead of a push-based `helm upgrade`
- Azure Monitor managed Prometheus + Managed Grafana, with alert rules in Terraform (booking API error rate, weather data stale, pods crash-looping)
- A notification service on Azure Service Bus ("pad closed", "weather NO-GO") posting to Teams
- Workload Identity + Key Vault for secrets, NetworkPolicies between services
- Terraform for the registry and identity (currently `infra/setup.sh`), GitHub Actions pinned by commit SHA
