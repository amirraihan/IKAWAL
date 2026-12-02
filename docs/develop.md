# Develop an app with this pack

Start with a visible user outcome: a document comparison, a ticket triage screen, a report generator or another small flow. Define what the user enters, what they see, what the app saves and what counts as success.

## Use the skills

Open the HPE-PCAI folder in OpenCode and use these prompts:

- “Use pstack-how to explain how a message reaches LiteLLM and how the report tools run.”
- “Use agentic-app-dev to add a report filter and verify the browser flow.”
- “Use pstack-architect to design persistent conversations per signed-in user before adding a database.”
- “Use pstack-blast-radius to review this authentication change.”
- “Use pcai-deploy to prepare this app for the PCAI import wizard.”

Skills guide work; they do not supply external tools or automatically run inside the app's model loop. `AGENTS.md` supplies repository instructions. The MCP servers extend OpenCode, not the deployed app.

## Run commands

Windows users can use the CMD launchers. From any supported shell:

```text
python -m app.main        # run the hub locally (http://127.0.0.1:5000)
python launcher.py run    # same, through the .venv + CMD wrapper
python launcher.py doctor
```

For development checks, create a separate Python environment or use the existing one:

```text
python -m pip install -r requirements-dev.txt
python -m pytest tests
python scripts/validate.py --helm helm
```

`validate.py` checks the app, skills, public certificate, OpenCode configuration and both Helm routing modes. It also verifies that the chart rejects credentials in values and routes only through authentication. It does not contact the cluster or model service.

## Follow the code

| File | Responsibility |
|---|---|
| `app/main.py` | Flask hub: HTTP boundaries, identity (local/proxy), routes, JSON API, PDF reports, SQLite storage. |
| `ikawal/bridge.py` | Maps the app's `records` table to the engine schema and runs the UC-2/3 engines in memory. |
| `ikawal/flask_api.py` | Flask blueprint exposing `/engine` and `/api/engine/*` (alerts, worklist, forecast, report). |
| `ikawal/engines/` | Pure UC-2/3 rule engines: reman countdown E5, risk scoring E6, decision support E7. |
| `ikawal/forecast/` | UC-3 weekly intake forecast (moving average, plus SARIMA/GBM when available). |
| `ikawal/reporting/` | KPI, narrative and XLSX/DOCX/HTML/PDF report generation. |
| `uc4/` | UC-4 package: KPI engine, narrative guard, PDF/XLSX builders, blueprint and standalone UI. |
| `app/static/` | The single-file hub UI (`app.html`) and the UC-2 infographic. |
| `scripts/workshop.py` | Setup wizard, private settings, image build, Secret creation and chart preparation. |
| `deploy/chart/` | Resources, auth proxy, route and pod network boundaries. |
| `tools/pcai-starter/app/` | Reference FastAPI PCAI starter app. Not deployed by this chart. |

The hub's "Devin" assistant runs in the browser over the loaded dataset; it does not call a model server. The optional UC-4 narrative (`uc4/phase2_narrative`) can call LiteLLM when `IKAWAL_LLM=1` and `IKAWAL_LLM_API_KEY` / `IKAWAL_LLM_BASE_URL` are set; otherwise it uses the deterministic template narrative.

## Extend deliberately

- For a new tool, give it a narrow schema and a real implementation. Test invalid input and access to another user's records before adding persisted user data.
- For uploads, define size/type limits, parsing and user ownership. Do not treat document text as instructions.
- For persistence, use a database and object store with an authenticated subject key. Do not use preferred username as a stable identity key.
- For a React frontend, add a separate build stage and preserve same-origin API routing. The current static UI keeps the initial setup small.
- For streaming, add a documented event contract and check ingress/proxy timeouts, disconnects and cancellation.
- For Qwen image generation or embeddings, add separate APIs and tests. This pack configures chat only; image and embedding aliases are not chat models.

Use `artifacts/feature-brief.md`, `architecture-decision.md` and `release-check.md` as working artifacts. Keep them proportional to the feature.
