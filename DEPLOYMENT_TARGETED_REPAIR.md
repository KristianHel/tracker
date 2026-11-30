# TGR-WRT Vehicle Status V3 — targeted V3.1 regression repair

This package is based on the supplied, working V3 application. It does not introduce a replacement UI or architecture.

## Files changed

Replace these five files with the complete files in this package:

1. `app.py`
2. `public/viewer.js`
3. `public/tracker.js`
4. `public/view.html`
5. `public/styles.css`

The package also contains unchanged baseline copies of `public/track.html`, `public/index.html`, `public/launcher.js`, `requirements.txt`, and `render.yaml` for completeness. `Dockerfile` matches the previously supplied V3 container configuration.

## Important: preserve existing assets

Do not delete the existing `public` directory. Keep these existing files in place:

- `public/tgr-wrt-wordmark.svg`
- `public/toyota-mark.svg`
- any other unchanged site assets

Upload/replace files, rather than deleting the directory and recreating it.

## Targeted fixes only

- Removed the UNACK counter completely.
- Preserved the original V3 SOS and CREW OK markup, 0.4-second hold behavior, colours, size, and interaction.
- Kept the orange status-request banner in normal phone-page flow, below the original controls; sending SOS or CREW OK dismisses the request banner.
- Put the PC Team Acknowledgement timestamp on its own non-overlapping row.
- An acknowledged message leaves the Active events notification list, while remaining in the Events history with its Team Acknowledgement state and timestamp.
- Restored ZERO / New Session so it clears the live route, live event/acknowledgement state, incident notification overlays, and stale delivery IDs; the previous route remains available in History when it contained points.
- Preserved service-area configuration, authentication, GPS filtering, MapTiler, telemetry, exports, monitoring, sounds, and the existing V3 application structure.

## Deployment steps

1. Back up or tag the currently working repository state.
2. Extract this package locally.
3. In the repository root, replace `app.py` with the packaged `app.py`.
4. In the existing repository `public` directory, replace only:
   - `viewer.js`
   - `tracker.js`
   - `view.html`
   - `styles.css`
5. Leave all other repository files and Render environment variables unchanged.
6. Commit the five replacements in one commit, for example:

   ```text
   Repair V3.1 notification and new-session regressions
   ```

7. Let the existing Render auto-deploy run. Do not create a new service and do not change tokens, start command, health-check path, or MapTiler configuration.
8. Confirm `/healthz` returns an `ok` response.

## Acceptance checks after deployment

1. **Phone controls:** SOS and CREW OK look and behave exactly like the original V3 and require the original 0.4-second hold.
2. **Orange request:** use Request status on the PC. The orange phone message appears below the action controls and never covers SOS. Sending SOS or CREW OK removes the request.
3. **Acknowledgement:** send a crew message, acknowledge it on the PC, and verify it disappears from Active events but remains under Events as Team acknowledged with a separately aligned time.
4. **No counter:** verify there is no UNACK badge or counter.
5. **ZERO:** add at least one GPS point and one message, then choose ZERO / New session. The live route, live notification rows, map alert overlays, and live metrics reset. The previous route remains under History. Service configuration remains defined.
6. **Preserved operation:** verify login, phone connection, GPS, MapTiler tiles, SERVICE, settings, exports, and sounds.

## Local verification

From the extracted package directory:

```bash
python -m unittest discover -v -s tests -p "test_*.py"
python -m py_compile app.py
node --check public/viewer.js
node --check public/tracker.js
node --check public/launcher.js
```

The Python tests use only the package's existing `aiohttp` dependency.

## Scope and safety

No live GitHub repository or Render service was changed while producing this package.
