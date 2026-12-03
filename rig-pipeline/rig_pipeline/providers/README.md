# World Labs provider

The public `build_world` function accepts only Standard and Ultra, with
`hybrid` or `fast` quality. `hybrid.py` owns Standard; `composite.py` owns Ultra.
`atlas.py` supplies their shared cleanup and internal route draft. `local.py`
supplies Chisel neighborhoods and draft/refined lifting. Refinement of generated
RGBD banks is part of both recipes.

Prepared observations contain actual exposure timestamps, calibrated OpenCV poses,
intrinsics, binary keep masks, original source witnesses, and a common metric
origin. Reserved images cannot become provider references. Static fields return
in Rig coordinates; actors are handled separately by processing. The spatial
handover, exposure correction, generation prompts and accepted source banks are
unchanged by the package cleanup.

`client.py` owns official schema snapshots, immutable request identities, uploads,
operation polling and checked downloads. `admission.py` owns bounded submission
retry and process-safe cooldowns. The same idempotency key survives retry. Never
replace an accepted request or operation to conceal a checkpoint mismatch.

Each client resolves the enclosing accepted job's encrypted personal credential,
including nested Standard and distance branches. It fails closed if that credential
is missing or damaged. Standalone local operator calls may use `WLT_API_KEY` or
`WORLDLABS_API_KEY`; `RIG_ENV_FILE` optionally selects a private environment file.
Preflight checks CLI/schema/decoder availability without requiring a server-wide
key or making a billable request. See the package README for key retention.

Provider responses and signed download URLs remain in private job directories.
Only verified local publication artifacts are exposed through the API. Admission
uses `~/.cache/rig/atlas-admission` by default or `RIG_ATLAS_ADMISSION_DIR`. This
single-host gate does not coordinate unrelated hosts.

See [measured quality and latency](../../QUALITY.md) for Standard and Ultra's
observed performance and limitations.
