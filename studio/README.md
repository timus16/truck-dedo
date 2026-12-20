# Truck Dede studio/dashboard service

FastAPI service (host port **8005**) that lets operators upload vehicle images +
price details, generate channel-specific AI sales pitches (WhatsApp, Facebook,
Instagram, generic), publish them (real WhatsApp via Cloud API; social auto-publish
only when Meta credentials are configured, otherwise copy-only drafts), and watch a
live SSE ops feed in the dashboard. AI reply drafting + send inside WhatsApp
conversations is also included.

## Run (local)

```powershell
pip install -e ./shared
pip install -r studio/requirements.txt
cd studio
uvicorn app.main:app --host 0.0.0.0 --port 8005
```

Dashboard: http://localhost:8005/dashboard

