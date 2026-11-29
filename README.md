# Rally Live Tracker

A browser-only live GPS prototype for a Samsung S24 in a moving car and a PC live map. No APK or phone installation is required.

## What it does

- The phone page uses `navigator.geolocation.watchPosition()` with high accuracy and forwards each fresh GPS fix immediately over a WebSocket.
- The server authenticates tracker and viewer roles with separate tokens, keeps an in-memory trail, and relays points live.
- The PC page shows an OpenStreetMap/Leaflet map, moving marker, speed in km/h, GPS accuracy, last update age, coordinates, and route trail.
- The phone page requests a screen wake lock and queues up to 2,000 points in memory during a short network outage, then uploads them in order after reconnecting.

## Important browser limitation

This is intentionally browser-only. Chrome controls how often GPS fixes arrive; JavaScript cannot force an exact 1-second interval. While moving, a high-accuracy Android fix is often delivered around every 1–2 seconds, and this prototype sends each new fix immediately. Chrome must remain visible and the screen must stay on. The wake-lock request helps, but it is not a substitute for the pre-rally test described below.

The website must be served over **HTTPS** for phone geolocation and wake lock. `localhost` is suitable only for development on the same machine.

## Files

- `app.py` — aiohttp HTTP/WebSocket service, token authentication, validation and trail history.
- `public/track.html` / `tracker.js` — Samsung S24 tracker.
- `public/view.html` / `viewer.js` — PC live map.
- `public/index.html` — role launcher; puts tokens in the URL fragment rather than the HTTP request.
- `render.yaml` — optional Render deployment blueprint.
- `Dockerfile` — deployment option for any Docker host.
- `tests/test_integration.py` — relay/history integration test.

## Recommended internet deployment: Render

The same steps work with another Python host that supports WebSockets and HTTPS.

1. Create a **private** GitHub repository and upload/push this project into it.
2. In Render, choose **New → Blueprint** and connect the repository. Render reads `render.yaml`.
3. Deploy the `rally-live-tracker` web service.
4. In the Render service dashboard, open **Environment** and copy the generated values for:
   - `TRACKER_TOKEN`
   - `VIEWER_TOKEN`
5. Open the Render service URL, for example `https://your-service.onrender.com`. Render supplies HTTPS automatically.
6. For a real rally, use an always-on/paid service plan rather than a service that can sleep or cold-start.

If configuring a generic Python host manually:

- Build command: `pip install -r requirements.txt`
- Start command: `python app.py`
- Health check: `/healthz`
- Required environment variables: `TRACKER_TOKEN`, `VIEWER_TOKEN`
- Optional: `HISTORY_LIMIT` (default 5000), `PORT` (host normally sets it)

Generate secrets locally if needed:

```bash
openssl rand -hex 24
openssl rand -hex 24
```

Use different results for tracker and viewer.

## Docker deployment

```bash
docker build -t rally-live-tracker .
docker run --rm -p 3000:3000 \
  -e TRACKER_TOKEN='your-long-tracker-secret' \
  -e VIEWER_TOKEN='your-different-viewer-secret' \
  rally-live-tracker
```

Place it behind an HTTPS reverse proxy when it is internet-accessible.

## Local development and tests

Requires Python 3.11 or newer.

```bash
python -m venv .venv
. .venv/bin/activate                 # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
TRACKER_TOKEN=track-test VIEWER_TOKEN=view-test python app.py
```

Open `http://localhost:3000` on the same PC. Run automated tests with:

```bash
python -m unittest discover -s tests -v
```

Do not use `http://<PC-LAN-IP>:3000` for the phone tracker: Android Chrome treats that as an insecure origin and will not provide production geolocation/wake-lock behavior. Deploy HTTPS first.

## Phone setup — Samsung S24

1. Put the phone in a secure, padded mount with a clear view through a window. Do not leave it loose in the car.
2. Connect reliable USB power. Avoid direct sun and hot enclosed areas.
3. Enable **Location** and turn off **Power saving** for the test/run.
4. Open the deployed HTTPS URL in Chrome.
5. Under **Phone tracker**, enter room `rally` and the `TRACKER_TOKEN`; tap **Open tracker**.
6. Tap **Start tracking**.
7. When prompted, allow location and select **Precise** location.
8. Confirm the page shows:
   - GPS status green
   - server status green
   - changing GPS fix time
   - a sensible accuracy value
   - wake lock active
9. Leave this page in the foreground. Do not press the power button, lock the phone, change apps, or switch Chrome tabs.
10. Set brightness low enough for power/heat, but keep the display on. The page requests a wake lock; still verify the display remains on during a stationary 15–30 minute rehearsal.

If Chrome previously received the wrong permission: Android **Settings → Apps → Chrome → Permissions → Location**, allow location while using Chrome and enable precise location. Menu labels can vary by Samsung software version or company policy.

## PC setup

1. Open the same deployed HTTPS base URL.
2. Under **PC live map**, enter the same room (`rally`) and `VIEWER_TOKEN`; tap **Open live map**.
3. Wait for **Phone tracker online** and the first GPS point.
4. Keep **Follow car automatically** selected for a moving map, or clear it to pan manually.
5. Use **Fit route** to show the whole trail or **Center car** to return to the marker.

Direct bookmarks are also possible (tokens after `#` are case-sensitive):

```text
Phone: https://YOUR-HOST/track.html#room=rally&token=TRACKER_TOKEN
PC:    https://YOUR-HOST/view.html#room=rally&token=VIEWER_TOKEN
```

Treat those bookmark URLs like passwords.

## Pre-rally acceptance test

Do this before putting the phone in a rally car:

1. Walk or drive a normal road test for at least 15–30 minutes.
2. Verify update age is usually around 1–2 seconds while moving. Short variation is expected because Chrome controls GPS callbacks.
3. Verify speed looks plausible and GPS accuracy is acceptable (open sky is normally better than inside a building).
4. Simulate a short mobile-data interruption. The tracker should show queued points and upload them after reconnecting. The PC remains on the last known point while offline.
5. Confirm the phone does not dim, lock, overheat, lose charging, or suspend Chrome.
6. Verify the deployment does not sleep and that the PC network remains stable.

## Security and data behavior

- Tracker and viewer use different server-side tokens. A viewer cannot submit points using the viewer token.
- Use a private repository, long random tokens, and HTTPS. Rotate both tokens after sharing a direct URL with the wrong person.
- The route is held in server memory only, up to `HISTORY_LIMIT` points per room. A server restart erases it.
- If the phone loses 4G, the PC cannot receive live updates. The tracker queues up to 2,000 browser-memory points while the page remains open; refreshing or closing the page loses that queue.
- This prototype tracks anyone carrying the phone. Use it only with proper authorization and inform affected people.

## Troubleshooting

| Symptom | Check |
|---|---|
| Location permission denied | Chrome location permission, Android Location, Precise location, HTTPS |
| GPS time not changing | Keep Chrome visible; move near a window/open sky; disable power saving |
| Authentication failed | Use the tracker token on the phone and viewer token on the PC; tokens are case-sensitive |
| Tracker online but no marker | Tap Start and wait for a high-accuracy fix; inspect the phone status message |
| Marker freezes | Check 4G, queue count, PC connection, host status, and whether Chrome was backgrounded |
| Speed briefly noisy at low speed | Browser speed can be missing; the page estimates it from consecutive GPS points |
| Map background missing | PC must reach OpenStreetMap tile servers and `unpkg.com`; check corporate filtering |

## Prototype boundaries

This design satisfies the no-APK constraint, but it cannot guarantee background/locked-screen tracking, exact 1–2 second callbacks, uninterrupted mobile coverage, or retention after a server restart. For safety-critical timing, competition timing, theft recovery, or guaranteed background operation, use an approved dedicated tracker or managed native app instead.
