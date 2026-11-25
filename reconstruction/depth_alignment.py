"""Fit relative inverse depth to sparse camera-space anchors, with a withheld check."""
import numpy as np
from scipy.optimize import least_squares


def fit_inverse_depth(relative_depth, camera_z):
    valid = np.isfinite(relative_depth) & np.isfinite(camera_z) & (camera_z > 0)
    q, z = relative_depth[valid], camera_z[valid]
    if len(q) < 40:
        raise ValueError('Fewer than 40 usable sparse depth anchors')
    center = float(np.median(q))
    spread = float(np.std(q))
    if spread < 1e-6:
        raise ValueError('Depth anchors have insufficient variation')
    normalization = float(np.median(1/z))
    x, y = (q-center)/spread, (1/z)/normalization
    held = np.arange(len(q)) % 5 == 0
    fit = least_squares(lambda ab: ab[0]*x[~held]+ab[1]-y[~held], [1,1],
                        bounds=([1e-8,-np.inf],[np.inf,np.inf]), loss='soft_l1', f_scale=.1)
    predicted_inverse = fit.x[0]*x[held]+fit.x[1]
    good = predicted_inverse > 0
    relative_errors = np.full(int(held.sum()), np.inf)
    relative_errors[good] = np.abs(1/(predicted_inverse[good]*normalization)-z[held][good])/z[held][good]
    median = float(np.median(relative_errors))
    if not fit.success or not np.isfinite(median) or median > .3:
        raise ValueError(f'Depth-scale check failed: median relative error {median:.3f}')
    slope = float(fit.x[0]*normalization/spread)
    intercept = float((fit.x[1]-fit.x[0]*center/spread)*normalization)
    return {'slope':slope,'intercept':intercept,'anchors':len(q),'withheld_anchors':int(held.sum()),
            'median_withheld_relative_depth_error':median,
            'minimum_depth':float(np.percentile(z,2)*.25),'maximum_depth':float(np.percentile(z,98)*2)}


def evaluate_depth(values, fit):
    inverse = values*fit['slope']+fit['intercept']
    depth = np.full_like(inverse,np.nan)
    positive = inverse > 0
    depth[positive] = 1/inverse[positive]
    return depth
