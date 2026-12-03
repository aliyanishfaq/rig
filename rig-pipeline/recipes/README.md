# Supported recipes

Only **Standard** and **Ultra** are supported for new jobs. Ultra is the default.
Both use World Labs Atlas and include a persistent street, the Tesla trajectory
and source-fitted moving traffic. Both include hosted refinement in normal
(`hybrid`) mode. Asset Harvester is not required.

| Recipe | Construction | API selection |
| --- | --- | --- |
| [Standard](standard/README.md) | Temporal-middle Chisel neighborhood, hosted splat refinement, source exposure correction and fixed route-to-local handover. | `standard` |
| [Ultra](ultra/README.md) | Full Standard street plus a Chisel neighborhood selected halfway along travelled distance, refined and blended over the six metres before its anchor. Identical stationary banks reuse Standard. | `ultra` (default) |

Use the [upload application or API](../README.md) with six synchronized MP4s.
Keep **Refined street** for the completed result. Fast comparison is an optional
draft-only execution mode of either recipe. The replay separates recipe name from
Draft preview/Refined status.

The historical Standard-equivalent refined run took **26 min 24 s**, including a
credit failure and funding pause. The fresh Ultra run took **34 min 32 s**, with
an interactive draft after **15 min 24 s**. These are observed runs with provider
waits, not a controlled speed comparison or an SLA.

Ultra adds coverage but has not demonstrated better quality at every angle.
Both recipes retain road, facade and vehicle-grounding defects. See
[measured quality, timing qualifications and limitations](../QUALITY.md).
