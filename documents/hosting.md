# Synthetic reviewer demo

Use only fictional policies and drafts. The app sends text to the web service for checking. The app keeps session state in memory and does not write inputs to a database. Host infrastructure may retain request metadata. Exports contain submitted text and remain on the reviewer's device.

## Local rehearsal

Use Python 3.11 or 3.12 in a clean environment.

```sh
python -m pip install -r requirements-ops.txt
python -m unittest discover -s tests
python evaluate.py
python -m uvicorn public_demo:app --host 127.0.0.1 --port 8770 --workers 1 --limit-concurrency 32 --no-access-log
```

Visit [the demo](http://127.0.0.1:8770/). To repeat the browser checks, install Chrome, Node 24 and the packages from the [workflow](../.github/workflows/checks.yml). Run `python ui_smoke.py`. It starts its own temporary server and generates desktop and mobile PNGs in this directory.

## Render

1. Publish the reviewed repository and check the Actions run. Open the screenshot artifact and inspect both sizes.
2. In Render, create a Blueprint from the repository's main branch using [render.yaml](../render.yaml). Verify the free plan before applying. No database, credentials or persistent disk are required.
3. Use one instance and one worker. Process-local sessions will disappear on restart or redeploy. Never substitute the authenticated API or offline launcher.
4. Open the assigned HTTPS address. Verify that `/healthz` returns the JSON value `{"ok":true}`. Check for the synthetic-data notice, run the README example, open a second private window and verify it starts with the sample. Confirm that the first tab's custom policy remains unchanged. Share the assigned URL only after verification.
5. If checks fail, suspend the service or restore the last verified commit. Restarting clears all sessions.

## Limits

The application allows 64 live sessions, 24 new sessions per minute globally, 90 posts per session per minute and three concurrent evaluations. At capacity, wait and retry. There is no identity verification. One caller can exhaust the shared allowance. Apply traffic controls at the hosting edge before promoting the demo broadly.

Sessions expire after 15 minutes without activity. Version polling does not extend them. Cleanup runs every 30 seconds and on requests. A refresh starts a new session. Each session retains up to 32 check records with 64 corrections each. Requests are capped at 64 KiB. Policies allow 12,000 characters and 300 statements. Drafts allow 5,000 characters and 100 statements.

This demo does not establish production readiness. See the [release gates](release.md).
