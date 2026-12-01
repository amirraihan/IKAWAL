# IKAWAL

**Iringkawal Analyzer + Supervisor Dashboard — BPK 2026**

A monitoring and decision-support system for remand cases (*reman*) / foreign
detainees (*banduan dagang*) at BPK. The web app is a Flask + SQLite hub that
serves the dashboard, the UC-2/3/4 decision-support engines and the supervisor
reports, and deploys to HPE PCAI (LiteLLM + Keycloak OIDC) from this repository.

## Repository layout

```
app/                      Deployable Flask web app (the hub)
  main.py                 Routes, JSON API, reports, auth (local + proxy)
  templates/              login.html
  static/                 app.html (hub), infografik_uc2.html, assets
ikawal/                   IKAWAL domain package (UC-2/3 engine core)
  engines/ ingest/ features/ forecast/ reporting/
  bridge.py flask_api.py pipeline.py repository.py models.py ...
uc4/                      UC-4 package (KPI, narrative, reports, UI blueprint)
web/                      Offline single-file HTML + build sources
  dist/                   app.html, sistem_tahanan.html, reman35_contoh.html, ...
  src/                    templates + generators for the HTML above
deploy/chart/             Helm chart (oauth2-proxy + Keycloak + private app)
certs/                    Public PCAI CA (pcai-ca.crt)
assets/                   App icon / logos used by the PCAI import wizard
data/                     Bundled dataset (iringkawal_bpk2026.xlsx)
scripts/                  workshop.py, validate.py + IKAWAL CLI/ops helpers
docs/                     Deployment, Keycloak, LiteLLM and TDD documents
tests/                    App + engine + UC-4 tests
tools/pcai-starter/       Reference FastAPI PCAI starter app (not deployed)
tools/streamlit/          Streamlit dashboards (UC-1 / demo)
tools/plugin/             OpenCode PCAI plugin pack (packaging + slides)
_archive/                 Preserved duplicates (old dashboard, ZIPs, extra assets)
Dockerfile                Container image for app/ (gunicorn, port 8000)
docker-entrypoint.py      Seeds SQLite under /tmp, then runs gunicorn
launcher.py               Bootstraps .venv and calls scripts/workshop.py
Build Image.cmd ...       Windows one-click deployment helpers (see below)
```

## Run locally

```powershell
python -m pip install -r requirements.txt
python -m app.main            # http://127.0.0.1:5000
# or, on Windows: double-click  Run App.cmd
```

The database starts empty — load the bundled dataset:

```powershell
python -m app.main import
```

Demo logins (`local` auth mode): `admin/admin123` (staff),
`penyelia/penyelia123`, `piyusuf/pegawai123`. Override with environment
variables (`IKAWAL_USER_*_PW`, `IKAWAL_SECRET`, `IKAWAL_DB`, `IKAWAL_DATASET`).

## Test

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest tests
python scripts/validate.py --helm PATH_TO_HELM
```

## Deploy to HPE PCAI

Authentication in the cluster is provided by **oauth2-proxy + Keycloak**
(`APP_AUTH_MODE=proxy`); the app trusts the proxy identity headers and stays
private behind a NetworkPolicy. Prepare and deploy with the Windows helpers at
the repository root, or the equivalent `python launcher.py <command>`:

| Command | Result |
|---|---|
| **Check Setup.cmd** | Check prerequisites without printing credentials. |
| **Configure PCAI.cmd** | Collect hostname, registry, namespace, context, issuer, client, group and credentials. |
| **Build Image.cmd** | Build the Linux amd64 image; offer to push it. |
| **Prepare PCAI Secrets.cmd** | Apply the two app-scoped Secrets to the target namespace. |
| **Prepare PCAI Import.cmd** | Render manifests and write `.local/pcai-app-0.1.0.tgz`. |
| **Deploy PCAI.cmd** | Alternative CLI install/upgrade with Helm. |

Then import `.local/pcai-app-0.1.0.tgz` in the PCAI import wizard (select
`assets/app-icon.png`). Chart values carry only Secret names, never
credentials. See [docs/deploy.md](docs/deploy.md) and
[docs/keycloak.md](docs/keycloak.md).

## Offline single-file apps

`web/dist/` holds standalone HTML dashboards that need no server; rebuild them
from `web/src/`:

```powershell
python web/src/build_app.py       # -> web/dist/app.html
python web/src/build_sistem.py    # -> web/dist/sistem_tahanan.html
python web/src/make_sample.py     # -> web/dist/reman35_contoh.html
```

## Reference material

`tools/pcai-starter/` keeps the original FastAPI PCAI starter app and
`tools/plugin/` keeps the OpenCode PCAI plugin pack. Both are retained for
reference and are outside the deployed application.
