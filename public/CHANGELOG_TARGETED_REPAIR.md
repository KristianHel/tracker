# Targeted repair changelog

## Baseline

The supplied working TGR-WRT Vehicle Status V3 files.

## Modified

### `app.py`

- Made `start_new_session()` a complete live ZERO operation.
- Clears current live events, acknowledgement state, recent client-delivery IDs, last telemetry, and service-entry candidate state.
- Preserves the configured service area, monitoring settings, authentication, and previous route summary/history.

### `public/tracker.js`

- Keeps the existing SOS and CREW OK hold handlers unchanged.
- Dismisses the inline orange status request when the crew sends SOS or CREW OK.
- Clears previous-session local message/delivery state after the server confirms a new session.

### `public/viewer.js`

- Removed all counter references.
- Treats server `room_state` as authoritative so removed or reset events cannot survive as stale browser rows.
- Removes acknowledged messages from Active events while retaining them in Events history.
- Keeps unresolved incident map markers until resolution.
- Renders Team Acknowledgement time separately from the request/event header.
- Fully resets live browser state after `session_started` and confirms a ZERO request before restoring the button.

### `public/view.html`

- Removed the notification count element.

### `public/styles.css`

- Kept the original SOS and CREW OK styles unchanged.
- Explicitly keeps the orange phone request in normal document flow.
- Uses a non-overlapping grid for event and acknowledgement timestamps.

## Unchanged baseline application files

- `public/track.html`
- `public/index.html`
- `public/launcher.js`
- `requirements.txt`
- `render.yaml`

No UI redesign, route restructure, service change, authentication change, token change, deployment change, or MapTiler change was made.
