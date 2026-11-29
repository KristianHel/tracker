# TGR-WRT Vehicle Status V3

A deployable, browser-only rally vehicle-status prototype. It preserves the working V2 architecture (aiohttp WebSockets, MapTiler/Leaflet, Render, token authentication, reconnecting GPS relay, route synchronization, ZERO/New Session, temporary history and CSV/GPX exports) and adds the agreed V3 crew, service and incident workflow.

## Included

- Map-focused team-PC view and large-button phone view.
- Existing MapTiler streets-v4 integration and Finland default extent.
- 48 px Toyota-mark vehicle marker with GPS heading.
- PC-defined, semi-transparent green **SERVICE** circle (20 m default diameter), confirmation delay, hysteresis and green arrival/departure notifications.
- Phone connection/GPS traffic-light bar, 0.4-second hold SOS and CREW OK buttons, last-message delivery state and technical telemetry below.
- Distinct crew SOS (blinking red) and possible incident (solid red) alerts in the top-left without covering the vehicle; permanent incident pin and Locate Vehicle.
- Server delivery acknowledgement separate from **TEAM ACKNOWLEDGEMENT**.
- Separate Team Acknowledge, Mute and Resolve actions; unresolved events remain active. An acknowledged SOS leaves the main alert after 60 seconds but stays in the side list until resolved.
- Message IDs, client retries and server-side deduplication.
- Optional Battery Status API, microphone activity (relative dBFS) and DeviceMotion acceleration monitoring.
- Configurable monitoring thresholds, service geometry and synthesized alarm/info sounds in popups.
- Temporary in-memory events, sessions and route history. Nothing is written to a database.

## Brand asset note

The package includes compact local vector TGR-WRT and Toyota-style marker artwork so deployment has no logo CDN dependency. Before operational/public use, replace those files with the current, approved official brand assets supplied by the rights holder if exact brand-standard artwork is required.

## Important safety limits

This is an experimental monitoring aid, **not a replacement for official rally safety, emergency, radio or tracking systems**. Browser sensor availability depends on the phone, Edge version and company policy. A locked/backgrounded browser may suspend GPS, microphone, motion, WebSocket or sound. Microphone values are relative dBFS and are not calibrated dBA. DeviceMotion-based incident detection can produce false positives and false negatives.

## Render deployment

1. Create a new Git repository and copy this whole folder into it.
2. Commit and push all files.
3. In Render, create a **Blueprint** from the repository. `render.yaml` defines the web service, health check and generated secrets.
4. After the first deployment, open the Render service **Environment** page and copy the generated `TRACKER_TOKEN` and `VIEWER_TOKEN` values.
5. Open the service URL. Use the tracker token on the rally phone and viewer token on the team PC. Use the same room on both.
6. Rotate any token that has appeared in a screenshot or chat.

Existing Render service alternative:

- Build command: `pip install -r requirements.txt`
- Start command: `python app.py`
- Health check: `/healthz`
- Required secrets: `TRACKER_TOKEN`, `VIEWER_TOKEN`
- Optional values: `HISTORY_LIMIT=5000`, `SESSION_HISTORY_LIMIT=10`, `EVENT_LIMIT=500`, `MAX_ACCURACY_M=75`, `STATIONARY_SPEED_MPS=1.5`, `MAX_PLAUSIBLE_SPEED_MPS=120`

## Local run

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
export TRACKER_TOKEN='replace-with-a-long-random-value'
export VIEWER_TOKEN='replace-with-another-long-random-value'
python app.py
```

Open `http://localhost:3000`. Browser geolocation/microphone permissions generally work on localhost; production must use HTTPS (Render provides it).

## Operation

1. On the PC, open **Settings** and configure sounds and monitoring.
2. Select **Set service**, then click the service centre on the map. The real-world circle diameter defaults to 20 m.
3. On the phone, keep the page visible. Open its settings and press **Enable microphone and motion sensors** if those features are wanted. Sensor permission requires a crew gesture.
4. SOS/CREW OK sends after a continuous 0.4-second hold. The phone first shows server delivery, then Team Acknowledgement only after a team operator presses that action.
5. Acknowledge means “seen”; it does not resolve the event. Mute silences the repeated team alarm. Resolve is the explicit closing action.
6. Use **ZERO / New session** to move the current route to temporary session history. Export the selected live/history route as CSV or GPX.

## Verification

```bash
python -m py_compile app.py
python -m unittest -v
node --check public/launcher.js
node --check public/tracker.js
node --check public/viewer.js
```

The package contains no database or permanent storage. Render restarts erase all server-side routes, service configuration, events and acknowledgements, as agreed for this prototype.
