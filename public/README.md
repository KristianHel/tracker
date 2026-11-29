# TGR-WRT Vehicle Status V3.1.1

A complete, Render-deployable live vehicle-status application for one vehicle phone and one or more team viewers.

## Repository root

Upload the **contents of this folder** to the GitHub repository root. GitHub must show `server.py`, `requirements.txt`, `render.yaml`, `Procfile`, `public/` and `tests/` directly at the top level. Do not upload an extra enclosing folder.

## Features

- Live phone GPS, speed, heading, accuracy, route and data freshness over WebSocket.
- MapTiler raster map when `MAPTILER_KEY` is set; OpenStreetMap fallback otherwise.
- Dependency-free local map runtime (no map JavaScript CDN is required).
- Service-area placement from the team viewer, adjustable diameter, hysteresis, confirmation delay, translucent circle and external label.
- Vehicle states: offline/stale, in service, moving, stopped and alarm.
- Optional relative microphone activity, impact detection, battery and screen wake lock.
- 0.4-second hold buttons for SOS and CREW OK.
- Server delivery confirmation, retry-safe client IDs and explicit Team Acknowledgement for every SOS and CREW OK.
- Blinking crew SOS versus solid automatic incident alerts; map remains visible.
- Persistent incident locations, each removable independently of acknowledgement/resolution.
- Seven initials markers: EE, OS, SP, TK, OI, KR and grey custom.
- Sound enable control, separate notification/alarm choices and tests that use the currently displayed choice before saving.
- Status request clears after either crew response; CSV/GPX export; New Session retains service/settings/vehicle identity.
- Responsive team view and a 384 × 824 single-screen vehicle-phone view.

## Environment variables

| Variable | Required | Purpose |
|---|---:|---|
| `TRACKER_TOKEN` | Yes in production | Vehicle-phone login token |
| `VIEWER_TOKEN` | Yes in production | Team-viewer login token |
| `MAPTILER_KEY` | Recommended | MapTiler raster tiles; OSM is used if blank |
| `PORT` | Render sets it | HTTP port; local default is `10000` |
| `MAX_HISTORY_POINTS` | No | In-memory route cap; default `10000` |

When token variables are absent, local development uses `tracker-demo` and `viewer-demo`. Never use those defaults operationally.

## Local run

```bash
python -m venv .venv
. .venv/bin/activate                 # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python server.py
```

Open `http://localhost:10000`. Use two tabs: Team monitoring with `viewer-demo`, Vehicle phone with `tracker-demo`.

## Tests

```bash
python -m compileall -q server.py tests
node --check public/app.js
node --check public/vendor/minimap.js
pytest -q
```

## Important operating limits

This is a monitoring aid, not a certified safety, emergency-call or crash-detection system. Browser microphone readings are relative percentages, not calibrated dBA. GPS, microphone, motion, battery and background operation depend on the phone, browser, HTTPS and company policy. State is held in server memory and resets when the Render instance restarts. Use operational procedures and approved safety systems for real incidents.

The included emblem was derived from the image supplied for this project. Confirm current rights-holder approval and brand guidelines before formal or public use.
