# Upgrade the existing working V3 deployment

## Why the earlier V3.1 deployment failed

The full ZIP was evidently built from (or replaced by) the manual-update
staging directory. Both archives therefore presented the same six replacement
files instead of a complete repository. A second common failure is uploading
the extracted top-level folder into GitHub, which places `server.py` one level
too deep. Render then cannot find the start file at the repository root.

This corrected ZIP is built from the complete application root, has a file
manifest and is verified after extraction.

## Safest in-place procedure

1. In the existing GitHub repository, choose **Code > Download ZIP** and keep
   that backup until V3.1 is verified.
2. In Render, write down the current **Build Command**, **Start Command** and
   the names (not the secret values) of the environment variables.
3. Extract this package locally.
4. Upload the **contents** of `TGR-WRT-Vehicle-Status-V3.1-complete/` to the
   repository root. Do not upload that directory as a new nested folder.
5. Confirm the GitHub root shows `server.py`, `requirements.txt`, `render.yaml`,
   `runtime.txt`, `Procfile`, `public`, `tests` and the documentation files.
6. Commit the replacement. Existing files with the same paths are replaced.
7. Leave Render's existing `TRACKER_TOKEN`, `VIEWER_TOKEN` and `MAPTILER_KEY`
   values unchanged.
8. Leave Render Root Directory blank (unless the current working V3 explicitly
   uses a subdirectory). Keep `python server.py` as the start command.
9. Wait for the automatic deploy. The log should show Uvicorn listening on the
   Render-assigned port and `/health` should return `{"ok":true,...}`.
10. Open the viewer with the existing viewer token and the vehicle phone with
    the existing tracker token. Perform the checks below.

## Post-deploy checks

- Viewer and phone both show connected.
- Phone GPS moves the coloured initial marker and route.
- CREW OK appears with a timestamp and remains outstanding until Team
  Acknowledgement.
- SOS blinks red, sounds the alarm, creates an incident location and remains
  outstanding until Team Acknowledgement.
- The phone shows a prominent green Team Acknowledged confirmation.
- Request Status disappears about two seconds after either OK or SOS.
- An incident location can be deleted without resolving or acknowledging its
  alert.
- Set Service paints a translucent green circle with SERVICE outside it.
- Changing a sound in Settings and pressing Test before Save plays the newly
  selected sound.

## Rollback

If a check fails, use the GitHub commit history to revert the V3.1 commit or
restore the backup ZIP. Do not delete or recreate the Render service; that
would risk losing the working hostname and environment settings.
