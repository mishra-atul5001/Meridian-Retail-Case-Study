# Meridian Retail Case Operations

This case study applies agentic AI to retail support operations, with an operations engineer—not an autonomous model—in control of customer-impacting decisions.

## 1. Agentic AI components in this use case

### Genie operations insight agent

The Databricks Genie room is the natural-language insight interface for operations engineers. It is configured around six Unity Catalog datasets in `meridian_retail_uc.case_study`:

- `support_cases` — case identity and operational review status.
- `issue_records` — issue details and evidence status.
- `orders` — product, order, delivery, and payment context.
- `human_reviews` — human decisions and review history.
- `validation_rules` — enabled validation rules and their routing.
- `ai_review_support_cases` — AI review records available to the Genie room.

The top-bar assistant is wired to this Genie space through a same-origin Flask endpoint. The browser sends the prompt to the local server; the server calls Genie with the configured Databricks token, polls for completion, and returns the answer. Follow-up messages reuse the conversation ID held in browser memory. The app does not save a separate local chat transcript; Genie conversation retention follows workspace settings.

Genie is intended for operational summaries, trends, case-type breakdowns, review patterns, evidence gaps, and questions that can be answered from these datasets. It is an insight interface: it must not approve or reject cases, send customer messages, or modify source records. Read-only Unity Catalog and warehouse permissions are the security boundary; prompt instructions are not a substitute for access controls.

> **Genie access:** The token used by the app must have the Databricks `genie` API scope and permission to use the configured space. The last API permission check reported that the configured token was missing this scope, so a live in-panel response still needs to be verified after the token is updated. `APP_DATABRICKS_GENIE_SPACE_ID` is configurable in `.env`; the project defaults to the Meridian Genie room.

### Bounded AI case evaluation

For a pending case, an engineer can explicitly choose **Evaluate with AI** in the details panel. The app sends a curated set of case and order facts plus the policy to the configured Databricks model (default: `system.ai.gpt-oss-120b`). The model returns a structured draft with:

- A proposed reply for human review.
- Policy evidence references.
- Missing information.
- An AI assessment status (`READY_FOR_HUMAN_REVIEW`, `NEEDS_INFORMATION`, or `BLOCKED`).

This is a constrained drafting step, not an autonomous support agent. The validator checks the response shape, allowed status, and that policy references exist in the supplied policy. It does not prove that the draft is factually correct. A human must review it; the app never sends the draft to a customer or changes the human decision.

Validated results are stored by `case_id` in the local `ai_review_results.json` file and joined into the dashboard response. This avoids writes to the read-only SQL warehouse. The JSON file is gitignored because it may contain case-derived information. Before saving, the app confirms that the case is still pending and its source facts have not changed.

## 2. Agent harness in this use case

The harness is the application and controls around the models: it supplies context, limits what each AI path can do, validates outputs, handles failures, and presents results to an operator.

### Implemented architecture

![Implemented Meridian Retail architecture](./architecture/architecture_scrnshot.png)

The implemented architecture connects the operator dashboard to Unity Catalog data, Databricks Genie, and bounded AI evaluation through controlled server-side adapters. Human review remains the decision point, while read-only access, validation, and guarded persistence provide the operational controls.

### Runtime and data path

- **Flask dashboard:** Serves the case queue, filters, details panel, AI action, and Genie chat panel. It binds to the platform-provided port on all interfaces when deployed.
- **Unity Catalog reads:** The dashboard uses the Databricks SQL Statement Execution API to join support cases, issue records, orders, latest human reviews, and validation rules. It keeps human `review_status` distinct from the AI assessment status.
- **Genie adapter:** `genie_client.py` keeps the Databricks token server-side, uses the configured Genie space, and returns safe errors rather than credentials or raw API responses.
- **AI review store:** `ai_review_store.py` validates and atomically writes versioned JSON keyed by case ID. The dashboard reads those local results; it does not issue a Databricks `MERGE`.
- **Operator interface:** User and Genie messages have contrasting colors. The assistant shows a pending bubble while Genie processes a request and provides a link to open the Genie room directly.

### Guardrails and failure handling

- AI case evaluation is available only for pending cases and rechecks eligibility and case facts before saving.
- Model output is schema- and policy-reference-validated; failed or invalid output is surfaced instead of presented as a successful review.
- Chat requests are same-origin when an `Origin` header is present, bounded in length, and sent through the server. Tokens are never sent to the browser.
- Databricks table permissions should remain least-privilege and read-only for this workflow. The app's local JSON result file is not a replacement for production access controls, retention, or audit requirements.
- The UI displays data freshness and validation rules so operators can interpret results in context.
- Genie messages are processed asynchronously and shown when complete; the current integration does not stream model tokens.

### How I approached this as a `Forward Deployed Engineer`

1. I started with the operator workflow: a floor manager needs a holistic case queue, visible review status, and case details that update immediately when selecting another case. I used that workflow to shape the dashboard before adding model calls.

2. I then connected the interface to the operational data model—support cases, issues, orders, human reviews, and validation rules—and kept `case_id` as the unit of work. As feedback arrived, I iterated on the experience: simplifying the navigation, moving the assistant into the top bar, and adding an explicit AI evaluation action for pending cases.

3. I treated model output as a suggestion rather than a decision. I added structured response validation, policy evidence checks, source-fact revalidation, clear error handling, and human review. When the SQL warehouse rejected writes in read-only mode, I adapted the prototype to persist validated AI results in a local JSON file instead of weakening the warehouse's access controls. The Genie assistant extends the same operator-first approach from individual case drafting to broader operational insights.

This is an iterative case-study implementation, not a claim of production readiness. In a production deployment I would move local JSON persistence to an approved durable store, establish identity-aware access and audit/retention policies, validate the Genie integration with the final token scopes, and evaluate answer quality with operations users before expanding automation.

### Setup and run

Use Python 3.10 or later:

```text
python -m pip install -r requirements.txt
```

Configure `.env` locally using `.env.example` or `python setup_env.py`. The dashboard needs `APP_DATABRICKS_HOST`, `APP_DATABRICKS_TOKEN`, and `APP_DATABRICKS_SQL_WAREHOUSE_ID`, plus optional catalog/schema settings. The token must be allowed to read the source tables and use the SQL warehouse. Model evaluation also requires the model gateway permission; Genie chat requires the `genie` scope and Genie space access. Never commit `.env`.

Run the app:

```text
python web_server.py
```

Open `http://127.0.0.1:8000`. **Refresh cases** rereads the catalog. Select a pending case and choose **Evaluate with AI** to create or refresh its draft. The assistant bar opens the Genie chat panel.

### Databricks deployment

The GitHub Actions workflow in `.github/workflows/onmerge.yml` deploys the app when a commit reaches `main`. Configure a GitHub environment named `production` with these secrets:

- `APP_DATABRICKS_HOST` — workspace URL (also used by the app's `app.yaml`).
- `DATABRICKS_TOKEN` — deployment identity token with permission to deploy the app and update the secret scope.
- `APP_DATABRICKS_TOKEN` — a Databricks personal access token with the app's SQL, Genie, and AI Gateway permissions.

Before the first deployment, create the `meridian_app` Databricks secret scope, grant the deployment identity write access, and store/bind `app_databricks_token` as a readable secret resource on the app with resource key `model-token`. The workflow keeps that secret synchronized from GitHub. GitHub environment variables are available to Actions, not to the running Databricks app; define runtime configuration in `app.yaml`. Keep the SQL warehouse and Genie resources attached to the app; `app.yaml` maps the warehouse resource to `APP_DATABRICKS_SQL_WAREHOUSE_ID`, references the secret resource with `valueFrom`, and supplies the explicit web-server command and health check. If the warehouse resource uses a custom key, use that key in `valueFrom`.

### Demo

![Animated walkthrough of the Meridian case operations dashboard](./demo.gif)

The recording uses synthetic cases and a simulated AI response; it does not connect to Databricks or call a model.

### CLI and tests

The CLI accepts case IDs from `cases.json`:
```text
python app.py --case C1
python app.py --case C2 --offline-demo
python app.py --case C3 --simulate-timeout
```

Run the tests:

```text
python -m pytest -q test_app.py test_setup_env.py test_web_server.py test_databricks_data.py test_ai_review_store.py test_genie_client.py
```
