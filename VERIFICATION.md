# Verification record

Verified in the delivery container on 2026-11-29.

## Static checks

- `python3 -m py_compile app.py test_app.py` — passed.
- `node --check public/launcher.js` — passed.
- `node --check public/tracker.js` — passed.
- `node --check public/viewer.js` — passed.
- HTML parsing — passed for `index.html`, `track.html` and `view.html`; duplicate IDs absent and all local file references exist.
- JavaScript-to-HTML binding check — all 23 tracker IDs and all 60 viewer IDs exist.

## Unit tests

`python3 -m unittest -v` — 5/5 passed:

- Haversine distance.
- Room validation.
- GPS acceptance, stationary-drift filtering and new-session history.
- SERVICE outside-to-inside transition.
- Separate Team Acknowledge and Resolve state transitions.

## Live integration smoke test

A local aiohttp server was started with non-production test tokens. Two real WebSocket clients performed:

1. Viewer authentication.
2. Tracker authentication.
3. GPS position transmission and server `position_ack`.
4. Position delivery to the viewer.
5. Crew SOS transmission.
6. Server delivery confirmation.
7. Viewer event receipt.
8. Team Acknowledge action.
9. Team Acknowledgement returned to the phone connection.

All steps passed. `/healthz` also returned `ok: true`.

## Not hardware-verified

The container cannot validate a specific managed Android phone, Edge policy, GPS chipset, Battery Status API, microphone permission, DeviceMotion implementation, background throttling or audio output. Those are explicitly capability-checked at runtime and described in `README.md`.
