"""Sparse Levenberg-Marquardt on poses, sparse points, lenses, and camera timing.

The held-out feature coordinates are never adjusted. Each camera is rigid in the
vehicle frame. Timestamp offset and optional rolling readout are global per sensor.
"""

from itertools import accumulate

import numpy as np
from scipy.sparse import coo_matrix, diags, vstack
from scipy.sparse.linalg import spsolve
from timed_projection import image_velocity, project


def optimize(state, observations, seconds, fisheye, prior_offsets, max_iterations=30):
    groups = ("ego", "sensor", "lens", "timing", "points")
    sizes = [state[g].size for g in groups]
    starts = np.array([0] + list(accumulate(sizes))[:-1])
    columns = {
        g: np.arange(start, start + state[g].size).reshape(state[g].shape)
        for g, start in zip(groups, starts)
    }
    # Fix world origin, front as the rig reference, and one length to remove scale gauge.
    baseline_component = 3 + int(np.argmax(abs(state["sensor"][1, 3:])))
    fixed = np.concatenate(
        (
            columns["ego"][0],
            columns["sensor"][0],
            columns["timing"][0, :1],
            columns["sensor"][1, [baseline_component]],
        )
    )
    mask = np.ones(sum(sizes), dtype=bool)
    mask[fixed] = False
    cam, t, point, xy, offsets, rows = observations
    observation_rows = np.arange(2 * len(cam)).reshape(-1, 2)
    ids = {"sensor": cam, "ego": t, "points": point, "lens": cam, "timing": cam}
    coords = [np.repeat(columns[g][ids[g]], 2, axis=0) for g in groups]
    col = np.concatenate([v.ravel() for v in coords])
    row = np.concatenate(
        [
            np.broadcast_to(observation_rows.reshape(-1, 1), v.shape).ravel()
            for v in coords
        ]
    )
    damp = 0.001
    widths = np.array([0.008, 0.018])

    def timing_prior(s):
        return (
            (
                s["timing"]
                - np.column_stack((prior_offsets, np.zeros_like(prior_offsets)))
            )
            / widths
        ).ravel()

    def predict(s, velocity):
        return project(
            s["ego"],
            s["sensor"],
            s["lens"],
            s["timing"],
            s["points"][point],
            cam,
            t,
            offsets,
            rows,
            velocity,
            fisheye,
        )

    def objective(residual, s):
        return (2 * (np.sqrt(1 + np.sum(residual**2, axis=1)) - 1)).sum() + np.sum(
            timing_prior(s) ** 2
        )

    history = []
    for iteration in range(max_iterations):
        velocity = image_velocity(state["ego"], seconds)
        pred = predict(state, velocity)
        res = pred - xy
        weight = (1 + np.sum(res**2, axis=1)) ** (-0.25)
        parts = []
        for group in groups:
            block = []
            for j in range(state[group].shape[1]):
                eps = 0.001 if group == "lens" and j < 4 else 1e-6
                state[group][:, j] += eps
                delta = (predict(state, velocity) - pred) / eps
                state[group][:, j] -= eps
                block.append(delta * weight[:, None])
            parts.append(np.stack(block, axis=-1).ravel())
        jac = coo_matrix(
            (np.concatenate(parts), (row, col)), shape=(2 * len(cam), sum(sizes))
        ).tocsr()[:, mask]
        pc = columns["timing"].ravel()
        priorjac = coo_matrix(
            (np.tile(1 / widths, len(prior_offsets)), (np.arange(len(pc)), pc)),
            shape=(len(pc), sum(sizes)),
        ).tocsr()[:, mask]
        jac = vstack([jac, priorjac]).tocsr()
        gradient = jac.T @ np.concatenate(
            ((res * weight[:, None]).ravel(), timing_prior(state))
        )
        normal = (jac.T @ jac).tocsc()
        diagonal = np.maximum(normal.diagonal(), 1e-6)
        current = objective(res, state)
        improved = False
        for attempt in range(6):
            step = np.zeros(sum(sizes))
            step[mask] = spsolve(normal + diags(diagonal * damp), -gradient)
            trial = {g: state[g] + step[columns[g]] for g in groups}
            trial_cost = objective(
                predict(trial, image_velocity(trial["ego"], seconds)) - xy, trial
            )
            if trial_cost < current:
                state = trial
                damp = max(damp / 2, 1e-9)
                improved = True
                break
            damp *= 5
        history.append(float(min(current, trial_cost)))
        print(iteration, round(history[-1], 3), flush=True)
        if not improved or (current - trial_cost) / max(current, 1) < 1e-6:
            break
    return state, history
