# TGR-WRT Vehicle Status V4.1

Complete replacement package built directly on the working V4 project and retaining its aiohttp/WebSocket architecture.

> **Safety:** This browser application is a supplementary monitoring aid. It does not replace official rally safety, radio, emergency, or event-control procedures. Delivery cannot be guaranteed when a browser is suspended, a phone is locked, or network service is unavailable.

## Included V4 features

- Multi-stage KML, KMZ and GPX import with per-route selection, rename, show/hide, zoom, remove and reimport.
- Stage START/FINISH markers, route length, selected-stage highlighting, independent proximity settings and one-alert-per-approach hysteresis.
- Full-screen phone **STOP CAR** command with separate server delivery, crew acknowledgement, team acknowledgement, five-second return, repeat emphasis and explicit team resolution.
- Separate TRIP, SESSION, TODAY and TOTAL mileage; ZERO and named NEW SESSION controls.
- Automatic UTC daily allocation, session summaries, editable report inclusion/name/delete controls, CSV export and PDF generation.
- Browser mileage backup plus SQLite ledger. The last-known position, stationary timer, map quick controls and pre-event system check are included.
- Existing GPS filtering, MapTiler map, service geofence, SOS/CREW OK acknowledgement, incident detection, route/history sync, authentication, sound settings and reconnection behavior remain in the same architecture.

## V4.1 corrections

- Fixed phone GPS-age display: ordinary position acknowledgements no longer replace it with “Server confirmed”.
- Restored SOS and CREW OK vibration feedback and changed the two phone buttons to equal width.
- Added a fixed phone crew-status-request area with timestamp, sound and vibration; its appearance does not move other controls.
- Moved all active PC banners into a fixed overlay beside the right panel. The right-panel Notifications area is history-only and independently scrollable.
- Enlarged the right-panel vehicle data and moved Duration, Max speed and Points below Service.
- Replaced the duplicate Follow checkbox with a fixed toolbar Follow button: green means active and dragging the map disables it.
- Separated the Leaflet zoom control from the boxed map toolbar.
- Added visible vehicle-colour presets and Streets, Outdoor and Satellite Hybrid map-style choices.
- Changed new-stage START and FINISH proximity defaults to 50 m.

## Repository layout

```text
app.py
Dockerfile
requirements.txt
render.yaml
README.md
public/
  index.html
  launcher.js
  track.html
  tracker.js
  view.html
  viewer.js
  styles.css
  tgr-wrt-wordmark.svg
  toyota-mark.svg
tests/
  test_v4.py
```

## Verify locally

Python 3.12 is recommended.

```bash
python -m venv .venv
. .venv/bin/activate                 # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
python app.py
```

Open `http://localhost:10000`. The default development tokens are `change-me-tracker` and `change-me-viewer`; never use those defaults in a deployed service.

## Upload to the existing GitHub repository

1. Back up the current repository with **Code → Download ZIP**.
2. Extract this V4.1 package locally.
3. In the existing repository, replace the root files with the root files from this package.
4. Replace the contents of the existing `public/` folder with this package's `public/` files. Keep the folder itself.
5. Add `README.md`, `.gitignore`, and `tests/`.
6. Commit the changes. Do **not** create a second Render service and do not change the existing `TRACKER_TOKEN` or `VIEWER_TOKEN` values.
7. Wait for the existing Render auto-deploy, then use the checklist below.

The supplied `render.yaml` intentionally retains the existing service identity and environment-variable model. If your existing service already deploys from this repository, do not apply the Blueprint again.

## Mileage persistence

V4 uses two layers:

1. The team browser stores a room-specific mileage backup and restores a newer backup after a server restart.
2. The server stores the same ledger in SQLite at `MILEAGE_DB_PATH` (default `data/mileage.sqlite3`).

For server-side persistence across Render restarts, mount a Render persistent disk and set:

```text
MILEAGE_DB_PATH=/var/data/mileage.sqlite3
```

Without a mounted disk, the browser backup still restores mileage when the same team browser reconnects. Do not clear that browser's site data during an event week. For stronger operational resilience, use the mounted-disk option and export mileage CSV periodically.

## Post-deployment verification

1. **Launcher/authentication:** Open the team PC and vehicle phone with the existing room and tokens.
2. **GPS:** Confirm green server/phone/GPS indicators and movement on the map.
3. **Existing alerts:** Send CREW OK and SOS; acknowledge each on the PC and confirm the phone's green acknowledgement feedback.
4. **Service:** Confirm the existing service circle, arrival/departure behavior and map quick control.
5. **Stages:** Import one KML, KMZ and GPX sample; select routes, rename, show/hide, zoom, reimport and remove one stage. Test START and FINISH proximity independently.
6. **STOP CAR:** With the car safely stationary, send STOP CAR. Verify delivery, crew acknowledgement, team acknowledgement, five-second phone return and explicit resolution. Repeat the command once to verify renewed emphasis.
7. **Mileage:** Drive a short safe test, press ZERO, create a named session, verify TRIP/SESSION/TODAY/TOTAL behavior, edit report rows, and export CSV/PDF.
8. **Restart:** Restart the service and verify that mileage restores from SQLite or the team-browser backup. Reimport temporary stages as expected.
9. **Phone constraints:** Test Edge on the actual managed Samsung S24 with screen lock/background behavior. Browser suspension can prevent GPS, sound and STOP CAR delivery.
10. **V4.1 layouts:** Trigger several active alerts, verify that the PC right-panel data and controls do not move, and verify that the phone crew-request area does not move SOS, CREW OK or telemetry.
11. **Map controls:** Verify Follow active/inactive colours, manual-drag disabling, one-time Vehicle/Service/fit actions, separated zoom buttons and all three map styles.

## Operational notes

- Stage definitions remain in server memory by design; keep the original route files available.
- Daily mileage is allocated using UTC in this package. If the rally requires a different midnight boundary, set the operating process accordingly before the event.
- Route and event history remain bounded by the existing `HISTORY_LIMIT`, `SESSION_HISTORY_LIMIT`, and `EVENT_LIMIT` settings.
- The MapTiler URL and key are preserved from the supplied working baseline.
