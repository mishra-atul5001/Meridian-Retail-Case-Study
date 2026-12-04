# Meridian Retail Case Operations

The local dashboard gives operations engineers a paginated view of Unity Catalog case data. It joins support cases, issue records, orders, and the latest human review, and displays the actual `PENDING`, `APPROVED`, or `REJECTED` case review status. Source tables are not modified. On request, a pending case can be evaluated by the configured model; validated AI results are saved by `case_id` to the local `ai_review_results.json` file and shown in the dashboard. The generated JSON is gitignored because it may contain case-derived information. Drafts and classroom fixtures remain available through the CLI.

## Demo

![Animated walkthrough of the Meridian case operations dashboard](./demo.gif)

This recording uses synthetic case data and a simulated AI response; it does not connect to Databricks or call an AI model.

## Setup

Use Python 3.10 or later. From this folder, install the dependencies:

```text
python -m pip install -r requirements.txt
```

Configure Databricks credentials in the project-local `.env`. If needed, run `python setup_env.py` to enter the workspace URL, access token (hidden input), and model service. The script does not display the token. Alternatively, copy `.env.example` to `.env` and fill in the values locally. Never commit `.env`.

The dashboard reads `APP_DATABRICKS_HOST`, `APP_DATABRICKS_TOKEN`, and `APP_DATABRICKS_SQL_WAREHOUSE_ID`, plus optional `APP_DATABRICKS_CATALOG` and `APP_DATABRICKS_SCHEMA` values. The configured token needs permission to use the SQL warehouse and read the source tables. AI evaluation uses the configured model and writes results to the local JSON file, so it does not require Databricks write permissions. These settings are separate from `APP_DATABRICKS_MODEL`, which selects the model for case evaluations and CLI drafts. Environment variables take precedence over `.env`.

## Run the dashboard

```text
python web_server.py
```

Open `http://127.0.0.1:8000` in your browser. The server binds to localhost only. **Refresh cases** rereads the catalog tables. Case-type and review-status filters and pagination run against Databricks; the summary shows full-table status counts. The page also displays active validation rules and flags extracts older than 24 hours (rule VR-008). Select a pending case and choose **🤖 Evaluate with AI** in the details panel to create or refresh its saved review. Results are drafts for human review only; the app does not send customer messages or change support-case/human-review records. The read path uses the Databricks SQL Statement Execution API and does not require the separate Unity Catalog metadata API scope.

The top-bar assistant launcher opens the dashboard's chat panel. It remains a UI scaffold and does not send messages to a model until a chat model is selected and connected.

## CLI and classroom modes

The CLI remains available and accepts any case ID present in `cases.json`:

```text
python app.py --case C1
python app.py --case C2 --offline-demo
python app.py --case C3 --simulate-timeout
```

`--offline-demo` displays a labelled prerecorded synthetic result and makes no API call. `--simulate-timeout` makes no API call, clears the draft, and displays a manual fallback. The response validator checks structure and policy references; it does not establish that the draft's content is correct. A human must review each draft.

## Tests

Run the root application's tests with:

```text
python -m pytest -q test_app.py test_setup_env.py test_web_server.py test_databricks_data.py
```