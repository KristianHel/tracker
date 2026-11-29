# Verification record

The final archive is released only after the following checks pass in the build workspace:

- Python compilation.
- JavaScript syntax for the application and local map runtime.
- Required repository-root structure.
- HTML references resolve to packaged local files.
- Automated HTTP health/config authentication tests.
- Live tracker/viewer WebSocket GPS relay.
- CREW OK and SOS delivery plus Team Acknowledgement round trips.
- Duplicate client message suppression.
- Status-request clearing after a crew response.
- Incident deletion independent of message acknowledgement.
- New Session retention of service/settings/vehicle identity.
- Actual server startup and `/health` response.
- ZIP integrity and extracted-file SHA-256 manifest validation.

## Final build result

- Python compile: **passed**
- Application JavaScript syntax: **passed**
- Local map runtime JavaScript syntax: **passed**
- HTML IDs and local-file references: **passed** (73 IDs; no missing application bindings or files)
- Automated test suite: **8 passed**
- Live process start and `/health`: **passed**, reporting version `3.1.1`
- Authenticated `/api/config`: **passed**
- Manifest and archive extraction validation: recorded in `MANIFEST_SHA256.txt` and verified after archive creation
