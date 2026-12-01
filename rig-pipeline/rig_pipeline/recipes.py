"""The two supported immutable street recipes."""

EXPOSURE_STREET_RECIPE = "chisel-exposure-handover-v4"
COMPOSITE_STREET_RECIPE = "chisel-r9-distance-refined-v6"
STREET_RECIPES = (EXPOSURE_STREET_RECIPE, COMPOSITE_STREET_RECIPE)
API_STREET_RECIPES = {"standard": EXPOSURE_STREET_RECIPE, "ultra": COMPOSITE_STREET_RECIPE}

# User-selected default following the turning-clip comparison. This does not
# establish quality across drives; existing jobs retain their accepted options.
CURRENT_STREET_RECIPE = COMPOSITE_STREET_RECIPE
CURRENT_RECIPE_VERSION = "tesla-atlas-traffic-v6"
