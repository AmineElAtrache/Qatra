# Satellite Earth Engine runbook

The Satellite service is optional at runtime: unit tests and the API continue
to work when Earth Engine is absent or unavailable, returning explicit missing
values. Live Earth Engine access requires:

1. An eligible Google Cloud project with Earth Engine enabled.
2. `GEE_PROJECT_ID` in the backend environment.
3. Application Default Credentials or a service-account JSON file referenced by
   `GEE_CREDENTIALS_PATH`.
4. `earthengine-api` installed from `backend/requirements.txt`.

Do not commit credentials or run interactive authentication from FastAPI.

## Start Docker with existing local credentials

For a teammate's fresh checkout, copy `.env.example` to `.env` and
`docker-compose.gee.example.yml` to `docker-compose.gee.yml`. Set
`GEE_PROJECT_ID` to their authorized Earth Engine project and
`GEE_EARTHENGINE_CREDENTIALS_DIR` to the absolute path of
`backend/artifacts/earthengine` in their checkout. Create that directory and
complete the authentication command below using their own Google account.
The project owner must grant that account the necessary project permissions,
including Service Usage Consumer (`roles/serviceusage.serviceUsageConsumer`).
Git pulls do not transfer Google credentials, local `.env` files or databases.

If `docker-compose.gee.yml` has been configured using the shipped example,
start the stack with both files:

```powershell
docker compose -f docker-compose.yml -f docker-compose.gee.yml up -d
```

`make up` automatically includes this local override when it exists. The other
Makefile stack commands use the same selection. Bare `docker compose up` does
not load the specially named GEE file and can recreate the API without its
credential mount, producing `earth_engine_authentication_failed` even when
the project ID is configured. Credentials and the local override stay ignored.

If the mounted directory is empty, authorize the account once from a terminal
in the repository root (the temporary container needs a writable mount):

```powershell
docker compose run --rm --no-deps --volume "./backend/artifacts/earthengine:/root/.config/earthengine" api earthengine authenticate --auth_mode=notebook
```

Complete the Google sign-in shown by the CLI, then start the stack with both
Compose files as above. This example uses the local credential directory
`backend/artifacts/earthengine`; if `GEE_EARTHENGINE_CREDENTIALS_DIR` points
elsewhere, use that same directory in the authorization command. Do not paste
tokens into source files or chat. The API and worker mount it read-only.

After restoring provider access, recalculate the selected parcel. Existing
`needs_check` history rows remain unchanged; restarting does not rewrite past
results. A current image must still pass the quality and freshness checks for
a dose to be displayed. Failed weather requests likewise require a new run.

To test the service with the repository sample (from `backend`, after
installing requirements):

```powershell
@'
import asyncio, json
from pathlib import Path
from app.services.satellite_service import fetch_indices

plot = json.loads(Path('../docs/samples/ma001.geojson').read_text())
result = asyncio.run(fetch_indices(geojson=plot, generate_overlay=False))
print(result)
'@ | python -
```

The result keeps `None` for unavailable indices and records the reason. No
sample value is substituted for a failed live request.
