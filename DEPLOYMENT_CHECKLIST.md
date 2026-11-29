# Deployment checklist

## Repository layout

- [ ] `server.py` is in the GitHub repository root.
- [ ] `public/index.html`, `public/app.css`, `public/app.js` and
      `public/toyota-emblem.png` exist.
- [ ] No extra `TGR-WRT-Vehicle-Status-V3.1-complete/` nesting exists in GitHub.
- [ ] `requirements.txt` is in the repository root.

## Render settings to preserve

- [ ] Existing service and hostname retained.
- [ ] Build command: `pip install -r requirements.txt`.
- [ ] Start command: `python server.py` (or existing `uvicorn server:app ...`).
- [ ] `TRACKER_TOKEN` unchanged.
- [ ] `VIEWER_TOKEN` unchanged.
- [ ] `MAPTILER_KEY` unchanged.
- [ ] Root Directory blank unless the working V3 uses one.

## Functional smoke test

- [ ] `/health` reports `ok: true` and version `3.1.1`.
- [ ] Viewer authenticates with viewer token.
- [ ] Phone authenticates with tracker token.
- [ ] GPS, route, speed and heading update.
- [ ] CREW OK round-trip and Team Acknowledgement pass.
- [ ] SOS round-trip, alarm, incident marker and acknowledgement pass.
- [ ] Request Status clears after a response.
- [ ] Service circle can be set and removed.
- [ ] Sound choices play the currently displayed selection.
- [ ] Phone fits without page scrolling at 384 x 824.
