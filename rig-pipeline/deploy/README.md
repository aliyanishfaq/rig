# Fly deployment

Production uses `rigworlds.com` on Vercel and `rigworlds-pipeline` on Fly in San Jose.
The API and worker run together on one Machine with the `rig_data` volume mounted
at `/data`. Keep exactly one Machine: SQLite and the file queue are not shared
across Machines. Deploys briefly interrupt requests and checkpoint running jobs.

Vercel needs `RIG_API_URL=https://rigworlds-pipeline.fly.dev`,
`RIG_SITE_URL=https://rigworlds.com`, `RIG_AUTH_MODE=email`, `SUPABASE_URL`, and
`SUPABASE_PUBLISHABLE_KEY`. Redeploy after changing these. Control requests use
`/api/pipeline`; the authenticated upload-target route gives the browser a direct
Fly upload URL and its own session bearer token. This avoids Vercel Function body
limits. Fly verifies the session and permits CORS only from the configured site.
Private replay/media URLs carry short-lived, job-scoped signatures. Vercel's
`/media/access/*` external rewrite keeps replay controls same-origin. Source clips,
credentials and job metadata cannot be read with an asset signature.

## Provision

From the repository root, create the app named in `rig-pipeline/fly.toml`. Supply
Fly secrets using stdin or the Fly dashboard; never commit them:

- `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` for the same project as Vercel.
- `RIG_CREDENTIAL_ENCRYPTION_KEY`: a Fernet key. Preserve it across deployments
  and backups so interrupted jobs can resume with their personal credentials.
- `RIG_ASSET_SIGNING_KEY`: at least 32 random characters. Rotating this key
  revokes existing private media links.

`fly deploy . --config rig-pipeline/fly.toml --remote-only --ha=false` builds the
container and provisions the volume. The image installs pinned Linux CPU model
packages, public detector/appearance weights, World Labs CLI, ffmpeg and Chromium.
It excludes private data. Securely copy these existing calibrated/licensed assets
onto the volume, retaining their paths relative to `/data`:

- `assets/pipeline/`
- `reconstruction/alignment-002/rig-opencv/model/`
- `reconstruction/photometric-001/training-input/cameras.json`

Do not upload historical footage, personal keys or research runs as bootstrap data.
`/data/models` links to the image's model cache. New jobs live in
`/data/rig-pipeline`. Back up the volume and retain its encryption secret separately.
A single volume is durable across deploys but is not a highly available store.

## Continuous deployment

`.github/workflows/fly-deploy.yml` tests every pull request and push to `main`.
Every successful main run deploys Fly. The repository secret `FLY_API_TOKEN` must
contain an app-scoped deploy token. The initial token expires after one year;
renew it before expiry. Branch protection remains in force.

`GET /health/live` checks the API process. Authenticated `GET /health` additionally
checks the worker heartbeat and processing dependencies; uploads require readiness.
Use `fly logs -a rigworlds-pipeline` for startup failures and `fly ssh console`
for dependency inspection. Never log user keys or signed asset URLs.

The Fly configuration uses CPU inference and Chromium SwiftShader. This supports
the persistent 3D renderer without a GPU, but throughput and full-drive completion
time need measurement on real uploads. A healthy API is not proof of a completed
paid generation or equivalent rendering performance to the development Mac.
