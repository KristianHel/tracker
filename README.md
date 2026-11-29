# TGR-WRT Vehicle Status V3.1.1

A complete, in-place replacement for the working V3 GitHub/Render application.
It serves both the team viewer and vehicle-phone interface from one Render web
service and uses separate tracker and viewer access tokens.

## Important: this is the complete package

After extracting the ZIP, the application root must contain:

```text
server.py
requirements.txt
render.yaml
runtime.txt
Procfile
public/
tests/
README.md
UPGRADE_FROM_V3.md
DEPLOYMENT_CHECKLIST.md
```

If GitHub shows only `server.py`, `requirements.txt` and four files under
`public/`, the manual-update bundle (or the wrong staging folder) was used.
Do not upload the outer extracted folder as a nested repository directory.
`server.py` must be at the repository root.

## Existing Render service

The update does not rename or replace these environment variables:

- `TRACKER_TOKEN`
- `VIEWER_TOKEN`
- `MAPTILER_KEY`

Keep their current Render values. Do not create a new service and do not apply
the Blueprint to the working service. The included `render.yaml` is for a clean
rebuild or disaster recovery.

The server is compatible with the normal V3 start command:

```text
python server.py
```

It also exposes `server:app` for an existing Uvicorn start command.

## Local verification

```bash
python -m venv .venv
. .venv/bin/activate                 # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python server.py
```

Open `http://localhost:10000`. Development defaults are `viewer` and `tracker`
only when the matching environment variables are absent. Always set strong
Render tokens in production.

Run tests:

```bash
pip install -r requirements-dev.txt
pytest -q
```

## Operational notes

- Runtime route, alert and incident state is in memory and resets when Render
  restarts. Browser preferences remain in local storage.
- The microphone reports a relative 0-100 activity level, not calibrated dBA.
  A managed phone or Edge policy can deny microphone/motion access; GPS and
  crew messaging continue.
- Browser sensor access needs HTTPS and user permission.
- Battery is hidden when the browser does not expose the Battery Status API.
- `MAPTILER_KEY` is returned to the browser because MapTiler raster tiles are
  requested by the browser. Restrict the key to the deployed hostname in the
  MapTiler account.
