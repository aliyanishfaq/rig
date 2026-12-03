# Rig web app

The local app is now Next.js, at **http://127.0.0.1:3000**. The existing FastAPI service, durable worker, saved jobs, and Standard/Ultra recipes remain the processing backend. The Streamlit implementation has been removed. The backend is the installable `rig-pipeline` package and runs only Standard and Ultra. The upload form accepts a personal World Labs API key; see the backend README for encryption and retention.

From the Rig root:

```sh
npm ci --prefix rig-app
data/tools/rig-pipeline-web-venv/bin/python rig-pipeline/start.py
```

Keep the launcher Terminal open. It reuses an already running API/worker and starts the Next.js development server on loopback. Node 22+ and npm are required. To run the frontend separately against the local API, use `npm run dev --prefix rig-app`. For a production build, run `npm run build --prefix rig-app`, then `npm start --prefix rig-app` instead of the development server.

## Structure

- `rig-app/app/`: App Router pages, layout, error boundary, and HTTP routes.
- `rig-app/app/api/pipeline/[...path]/route.ts`: thin streaming gateway to FastAPI.
- `rig-app/features/drives/`: upload, library, result, and progress components, API contracts, file assignment, and presentation helpers.
- `rig-app/components/ui/`: shadcn components, installed through the official registry.
- `rig-app/components/ai-elements/task.tsx`: Vercel AI Elements Task component, used for actual job stages.
- `rig-app/components/app-shell.tsx`: shared navigation and shell.
- `rig-app/lib/`: proxy and styling utilities.
- `rig-app/tests/`: upload/proxy contract tests.

Uses TypeScript, Tailwind 4, Radix/shadcn, SWR, Lucide, and Sonner, matching the Orchestrator's general library choices. Neutral tokens and the native system font stack give Rig its own visual identity; macOS uses SF Pro without distributing Apple font files. The app does not introduce an LLM call to narrate deterministic processing status.

## Flow

1. Select six original synchronized MP4 clips. Tesla camera filenames map automatically; individual slots support other names. Empty, oversized, and non-MP4 files are rejected before submission. Each slot can be replaced or removed.
2. Choose Ultra (default) or Standard, start offset, and 6–24 second duration. Optional draft-only mode is separate from recipe selection.
3. Submit the multipart request with a UUID idempotency key. An uncertain network failure retains the key for retry while files/options remain unchanged. Upload bytes have measured progress; processing has named stages and elapsed times, without a fabricated completion percentage or ETA.
4. Poll durable job status every three seconds while active. Concurrent stages appear together. The library polls every five seconds.
5. Open the draft as soon as the backend exposes it, including interactive-only previews. Completed output uses separate final artifact URLs. Watch/download video or embed/open the persistent 3D replay. Existing controls handle playback, pause, scrub, orbit, and camera selection.
6. Resume failed/interrupted jobs from saved checkpoints.

## API boundary

`RIG_API_URL` defaults to `http://127.0.0.1:8008` locally. Production points to
`https://rigworlds-pipeline.fly.dev`. Control requests pass through the authenticated
`/api/pipeline/*` gateway. Uploads request a same-origin upload target, then stream
six videos directly to Fly with the user's verified session token. The key stays
in component memory until upload acceptance. This avoids Vercel Function body limits.

Private media uses short-lived, job-scoped signed URLs through the `/media/access/*`
external rewrite, preserving same-origin interactive controls. No credentials or
raw footage are exposed as artifacts. See the [deployment instructions](../rig-pipeline/deploy/README.md)
for secrets, persistent storage, readiness and automatic Fly deployments.

## Checks

```sh
npm test --prefix rig-app
npm run typecheck --prefix rig-app
npm run build --prefix rig-app
PYTHONPATH=rig-pipeline data/tools/rig-pipeline-web-venv/bin/python -m unittest discover -s rig-pipeline/tests
PYTHONPATH=rig-pipeline data/tools/reconstruction-venv/bin/python -m unittest discover -s rig-pipeline/tests/geometry
PYTHONPATH=rig-pipeline data/tools/reconstruction-venv/bin/python -m unittest discover -s rig-pipeline/tests/numerical
npm test --prefix rig-pipeline
```

Browser verification used existing saved Ultra assets: library → result → embedded interactive replay, playback, pause at 12 seconds, scrub, and changed orbit with time remaining fixed. A range request through the Next.js proxy returned HTTP 206. No new paid reconstruction was started for this frontend migration.

## Email sign-in, My worlds, and Explore

Rig uses its personal Supabase project (`ftxhmqgwhbcpzoocwtzj`) for Auth and the `rig_worlds` ownership/publication catalog. Google credentials are not required. Supabase SSR stores the session in cookies; FastAPI independently verifies its bearer token with Supabase Auth and requires a confirmed email. Never trust a browser-supplied owner ID.

Configure **both** Next.js and FastAPI:

```text
RIG_AUTH_MODE=email
SUPABASE_URL=https://ftxhmqgwhbcpzoocwtzj.supabase.co
SUPABASE_PUBLISHABLE_KEY=YOUR_PUBLISHABLE_KEY
RIG_SITE_URL=http://127.0.0.1:3000
```

Next.js reads `rig-app/.env.local`; FastAPI needs its own process environment. No service-role key is needed. Use an HTTPS site origin when deploying. Apply `supabase/worlds.sql` once to a new project; the Rig project already has this schema and column grants. Row-level security allows owners to manage their records and everyone to read published records.

**Email delivery is configured.** Rig uses Resend SMTP (`smtp.resend.com:465`) with sender `Rig <signin@auth.rigworlds.com>`. The domain is verified and a real sign-in code was confirmed delivered on December 1, 2026. Both the Magic link or OTP and Confirm sign up templates use `supabase/email-code.html`, with subject `Your Rig sign-in code`. Credentials are stored only in Supabase SMTP settings. A completed browser code-verification round trip remains to be checked. For a new project, configure a verified SMTP sender and both templates before testing sign-in.

`/` and `/explore` are public. `/drives` is My worlds and requires sign-in. New uploads are private and belong to the verified account. A completed world's sharing form publishes its rendered video and interactive replay; original camera clips stay private. Make private removes it from Explore and revokes future public asset requests, including video range requests. It cannot erase copies visitors already downloaded. Legacy ownerless jobs are never auto-assigned or published.

The Supabase catalog is cloud-backed. Production source clips, execution and
rendered assets reside on the Fly volume. The API verifies job ownership and
successful completion before serving published assets. Existing local runs are
not migrated automatically. Public Explore examples remain in Vercel Blob.

Local development can use `RIG_AUTH_MODE=local`; remote origins require authenticated
mode. The gateway fails closed if the frontend and API authentication modes differ.

## Interactive viewer controls

`rig-app/features/viewer/interactive-viewer.tsx` provides the shadcn camera selector, playback/timeline/fullscreen bar, and options menu. `replay-bridge.ts` adapts the same-origin published replay controls, hides their legacy header/footer at runtime, and expands the canvas. It does not rewrite saved scenes or alter geometry, timestamps, recipes, or assets. Fullscreen retains the React controls and menus. Iframe focus changes do not toggle playback; the renderer still handles document visibility.

The bridge requires the published `#viewport`, `#play`, `#scrub`, `#view`, `#world`, `#speed`, and `#reset` elements. Contract tests cover playback, paused seeking, camera/world changes, focus handling, and disposal. An incompatible replay offers a reload action. Browser verification covered existing Ultra assets, fullscreen menus, camera selection, timeline seeking, and orbit while paused.
# Published Explore examples

`RIG_EXPLORE_CATALOG_URL` optionally points to a public Vercel Blob JSON catalog
with a `worlds` array. Each entry supplies `id`, `title`, `creator_name`,
`published_at`, and `asset_base`. Only explicitly published example assets belong
in this store: `video.mp4`, `poster.jpg`, and the self-contained `replay/` bundle.
Private uploads remain in the authenticated pipeline.

Examples appear on the first Explore page alongside community publications and
remain available if the processing API is offline. Video and scene assets load
directly from Blob; replay HTML stays same-origin for the existing controls.
The catalog can be updated without hard-coding worlds into the app or rebuilding.

