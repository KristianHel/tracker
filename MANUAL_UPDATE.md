# TGR-WRT Vehicle Status V3.1 update

## What to replace

The prior V3 repository was not included in the supplied workspace, so this is a **complete, internally consistent replacement set**, not a blind line-by-line patch against unseen source.

For a manual GitHub update, replace these paths at the repository root:

1. `server.py`
2. `requirements.txt`
3. `public/index.html`
4. `public/app.css`
5. `public/app.js`
6. `public/toyota-emblem.png` (binary image; upload this file rather than copy/paste)

`render.yaml` is included for a new Blueprint deployment. Do **not** replace an existing working Render configuration unless needed. Keep the existing environment values:

- `TRACKER_TOKEN`
- `VIEWER_TOKEN`
- `MAPTILER_KEY`

Recommended Render start command:

```text
uvicorn server:app --host 0.0.0.0 --port $PORT
```

The viewer URL is `/viewer`; the vehicle-phone URL is `/phone` (`/tracker` is an alias). On first use, enter the matching existing token. A `?token=...` query is accepted once and moved to session storage so it is removed from the visible URL.

## V3.1 behavior

- Every **CREW OK** and **SOS** has a unique ID, remains outstanding, and requires explicit **Team Acknowledgement**.
- The phone distinguishes server delivery from Team Acknowledgement. Team Acknowledgement makes the last-message area blink green for ten seconds.
- CREW OK has a timestamp on the viewer and a short two-tone confirmation sound on the phone.
- A status request is marked answered by either response and is removed from server memory after about two seconds.
- The Samsung-size phone page has no document scrolling: connection bar, SOS, CREW OK, last message, then only Vehicle Phone settings/GPS/last update.
- Microphone Settings shows actionable diagnostics for HTTPS, unsupported API, denied permission, device-policy blocking, busy input, and audio-context errors. GPS continues if microphone access fails.
- Notification/alarm **Test** buttons read the current form selection immediately. Changing the dropdown therefore changes the test sound before Save, and Save persists it in server memory.
- Six identity presets are provided: EE red, OS cyan, SP purple, TK green, OI yellow, KR black, plus grey custom initials. Initials are centred in a circular marker; identity is shared from server memory.
- Incident-location markers can be deleted individually. Marker deletion does not acknowledge or resolve the associated active alert.
- The unacknowledged counter turns red when any SOS or automatic incident is outstanding.
- Service is shown as a semi-transparent green geographic circle with an external `SERVICE` label; the default radius is 10 m (20 m diameter).
- Existing route, GPS heading, MapTiler key use, reconnection, memory history, CSV/GPX export and new-session behavior are included.

## Microphone on managed Edge

Microphone analysis requires HTTPS and a site permission granted to Edge. If **Enable microphone** fails, read the exact diagnostic in Settings. On a company-managed S24, `NotAllowedError`, `NotReadableError`, or `SecurityError` can indicate an Edge/Android management policy that web code cannot bypass. Audio stays local; the app sends only the calculated state/relative dBFS value.

## Sound check before a session

1. Open the viewer and press **Enable sound** once (browser autoplay requirement).
2. Open Settings → Sounds.
3. Change the Notification or Alarm dropdown.
4. Press the adjacent Test button before Save. Each preset is intentionally distinct.
5. Save settings and confirm the header says **Sound ready**.

Visual alerts and acknowledgement controls remain active when sound is unavailable.

## Verification commands

```bash
python -m py_compile server.py
node --check public/app.js
python -m pytest -q
python tests/integration_check.py
python tests/browser_check.py
```

The browser check uses Chromium if available. It verifies a 384 × 824 Samsung-style viewport, no phone-page scrolling, CREW OK acknowledgement round-trip, the SOS delivery label, the two-second request clearing, and saved sound selections.

## Operational limitations

- Server state is intentionally memory-only. A Render restart clears route history, message acknowledgements, vehicle identity, settings and incident markers.
- This is a monitoring aid, not a certified emergency, crash-detection or rally-safety system.
- The supplied emblem was cleaned from the image supplied for this task. Confirm internal brand approval and replace it with an approved source asset if required for formal use.
