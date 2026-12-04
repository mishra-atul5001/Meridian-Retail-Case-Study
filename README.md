# Meridian Retail Case Operations

The local dashboard gives operations engineers a read-only, paginated view of the Unity Catalog case data. It joins support cases, issue records, orders, and the latest human review, and displays the actual `PENDING`, `APPROVED`, or `REJECTED` case review status. The dashboard does not write to the source tables or invoke the draft model. Drafts and classroom fixtures remain available through the CLI.

## Setup

Use Python 3.10 or later. From this folder, install the dependencies:

```text
python -m pip install -r requirements.txt
```

Configure Databricks credentials in the project-local `.env`. If needed, run `python setup_env.py` to enter the workspace URL, access token (hidden input), and model service. The script does not display the token. Alternatively, copy `.env.example` to `.env` and fill in the values locally. Never commit `.env`.

The dashboard reads `APP_DATABRICKS_HOST`, `APP_DATABRICKS_TOKEN`, and `APP_DATABRICKS_SQL_WAREHOUSE_ID`, plus optional `APP_DATABRICKS_CATALOG` and `APP_DATABRICKS_SCHEMA` values. The configured token needs permission to use the SQL warehouse and read the catalog tables. These settings are separate from `APP_DATABRICKS_MODEL`, which the CLI uses for draft generation. Environment variables take precedence over `.env`.

## Run the dashboard

```text
python web_server.py
```

Open `http://127.0.0.1:8000` in your browser. The server binds to localhost only. **Refresh cases** rereads the catalog tables. Case-type and review-status filters and pagination run against Databricks; the summary shows full-table status counts. The page also displays active validation rules and flags extracts older than 24 hours (rule VR-008). The read path uses the Databricks SQL Statement Execution API and does not require the separate Unity Catalog metadata API scope.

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