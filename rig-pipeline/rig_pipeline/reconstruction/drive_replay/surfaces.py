"""Binary vertex layout consumed by shared world-bundle preparation."""

import numpy as np

MAP_VERTEX = np.dtype([("xyz", "<f4", (3,)), ("color", "u1", (4,))])
