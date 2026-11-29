# Upgrade from V3

This is a full repository replacement, not a six-file patch. Preserve only the Render environment values.

## Preserve

- `TRACKER_TOKEN`
- `VIEWER_TOKEN`
- `MAPTILER_KEY`
- Existing Render hostname/service

## Replace

Replace all tracked application files with the contents of this package. Old split files such as `track.html`, `view.html`, `tracker.js`, `viewer.js`, `launcher.js`, `styles.css`, `toyota-mark.svg` or `tgr-wrt-wordmark.svg` are not required by V3.1.1 and may be removed after backup. V3.1.1 uses one responsive `public/index.html`, `public/app.js` and `public/app.css`.

## Render settings

- Root Directory: blank
- Build: `pip install -r requirements.txt`
- Start: `python server.py`
- Health path: `/health`

Upload the package contents, not its enclosing directory. A nested upload is the most common reason Render cannot find `server.py`.
