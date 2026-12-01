"""Public provider boundary: only Standard and Ultra."""

from ..recipes import CURRENT_STREET_RECIPE, STREET_RECIPES
from .atlas import AtlasError, preflight


def build_world(
    job_dir,
    prepared_manifest,
    *,
    quality="hybrid",
    progress=lambda *args: None,
    on_preview=None,
    street_recipe=CURRENT_STREET_RECIPE,
):
    if street_recipe not in STREET_RECIPES or quality not in {"hybrid", "fast"}:
        raise AtlasError("Choose Standard or Ultra with hybrid or fast quality.")
    from .atlas import build_world as build

    return build(
        job_dir,
        prepared_manifest,
        quality=quality,
        progress=progress,
        on_preview=on_preview,
        street_recipe=street_recipe,
    )


__all__ = ["AtlasError", "build_world", "preflight"]
