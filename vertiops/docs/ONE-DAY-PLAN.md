# One-day build plan (about 5 hours)

Hard stop by 6pm. The interview comes first: the evening is for rehearsing your intro and stories, and sleep.

## 1. Check the cluster (15 min)

```bash
az account set --subscription 97f3b612-e12a-4a04-a006-fbca19eee58f
az aks list -o table                  # note the name and resource group of your Terraform cluster
az aks start -g <rg> -n <name>        # only if it shows Stopped
az aks get-credentials -g <rg> -n <name> --overwrite-existing
kubectl get nodes                     # Ready
kubectl delete namespace demo         # free up the small node (podinfo lab)
```

## 2. Create the GitHub repo (15 min)

1. Unzip `vertiops.zip` into `~/code/vertiops` and open it in VS Code (`code ~/code/vertiops`).
2. On github.com create an empty **public** repo called `vertiops` (public = the approval gate is free).
3. In the VS Code terminal:

```bash
cd ~/code/vertiops
git init && git add . && git commit -m "VertiOps: services, Helm chart, pipeline"
git branch -M main
git remote add origin https://github.com/<you>/vertiops.git
```

Don't push yet: the pipeline needs Azure set up first.

## 3. Azure setup: registry + OIDC identity (20 min)

1. Edit the top of `infra/setup.sh`: your GitHub username, and the resource group and name from step 1.
2. Run `bash infra/setup.sh`.
3. GitHub repo > Settings > Secrets and variables > Actions > **Variables**: add the six values it printed.
4. Settings > Environments > New environment > `production` > Required reviewers > add yourself.

## 4. First deployment through the pipeline (30–45 min)

```bash
git push -u origin main
```

- GitHub > Actions: watch lint, build and Trivy scan run, then **Review deployments > Approve**.
- When it's green: `kubectl get pods,svc -n vertiops`, then open the ops-ui EXTERNAL-IP in your browser.

If something fails, paste the failing step's log to Claude.

## 5. Use it and break it (60 min): these are your stories

| Try | How | What it shows |
| --- | --- | --- |
| Book a slot, then an overlapping one | Dashboard form | 409 clash: the database exclusion constraint |
| Close a pad, then book it | Pad dropdown > closed | 422 rejected |
| Kill a pads-api pod during traffic | `kubectl delete -n vertiops $(kubectl get pod -n vertiops -l app=pads-api -o name \| head -1)` while refreshing | Second replica keeps serving; the Deployment replaces the pod |
| Database down | `kubectl scale sts postgres -n vertiops --replicas=0`, then `kubectl get pods -n vertiops -w` | pads-api goes **not ready** (0/1) but is **not restarted**: readiness vs liveness. Scale back to 1 |
| Data survives a restart | Delete the postgres pod; check bookings are still there | PersistentVolumeClaim on an Azure Disk |
| Bad release + automatic rollback | Branch, change the readiness path in `helm/vertiops/templates/pads-api.yaml` to `/broken`, open a PR, merge, approve | `helm upgrade --atomic` times out and rolls back; `helm history vertiops -n vertiops` shows it |
| A normal change through a PR | Change `stations` in `values.yaml` to add `WMSB` | PR runs lint and scan; merge, approve, deploy |

## 6. README in your own words (30 min)

Rewrite the "Design decisions and trade-offs" section yourself. Add a screenshot of the dashboard and of a green pipeline run.

## 7. Save cost (2 min)

```bash
az aks stop -g <rg> -n <name>          # when you're done for the day
```

## Friday line

"As a personal project I built VertiOps, a vertiport operations platform drawing on my aviation background. Three services on AKS behind one Helm chart, with a GitHub Actions pipeline that lints, builds and Trivy-scans every PR, then deploys after an approval using OIDC, so there are no stored Azure secrets. Releases use `helm upgrade --atomic`, so a bad release rolls back automatically, and I tested that. Double bookings are blocked by a Postgres exclusion constraint, and I tested readiness versus liveness by taking the database down: the API went not-ready instead of restart-looping. I used AI to scaffold the application code; the platform side is what I focused on."
