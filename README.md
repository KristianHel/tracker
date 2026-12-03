# TGR-WRT Vehicle Status V4.4.1

Complete GitHub replacement package built directly from the verified V4.4 package. V4.4.1 makes only the targeted RADIO/BEACON phone-handler, offline-queue, client-cache, Google Earth marker-size and chase-camera corrections. The existing aiohttp/WebSocket tracker, phone and PC layouts, SOS/CREW OK behavior, MapTiler, alerts, stages, mileage and Render architecture are retained.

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

## V4.2 controlled corrections

- Fully blocks text selection, copy and long-press context menus on the phone SOS and CREW OK hold buttons while preserving the 0.4-second hold, vibration and sound behavior.
- Reduces Leaflet mouse-wheel zoom sensitivity by 50%; the +/− zoom controls are unchanged.
- Adds persistent, timestamped map markers for CREW OK as well as SOS and automatic incidents.
- Keeps incident markers after notification resolution and allows each marker to be deleted independently.
- Moves notification history to a dedicated **HISTORY** dialog with Locate, Delete marker, Delete history and confirmed Clear history controls. Active notifications cannot be deleted from history.
- Separates notification-history deletion from map-marker deletion.
- Persists imported stage definitions, incident/notification state, markers and an outstanding STOP CAR command to SQLite, with a same-browser backup for recovery after a service restart.
- Enlarges the three PC header status circles and labels without increasing the header height.
- Keeps monitoring, microphone/acceleration logic, sounds and the active-alert area unchanged.

## V4.2 targeted repair

- Restores the fixed lower-right mileage panel from V4.1: **TRIP, SESSION, TODAY, TOTAL, ZERO, NEW SESSION** with naming dialog, and **MILEAGE REPORT**.
- Removes the duplicate notification-history section from the sidebar while retaining the working **HISTORY** dialog and its existing controls.
- Uses Leaflet half-step wheel zoom (`zoomSnap: 0.5` with twice the normal wheel pixels per level), while leaving the +/− controls unchanged.
- Separates the stage revision and browser recovery path from notification/STOP CAR state so unrelated newer alerts cannot overwrite imported stages.
- Stores the room-specific stage backup in IndexedDB, with a localStorage fallback and migration from the earlier V4.2 browser snapshot.
- Restores only the stage snapshot after an ephemeral Render restart; this recovery cannot replace alerts, incident markers or STOP CAR state.
- Persists every stage import, reimport, rename, select, visibility, proximity or explicit removal operation with a distinct stage revision.

## V4.3 Google Earth Pro integration

- Adds authenticated, revocable, read-only KML Network Links with a target refresh interval of approximately two seconds.
- Displays the selected vehicle initials and colour, latest accepted/last-known GPS position and UTC GPS timestamp.
- Displays the current-session GPS trail in red, the selected stage route in blue, START/FINISH markers and the SERVICE boundary.
- Adds a **GOOGLE EARTH** dialog to the existing PC header. It creates and downloads a separate `TGR-WRT-Live.kml` link for each authorized viewer and lists active links for individual revocation.
- Stores only a SHA-256 digest of each share secret. A downloaded link is read-only and cannot access SOS, CREW OK, STOP CAR, settings, mileage or tracker controls.
- Adds Google Earth trail Show/Hide, ON by default. **ZERO GOOGLE EARTH TRAIL** starts a new displayed trail without deleting recorded GPS points or changing mileage, history or exports.
- Adds optional Google Earth camera following, OFF by default. When enabled, the refreshed feed includes a vehicle `LookAt`; Google Earth Pro controls the actual camera transition.
- Stores Google Earth share records and display settings in the existing SQLite file. Mount the same persistent Render disk already recommended for V4.2 to keep shares and settings across service restarts.

## V4.3.1 targeted Google Earth correction

- Replaces the remote Google icon dependency with a marker PNG generated and served by this application. The marker is a coloured circle with the selected vehicle initials embedded in white.
- Gives the live vehicle Placemark and Point stable IDs and explicit visibility.
- Removes the vehicle `TimeStamp` primitive that could place the refreshed marker behind Google Earth's time filtering; the UTC GPS timestamp remains in the description and ExtendedData.
- Downloads Network Links with **Fly to View disabled**, interval refresh retained at two seconds, and view-based refresh explicitly disabled. Panning, tilting, rotating or zooming therefore does not trigger a refresh or pull the camera back when Camera Follow is OFF.
- Uses a refreshed `NetworkLinkControl` LookAt only while Camera Follow is ON. Turning it OFF removes camera instructions from subsequent live responses while the vehicle marker and trail continue to refresh.
- Does not change GPS acceptance, the Google Earth trail, MapTiler, mileage, sessions, stages, alerts, STOP CAR, persistence, sharing or revocation.

## V4.3.2 targeted Google Earth chase-camera update

- Enlarges the coloured vehicle-initials marker from KML scale `0.75` to `2.75`, approximately 3.7 times the previous displayed diameter. The icon remains a constant screen-size marker and does not alter GPS coordinates or accuracy.
- Separates live map content from a dedicated chase-camera Network Link. The live marker, trail, stage and SERVICE layers always keep Fly to View disabled, so they cannot fit the complete KML content or take control of the camera.
- When **Camera following** is ON, the dedicated camera feed places the camera approximately 300 m behind the latest accepted vehicle position and looks along the smoothed vehicle heading with a 75-degree terrain tilt. Its approximately 482 m relative altitude is calculated to target useful visibility roughly 1,500 m ahead, subject to Google Earth Pro terrain and viewport behavior.
- Smooths accepted heading changes with a two-second exponential time constant, which gives approximately 4–6 seconds of settling without delaying the two-second vehicle-position refresh.
- Ignores new headings below 5 km/h and holds the last reliable heading. If GPS updates stop, the camera retains the last accepted position and heading; it resumes smoothly when accepted GPS data returns.
- When **Camera following** is OFF, the camera feed contains no `Camera` instruction. Manual pan, rotate, tilt and zoom therefore remain free while the marker and trail continue to refresh approximately every two seconds.
- Does not change the phone, monitoring, sounds, SOS/CREW OK, STOP CAR, stages, mileage, layouts, authentication, sharing or persistence.

## V4.4 RADIO / BEACON stage-equipment update

- Adds **+ RADIO** and **+ BEACON** buttons at the bottom of the existing vehicle-phone screen without adding a phone map or moving the SOS/CREW OK area.
- Captures the latest valid GPS coordinates, GPS timestamp and accuracy with a unique marker ID. A strong multi-pulse vibration confirms a successful local save.
- Stores unsent markers in IndexedDB with a localStorage mirror, survives a phone-page refresh, retries automatically after reconnection and removes a queued item only after server confirmation.
- Adds a small phone service worker so the already-open phone application shell can recover from a refresh while offline. Browser/managed-device policies still require testing on the Samsung S24.
- Numbers new points automatically as RADIO 01, RADIO 02, BEACON 01 and so on. Duplicate uploads are idempotent.
- Displays RADIO and BEACON with different colours on the PC map. The EQUIPMENT window supports Locate, Rename, Move and individual Delete.
- Persists equipment markers in the same SQLite operational state and same-browser recovery snapshot as stages, alerts and STOP CAR.
- Exports the selected stage, START/FINISH and all RADIO/BEACON markers as a self-contained KMZ with embedded marker icons for Google Earth.
- V4.4 originally reduced the Google Earth live vehicle marker to KML scale `0.62` (approximately 35–40 screen pixels); the V4.4.1 repair below supersedes that size.
- Leaves SOS/CREW OK, STOP CAR, monitoring, sounds, GPS filtering, mileage, stage controls and existing Google Earth sharing/camera behaviour unchanged.

## V4.4.1 targeted repair

- Rebinds RADIO and BEACON through a touch-safe pointer/click handler while suppressing the duplicate synthetic click generated after a touch.
- Gives immediate local-save feedback and a distinct `350/100/350/100/500 ms` vibration pattern without changing the established SOS or CREW OK vibration calls.
- Preserves a marker captured while IndexedDB is still opening, mirrors the queue to localStorage immediately and retries queued markers after WebSocket authentication, reconnect, browser-online and interval events.
- Removes a pending marker only after the server returns its marker-specific delivery confirmation; the PC continues to receive the existing full equipment-list update.
- Versions the phone JavaScript and service-worker registration as V4.4.1, bumps the application-shell cache and forces network revalidation so an older V4.4 script cannot remain paired with the new buttons.
- Enlarges the 64 px Google Earth live-vehicle icon to KML scale `0.90`, targeting approximately 58 screen pixels.
- Replaces the refreshing terrain-relative `Camera` instruction with a heading-based `LookAt`: the target is approximately 1,500 m ahead and the calculated range/tilt projects the camera to approximately 300 m behind the vehicle.
- Leaves SOS/CREW OK handlers and vibration, STOP CAR, monitoring, sounds, GPS filtering, mileage, stages, PC equipment controls, KMZ export contents, layouts, authentication and persistence architecture unchanged.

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
  tracker-sw.js
  view.html
  viewer.js
  styles.css
  tgr-wrt-wordmark.svg
  toyota-mark.svg
tests/
  test_v4.py
  test_tracker_phone.js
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
2. Extract this V4.4.1 package locally.
3. In the existing repository, replace the root files with the root files from this package.
4. Replace the contents of the existing `public/` folder with this package's `public/` files. Keep the folder itself.
5. Add `README.md`, `.gitignore`, and `tests/`.
6. Commit the changes. Do **not** create a second Render service and do not change the existing `TRACKER_TOKEN` or `VIEWER_TOKEN` values.
7. Wait for the existing Render auto-deploy, then use the checklist below.

The supplied `render.yaml` intentionally retains the existing service identity and environment-variable model. If your existing service already deploys from this repository, do not apply the Blueprint again.

## Mileage, operational-state and Google Earth persistence

V4.4 retains the V4.2 recovery layers and V4.3 server-side Google Earth store, and adds equipment markers to operational persistence:

1. The team browser stores room-specific mileage and operational-state backups, including equipment markers. Stage definitions use a separate IndexedDB backup (with localStorage fallback) and a separate revision so they can be restored safely after a server restart.
2. The server stores mileage plus stages, RADIO/BEACON markers, notifications, incident markers and STOP CAR state in SQLite at `MILEAGE_DB_PATH` (default `data/mileage.sqlite3`).
3. The same SQLite file stores hashed Google Earth share secrets, revocation state and Google Earth trail/follow settings. Share secrets are never written to browser backups or returned by the active-share list.

For server-side persistence across Render restarts, mount a Render persistent disk and set:

```text
MILEAGE_DB_PATH=/var/data/mileage.sqlite3
```

Without a mounted disk, the same team browser can still restore mileage, stages and incident history when it reconnects. Do not clear that browser's site data during an event week. An explicit stage removal updates the browser backup so that stage stays removed. For resilience independent of one browser, use the mounted-disk option and export mileage CSV periodically.

### Optional public base URL

Normally the server builds the live-feed address from the incoming HTTPS request. If a proxy or custom domain produces an incorrect address inside the downloaded KML, set one additional Render environment variable:

```text
PUBLIC_BASE_URL=https://your-existing-render-host.example
```

Do not change `TRACKER_TOKEN` or `VIEWER_TOKEN`. `PUBLIC_BASE_URL` contains no secret.

## Google Earth Pro use and sharing

1. On the authenticated team PC, click **GOOGLE EARTH**.
2. Leave **Show GPS trail** ON unless the red trail should be hidden. Leave **Camera following** OFF for a completely free camera; turn it ON for the heading-based chase view.
3. Enter a viewer name, such as `Service truck laptop`, and click **CREATE & DOWNLOAD**.
4. Open the downloaded `TGR-WRT-Live.kml` once in Google Earth Pro. Keep it in **Places** if Google Earth asks whether it should be saved.
5. The Network Link requests the live read-only feed approximately every two seconds. Actual timing and camera movement are controlled by Google Earth Pro and network conditions.
6. Create a separate link for every person or PC. To remove access, return to the dialog and click **Revoke** beside that viewer. A revoked link receives `401 Unauthorized` on its next refresh.
7. Treat each downloaded KML as a location-sharing secret. Do not publish it or commit it to GitHub.

**ZERO GOOGLE EARTH TRAIL** affects only the red line generated for Google Earth from that point onward. It does not delete the current session's GPS points, mileage, route export, MapTiler trail or historical data.

## Post-deployment verification

1. **Launcher/authentication:** Open the team PC and vehicle phone with the existing room and tokens.
2. **GPS:** Confirm green server/phone/GPS indicators and movement on the map.
3. **Existing alerts:** Send CREW OK and SOS; acknowledge each on the PC and confirm the phone's green acknowledgement feedback.
4. **Service:** Confirm the existing service circle, arrival/departure behavior and map quick control.
5. **Stages:** Import one KML, KMZ and GPX sample; select routes, rename, show/hide, zoom, reimport and remove one stage. Test START and FINISH proximity independently.
6. **STOP CAR:** With the car safely stationary, send STOP CAR. Verify delivery, crew acknowledgement, team acknowledgement, five-second phone return and explicit resolution. Repeat the command once to verify renewed emphasis.
7. **Mileage:** Drive a short safe test, press ZERO, create a named session, verify TRIP/SESSION/TODAY/TOTAL behavior, edit report rows, and export CSV/PDF.
8. **Restart:** Restart the service and verify that mileage, imported stages, CREW OK/SOS/incident markers and notification history restore from SQLite or the team-browser backup.
9. **Phone constraints:** Test Edge on the actual managed Samsung S24 with screen lock/background behavior. Browser suspension can prevent GPS, sound and STOP CAR delivery.
10. **V4.1 layouts:** Trigger several active alerts, verify that the PC right-panel data and controls do not move, and verify that the phone crew-request area does not move SOS, CREW OK or telemetry.
11. **Map controls:** Verify Follow active/inactive colours, manual-drag disabling, one-time Vehicle/Service/fit actions, separated zoom buttons and all three map styles.
12. **V4.2 history and markers:** Resolve a CREW OK and SOS, verify their markers remain, delete one marker only, delete one history row only, and use Clear history to confirm active notifications are retained.
13. **V4.2 phone/map controls:** Long-press SOS and CREW OK to confirm no text selection/copy menu appears, then confirm mouse-wheel zoom changes at half the previous sensitivity.
14. **V4.2 repaired controls:** Confirm the lower-right panel shows all four mileage counters, ZERO, NEW SESSION and MILEAGE REPORT; confirm there is no sidebar notification-history list.
15. **Stage recovery:** Refresh the PC, disconnect/reconnect it, and restart the Render service. Confirm imported stages remain on the map and in STAGES each time. Then explicitly remove a stage and confirm it does not return after another refresh/restart.
16. **Google Earth authentication:** Create a named link, open the downloaded KML in Google Earth Pro, and verify that an invalid or revoked link cannot retrieve the feed.
17. **Google Earth layers:** Verify the vehicle initials/colour, GPS timestamp, last-known position, red trail, selected blue stage, START/FINISH and SERVICE boundary.
18. **Google Earth controls:** Confirm trail Show/Hide, camera follow OFF by default, and ZERO Trail. After ZERO, confirm MapTiler history, route exports and every mileage counter are unchanged.
19. **Google Earth restart:** With a mounted Render disk, restart the existing service and confirm active links, revocations and display settings persist.
20. **V4.3.2 chase camera regression:** Confirm Camera following still uses the heading-based chase view and remains OFF by default.
21. **V4.4 phone capture:** With GPS live, press + RADIO and + BEACON; verify the strong multi-pulse vibration and local-save message. Repeat with 4G unavailable, then reconnect and confirm pending count returns to zero only after server confirmation.
22. **V4.4 persistence and management:** Refresh the phone and PC, restart the service, then verify markers remain. On the PC, Locate, Rename, Move and individually Delete test markers.
23. **V4.4 KMZ:** Select a stage, export stage + equipment KMZ, and verify its route, START/FINISH, RADIO and BEACON points in Google Earth.
24. **V4.4.1 Google Earth marker:** Confirm the live vehicle initials marker is clearly visible at approximately 55–60 screen pixels and remains the same screen size when zooming.
25. **V4.4.1 chase camera:** Turn Camera following ON while moving above 5 km/h. Confirm the view follows the smoothed heading, looks toward a point approximately 1,500 m ahead and frames the vehicle from approximately 300 m behind. Turn following OFF and confirm manual camera control remains free.

## Operational notes

- Stage definitions, equipment markers and incident records are stored in SQLite and backed up by the team browser. Keep original route files available as an additional recovery source.
- Daily mileage is allocated using UTC in this package. If the rally requires a different midnight boundary, set the operating process accordingly before the event.
- Route and event history remain bounded by the existing `HISTORY_LIMIT`, `SESSION_HISTORY_LIMIT`, and `EVENT_LIMIT` settings.
- The MapTiler URL and key are preserved from the supplied working baseline.
- Google Earth Pro is a supplementary viewer. Its refresh interval, camera behaviour and availability are not safety-critical guarantees and do not replace the monitoring dashboard or official rally communications.
