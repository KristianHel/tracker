# Changelog

## 3.1.1 — complete replacement

- Rebuilt the full deployable repository rather than a manual-update subset.
- Added explicit Team Acknowledgement to every CREW OK and SOS.
- Added large blinking green acknowledgement feedback on the vehicle phone.
- Added durable client-side crew-message queue and server deduplication.
- Added crew timestamps, outstanding counter and two-second status-request clearing.
- Added individually removable incident-location markers independent of alert acknowledgement.
- Replaced vehicle artwork with centred initials in seven colour presets.
- Cleaned the supplied emblem to a local transparent asset for login/header use.
- Added single-screen phone layout, microphone diagnostics and optional motion/battery/wake-lock support.
- Fixed sound tests to use the currently displayed selection before Save.
- Added a local dependency-free tile-map runtime, eliminating map-library CDN failure.
- Added complete Render configuration, tests, deployment/rollback instructions and manifest verification.
