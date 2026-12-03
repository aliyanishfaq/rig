# Moving street replay

The pipeline publishes these packaged assets with each job. For direct developer
publication from the repository root, use
`PYTHONPATH=rig-pipeline python -m rig_pipeline.reconstruction.generative_street.publish_moving MANIFEST OUTPUT --vendor data/assets/pipeline/vendor`.
Install the Three.js dependencies with `npm ci --prefix rig-pipeline` first, and
serve the resulting directory over HTTP. The vendor directory must contain the
configured offline Three.js/Spark assets.

The input JSON contains:

- `title`, `duration`, `start`, `width`, `height`, and `defaultWorld`.
- Optional `followActor` selects the shared actor for the Follow SUV camera.
- Optional `lighting` sets mesh-only `skyColor`, `groundColor`, `sunColor`
  (hex), `ambientIntensity`, `sunIntensity` and `sunPosition`. Defaults are
  subdued cool ambient and warm street lighting; splat colors are unchanged.
- `worlds`: `{id, name, file, kind?, worldFromAsset?}`. A file is a persistent
  Gaussian field (`kind: "splat"`) or self-contained GLB (`kind: "glb"`).
- `actors`: `{id, file, kind?, maxGap?, samples, assetToLocal?, assetYaw?}`.
  Samples are `{t, position: [x,y,z], yaw}` in seconds, metres and radians.
  No positions or headings are inferred by the viewer. It hides actors outside
  their observed interval and within gaps greater than `maxGap` (default .8s).
- `cameras`: the six named Rig cameras, each `{K, frames: [{t,c2w}]}`. Camera
  matrices are OpenCV camera-to-world poses. The image size is shared, while
  each camera retains its own intrinsics. Prefer a separately labelled virtual
  common-time rig trajectory for playback; keep original exposure timestamps
  in the source evidence. The viewer clamps beyond a camera's available range.
- `views`: `{name, c2w, fov?, focusDistance?}` orbit presets. The first preset
  supplies the initial/reset view; aim it near the subject at `start`.

All cameras, fields and actor positions share the same metric X-forward,
Y-left, Z-up origin. Actor assets have their nose along +X, roof along +Z and
base at local Z=0. The fixed asset transform is `Rz(assetYaw) @ assetToLocal`,
followed by each sample's world translation and `Rz(yaw)`. Dimensions do not
implicitly resize an asset. Geometry is loaded once and rigidly transformed.
Only one shared actor list is accepted for every street variant.

Playback starts paused unless the publication explicitly enables autoplay.
Scrubbing pauses, and Play at the end restarts at zero.
Free orbit remains fixed in world space as time advances. Recorded camera
views follow the moving physical rig, with each lens's exact projection and
letterboxing. Returning to free orbit restores its previous viewpoint.
Changing worlds preserves time, playback, camera and all actor assets; the
previous field stays visible until the requested field is ready. Late loads
cannot override a later choice.

Follow SUV allows orbit and zoom while translating camera and target by the
observed subject's motion. It never rotates with the vehicle heading. During a
track gap it holds the camera and hides the actor; returning to Free orbit
restores that mode's saved world-space viewpoint. Only at the two clip bounds,
an exposure offset under 3 ms holds the nearest observed actor pose; genuine
track beginnings, endings and internal gaps remain unfilled.

For browser verification, append `?debug` and read `#viewport.dataset.state`.
It reports time, playback, mode, requested/current field, camera transform and
projection, visible fields, actor transforms and stable asset IDs. This is a
read-only DOM snapshot, with no controls for mutating runtime state. Records
of generated versus observed content stay in the private job directory rather
than the ordinary viewer.
