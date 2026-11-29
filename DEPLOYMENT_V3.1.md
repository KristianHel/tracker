# TGR-WRT Vehicle Status V3.1 — targeted replacement

This package keeps the working V3 architecture: `app.py`, the existing three HTML pages, separate launcher/tracker/viewer JavaScript, shared CSS, aiohttp WebSockets, MapTiler/Leaflet, Render configuration, in-memory sessions/history/events, and the original SVG assets.

## Replace these files in GitHub

Upload the files at the same repository paths, preserving the folder layout:

```text
app.py
Dockerfile
requirements.txt
render.yaml
public/
  index.html
  launcher.js
  styles.css
  tgr-wrt-wordmark.svg
  toyota-mark.svg
  track.html
  tracker.js
  view.html
  viewer.js
```

`requirements.txt`, `render.yaml`, `Dockerfile`, `launcher.js`, and both SVG assets are included as complete replacement files even though their working behavior/content did not require a V3.1 architecture change.

## Safest GitHub web upload

1. Open the repository root on the existing deployment branch (normally `main`).
2. Use **Add file → Upload files** and upload the four root files: `app.py`, `Dockerfile`, `requirements.txt`, and `render.yaml`.
3. Open the existing `public` folder.
4. Use **Add file → Upload files** and upload all nine files from this package's `public` folder.
5. Commit once with a message such as `TGR-WRT Vehicle Status V3.1 targeted update`.
6. Do not rename files, add an extra top-level folder, replace `app.py` with `server.py`, or change the existing Render service/environment variables.

## Render

The supplied `render.yaml` keeps the existing service name, Python runtime, health check, start command, generated tracker/viewer tokens, and history limits. If the repository is already connected with auto-deploy, the GitHub commit should trigger the normal deployment. No live deployment was changed while preparing this package.

Check the Render log for:

```text
Running 'python app.py'
```

Then verify `/healthz` returns JSON with `"ok": true`.

## Post-deploy checks

1. Open the start page and confirm the title shows **V3.1**.
2. Open one phone and one viewer with the same room and their existing tokens.
3. Confirm GPS, route history, MapTiler tiles, service-area definition, ZERO/new session, history, and export still work.
4. Send **CREW OK**. Confirm the phone sounds a short two-tone confirmation, the viewer shows the timestamp and `UNACK`, and Team Acknowledgement makes the phone message panel blink green.
5. Repeat for **SOS** and confirm the alarm stays separate from acknowledgement/resolution.
6. Request crew status, answer on the phone, and confirm the request clears after about two seconds.
7. In viewer settings, select every vehicle preset and save. Confirm all viewers show the same coloured circle and centred initials.
8. Trigger or use a test incident, open its marker, delete only that marker, and confirm the event/alarm is unchanged.
9. Change an alarm or information sound selection and use the corresponding test button before saving; it must play the currently selected option.
10. On the managed S24 Edge browser, open Phone Settings and use **Enable / retry microphone and motion**. Read the displayed diagnostic if company policy blocks access.

## Local verification (optional)

With Python 3.12:

```bash
python -m pip install -r requirements.txt
python -m unittest -v test_v31.py
python -m py_compile app.py
node --check public/launcher.js
node --check public/tracker.js
node --check public/viewer.js
```

The application remains an experimental monitoring aid, not a replacement for official rally safety or emergency communications.
