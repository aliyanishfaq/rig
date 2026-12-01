# Supported recipes

Only **Standard** and **Ultra** are supported for new jobs. Ultra is the default. Both use World Labs Atlas and include a persistent street, the Tesla trajectory and source-fitted moving traffic. Both include hosted refinement in normal (`hybrid`) mode. Asset Harvester is not required.

| Recipe | Construction | API selection |
| --- | --- | --- |
| [Standard](r9/README.md) | Original R9: temporal-middle Chisel neighborhood, hosted splat refinement, source exposure correction, fixed route-to-local handover. | `standard` |
| [Ultra](r9-refined/README.md) | Full Standard street plus a Chisel neighborhood selected halfway along travelled distance, refined and blended over the six metres before its anchor. Identical stationary banks reuse Standard. | `ultra` (default) |

Upload six synchronized MP4s at http://127.0.0.1:3000/, select a recipe and keep **Refined street** for the completed result. Fast comparison is an optional draft-only execution mode of either recipe, not a third recipe. The replay separates recipe name from Draft preview/Refined status.

## Measured latency and quality

The historical Standard-equivalent hybrid run took **26 min 24 s**, including a credit failure and funding pause. Its refinement stage took **18 min 38 s**. The fresh Ultra run took **34 min 32 s**, with an interactive draft after **15 min 24 s**. These are observed runs with provider waits, not a controlled speed comparison or an SLA. The earlier incremental Ultra experiment reused an existing Standard field: 34.13 s generation plus 1,035.36 s refinement does not measure a fresh upload.

Ultra adds coverage but is not guaranteed to look better at every angle. In the latest fresh comparison, Standard had cleaner late-road markings; Ultra added detail and coverage but also distorted tiles and dark streaks. Both remain the selected baselines; unfamiliar drives still need evaluation. See [measured results](../research/README.md).

## Research history

[Historical findings](../research/README.md) are retained as documentation only.
Retired provider implementations, recipe manifests and the Streamlit UI have
been removed. Completed worlds remain readable; retired jobs cannot resume.
