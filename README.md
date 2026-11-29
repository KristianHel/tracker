# Rally Live Tracker V2

A browser-only live GPS tracker for a phone in a rally car and a PC live map. The Samsung S24 opens a web page and sends GPS fixes over 4G; the PC opens a second page and follows the route on MapTiler.

## V2 changes

- **Automatic WebSocket recovery** on both phone and PC, with exponential backoff.
- **Browser wake-up recovery** on `visibilitychange`, `pageshow`, focus, and network return.
- **Heartbeat/watchdog**: application heartbeats every 10 seconds plus WebSocket ping/pong; stale connections are replaced after 30 seconds.
- **Incremental route synchronization** using session IDs and point sequence numbers. A resumed PC asks only for missed points; it falls back to the available full route if its sequence is too old.
- **ZERO / New session** archives the current route in memory, clears counters, and continues phone tracking.
- **Temporary history** of the last 10 sessions by default. Nothing is written to disk or a database.
- **Connection freshness**: green LIVE at 0–5 seconds, yellow DELAYED at 5–15 seconds, red OFFLINE after 15 seconds.
- **GPS filtering** for poor accuracy, low-speed stationary drift, and implausible jumps.
- **GPX and CSV export** for the live or selected history route.
- **Idempotent phone queue**: up to 2,000 unacknowledged positions are retried without creating duplicates.

The phone GPS acquisition remains `watchPosition()` with high accuracy, `maximumAge: 0`, and the existing browser-driven update rate.

## Deploy on Render

The existing Render service can continue to deploy this repository.

Required environment variables:

| Name | Purpose | Recommended value |
|---|---|---|
| `TRACKER_TOKEN` | Authenticates phone pages | A long random secret |
| `VIEWER_TOKEN` | Authenticates PC viewers | A different long random secret |
| `HISTORY_LIMIT` | Maximum accepted points per session | `5000` |
| `SESSION_HISTORY_LIMIT` | Number of previous in-memory sessions | `10` |
| `PORT` | HTTP port; Render normally supplies this | `3000` locally |

Optional filter tuning:

| Name | Default | Meaning |
|---|---:|---|
| `MAX_ACCURACY_M` | `75` | Reject fixes with worse reported accuracy |
| `STATIONARY_SPEED_MPS` | `1.5` | Below this speed, tiny movement can be treated as drift |
| `MAX_PLAUSIBLE_SPEED_MPS` | `120` | Reject large jumps faster than 432 km/h |

`render.yaml` and `Dockerfile` are included. Render redeploys automatically after a push when auto-deploy is enabled.

## Use

1. Open the Render HTTPS URL on both devices.
2. On the Samsung S24 choose **Phone tracker**, enter room `rally` and `TRACKER_TOKEN`, then press **Start tracking**.
3. Allow precise location. Keep Chrome visible, the screen awake, and the phone on reliable power.
4. On the PC choose **PC live map**, enter the same room and `VIEWER_TOKEN`.
5. Use **ZERO / New session** to reset the route without touching the phone. The route just ended appears under **History**.
6. Select a session and use **Export GPX** or **Export CSV** if needed.

## Reliability behavior

- The server stores each room's current route and prior sessions in RAM.
- Every accepted route point gets a monotonically increasing sequence number within its session.
- On reconnection or tab wake-up, the viewer sends its current session ID and last sequence number. The server returns only newer points.
- If the service restarted, the session ID changes and the viewer replaces its old in-browser route with the server's current route.
- GPS freshness uses the time the server last received a valid GPS update, not merely whether a WebSocket looks open. A stationary point can be filtered from the trail while still keeping LIVE green.
- Phone positions remain queued until the server acknowledges their client ID. Resending the same client ID is safe.

## In-memory history limitations

History intentionally does **not** survive:

- a Render restart or redeploy;
- a free-instance sleep/cold start that replaces the process;
- process crashes.

Each session retains at most `HISTORY_LIMIT` accepted points. When full, oldest points fall out of memory and synchronization reports that the route was truncated.

## Local run and checks

```bash
python -m pip install -r requirements.txt
TRACKER_TOKEN=test-tracker VIEWER_TOKEN=test-viewer python app.py
```

Open `http://localhost:3000`.

Run validation:

```bash
python -m unittest discover -s tests -v
node --check public/tracker.js
node --check public/viewer.js
```

## Security notes

- Use different long tokens for tracker and viewer roles.
- Treat the URL as sensitive because the current interface carries the token in its query string.
- The Content Security Policy permits this app, Leaflet from unpkg, and MapTiler tiles only.
- The MapTiler browser key is intentionally visible to clients. Restrict it to the Render hostname in MapTiler.
