# IKAWAL — HPE PCAI app development

This repository is the IKAWAL application and its HPE PCAI deployment scaffold.

Read `README.md` for entry points. Use `.opencode/skills/agentic-app-dev/SKILL.md` for development and `pcai-deploy/SKILL.md` for platform work. The `pstack-*` skills are portable adaptations, not a native Cursor plugin installation.

- App: `app/main.py` is the Flask hub (HTTP boundaries, identity, routes, reports). `ikawal/` is the domain package (UC-2/3 engine core: `bridge.py`, `flask_api.py`, `engines/`, `ingest/`, `features/`, `forecast/`, `reporting/`). `uc4/` is the UC-4 package (KPI, narrative, reports, UI blueprint).
- Authentication: `APP_AUTH_MODE=local` (login form, demos) or `APP_AUTH_MODE=proxy` (oauth2-proxy + Keycloak; identity arrives in trusted proxy headers, the login form is bypassed). Do not run two login layers in the cluster.
- Local run: `python -m app.main` (http://127.0.0.1:5000) or **Run App.cmd**. Bind only to 127.0.0.1 when bypassing OIDC locally. Seed data with `python -m app.main import`.
- Validation: install `requirements-dev.txt`, then `python -m pytest tests` and `python scripts/validate.py --helm PATH_TO_HELM`.
- Deployment: `deploy/chart/` is the source of truth. The Dockerfile builds `app/` on port 8000 (`docker-entrypoint.py` seeds SQLite under `/tmp`, then gunicorn). Generate filled values and import archives through `scripts/workshop.py`. Chart values contain only Secret names, never credentials.
- Reference material: `tools/pcai-starter/` holds the original FastAPI PCAI starter app, `tools/plugin/` the OpenCode PCAI plugin pack, `web/` the offline single-file HTML, and `_archive/` preserved duplicates. These are outside the deployed application.
- Keys and per-team settings belong in `.local/`, excluded from Git, Docker and sharing ZIPs. Do not print keys or gateway error bodies. Never embed shared credentials in skills, screenshots, manifests or prompts.
- Preserve TLS verification. The public PCAI CA is in `certs/pcai-ca.crt`. Local clients use the VPN URL; pods use the configured in-cluster LiteLLM service. These are separate from Keycloak identity credentials.
- Keep PCAI routing on the auth service. The app service trusts proxy identity headers and must remain private behind enforced NetworkPolicy. Ask the platform owner about gateway, mesh, DNS and group policy constraints.
- Run the smallest meaningful acceptance checks for the change. A rendered chart or ready pod does not establish successful Keycloak login, tenant isolation or live model access.
- Prepare deployable artifacts when requested. Change a live cluster, Keycloak client, registry or GitHub repository only within the user's explicitly requested scope. Never infer cluster authorization from the presence of kubeconfig.
