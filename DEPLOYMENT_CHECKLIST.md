# Deployment checklist

## Safest replacement of the existing Render service

1. In GitHub, use **Code → Download ZIP** to back up the working repository.
2. Extract `TGR-WRT-Vehicle-Status-V3.1-COMPLETE.zip` locally.
3. Open the extracted `TGR-WRT-Vehicle-Status-V3.1-COMPLETE` folder.
4. Upload **everything inside it** to the existing GitHub repository root.
5. Confirm the root directly contains:
   - `server.py`
   - `requirements.txt`
   - `render.yaml`
   - `runtime.txt`
   - `Procfile`
   - `public/`
   - `tests/`
6. Commit the replacement.
7. In the existing Render Web Service, keep **Root Directory blank**.
8. Keep build command: `pip install -r requirements.txt`.
9. Keep start command: `python server.py`.
10. Keep the current values of `TRACKER_TOKEN`, `VIEWER_TOKEN` and `MAPTILER_KEY`.
11. Do **not** apply the Blueprint to an existing working service; `render.yaml` is for a new service.
12. After deployment is Live, open `/health`. It must show `"ok": true` and `"version": "3.1.1"`.

## Functional acceptance test

1. Open Team monitoring with the viewer token.
2. Open Vehicle phone with the tracker token and allow precise location.
3. Confirm the coloured initials marker moves and GPS freshness updates.
4. Set SERVICE on the map and confirm the translucent circle and external label.
5. Hold CREW OK; confirm it remains outstanding until Team Acknowledge.
6. Confirm the phone flashes the large green TEAM ACKNOWLEDGED area.
7. Hold SOS; confirm the top-left alert blinks, sound plays after sound is enabled, and an incident marker appears.
8. Delete only that incident location; confirm the alert is not automatically acknowledged or resolved.
9. Request status, then answer with CREW OK or SOS; confirm the orange request clears after about two seconds.
10. In Settings, change a sound and press Test **before Save**; confirm the newly selected sound plays.
11. Start New Session; confirm route/messages/incidents clear while service/settings/vehicle initials remain.

## Rollback

If a check fails, redeploy the backup commit or restore the downloaded GitHub ZIP. Do not rotate tokens during rollback unless exposure is suspected.
