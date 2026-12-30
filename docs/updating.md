# Updating

```bash
git pull
conda run -n ngs-tracker python -m pip install -r requirements.txt
```

Always run the second command, even if you don't expect new requirements: it takes a few seconds, and the app does not start if one is missing.

Then restart the server. Database schema migrations are applied automatically on startup — no manual steps are needed.

If your workflows use the `ngs_tracker` client, update it in their environments too, see [REST API](api.md#snakemake--using-the-ngs_tracker-client-recommended).
