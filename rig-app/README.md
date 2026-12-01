# Rig web app

The local app is now Next.js, at **http://127.0.0.1:3000**. The existing FastAPI service, durable worker, saved jobs, and R9 recipes remain the processing backend. The launcher no longer starts Streamlit. Its retired source and tests are retained under `rig-pipeline/legacy/` only as a migration reference.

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
2. Choose R9 Ultra (default) or R9 Standard, start offset, and 6–24 second duration. Optional draft-only mode is separate from recipe selection.
3. Submit the multipart request with a UUID idempotency key. An uncertain network failure retains the key for retry while files/options remain unchanged. Upload bytes have measured progress; processing has named stages and elapsed times, without a fabricated completion percentage or ETA.
4. Poll durable job status every three seconds while active. Concurrent stages appear together. The library polls every five seconds.
5. Open the draft as soon as the backend exposes it, including interactive-only previews. Completed output uses separate final artifact URLs. Watch/download video or embed/open the persistent 3D replay. Existing controls handle playback, pause, scrub, orbit, and camera selection.
6. Resume failed/interrupted jobs from saved checkpoints.

## API boundary

`RIG_API_URL` defaults to `http://127.0.0.1:8008` and is server-only. The browser uses `/api/pipeline/*`. The gateway only permits the jobs/health namespace, rejects foreign-origin writes, forwards idempotency and byte-range headers, and streams request/response bodies. Replay relative assets stay under the same proxy prefix. No credentials or raw footage are served through artifact routes.

This remains a local application bound to loopback, not a hosted multi-user service. A public deployment needs authentication, per-user storage and job authorization, and a deliberate large-upload architecture. Do not expose these local services directly.

## Checks

```sh
npm test --prefix rig-app
npm run typecheck --prefix rig-app
npm run build --prefix rig-app
PYTHONPATH=rig-pipeline data/tools/rig-pipeline-web-venv/bin/python -m unittest discover -s rig-pipeline/tests
PYTHONPATH=reconstruction data/tools/reconstruction-venv/bin/python -m unittest discover -s reconstruction/tests
PYTHONPATH=viewer data/tools/rig-pipeline-web-venv/bin/python -m unittest discover -s viewer/tests
npm test --prefix viewer
```

Browser verification used existing saved R9 Ultra assets: library → result → embedded interactive replay, playback, pause at 12 seconds, scrub, and changed orbit with time remaining fixed. A range request through the Next.js proxy returned HTTP 206. No new paid reconstruction was started for this frontend migration.

## Google sign-in and per-user drives

The implementation follows Orchestrator: Google OAuth through Supabase Auth, a PKCE callback at `/auth/callback`, and Supabase SSR cookies. Next.js forwards the access token to FastAPI. **FastAPI independently verifies it** with the configured Supabase Auth `/auth/v1/user` endpoint on each protected request. Ownership uses the verified user ID, never a browser-supplied user ID or editable profile metadata.

Configure both services using their environment (the launcher inherits exported variables):

```text
RIG_AUTH_MODE=google
SUPABASE_URL=https://YOUR_RIG_PROJECT.supabase.co
SUPABASE_PUBLISHABLE_KEY=YOUR_PUBLISHABLE_KEY
RIG_SITE_URL=http://127.0.0.1:3000
```

The frontend also accepts these variables in `rig-app/.env.local` when started separately; that file does not configure FastAPI. In the chosen Rig Supabase project, enable Google with its OAuth client ID/secret, register the Supabase provider callback in Google Cloud, and allow `http://127.0.0.1:3000/auth/callback` in Supabase redirect URLs. Use the final HTTPS origin for deployment. Google client secrets stay in Supabase's provider settings. No service-role key is needed.

Both frontend and backend must enable Google mode. The gateway checks the backend mode before forwarding an authenticated request; mismatched or old backends fail closed. Login opens the current user's drives. Page requests refresh cookies, and route handlers refresh sessions for long-lived replay access.

Jobs persist `owner_id`. All list/detail/retry/review/video/preview/replay-asset requests enforce ownership; idempotency keys are also per-user. Existing jobs without owners remain local legacy records, never automatically assigned to the first signed-in user. Internal workers still process the full queue.

Default `RIG_AUTH_MODE=local` retains the loopback development experience and is labeled **Local workspace**. It is not a user account or a public deployment mode. Keep FastAPI internal and proxy browser traffic through Next.js. `/health/live` exposes only service readiness and authentication mode for service coordination.

The Google flow and per-user backend are implemented; activation requires a selected Supabase project with Google enabled. Cross-user isolation is tested against a mocked Auth service. A real OAuth round trip remains to be verified after project configuration.

## Interactive viewer controls

`rig-app/features/viewer/interactive-viewer.tsx` provides the shadcn camera selector, playback/timeline/fullscreen bar, and options menu. `replay-bridge.ts` adapts the same-origin published replay controls, hides their legacy header/footer at runtime, and expands the canvas. It does not rewrite saved scenes or alter geometry, timestamps, recipes, or assets. Fullscreen retains the React controls and menus. Iframe focus changes do not toggle playback; the renderer still handles document visibility.

The bridge requires the published `#viewport`, `#play`, `#scrub`, `#view`, `#world`, `#speed`, and `#reset` elements. Contract tests cover playback, paused seeking, camera/world changes, focus handling, and disposal. An incompatible replay offers a reload action. Browser verification covered existing Ultra assets, fullscreen menus, camera selection, timeline seeking, and orbit while paused.
