"""Recover front-only odometry when wide turns disrupt SIFT tracking."""

import argparse
import json
from pathlib import Path
import shutil
import numpy as np
import pycolmap
from calibration_turn import front_odometry_settings


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("sequence", type=Path)
    args = parser.parse_args()
    output = args.sequence / "front-turn-learned"
    pair_dir = output / "learned-pairs"
    if json.loads((pair_dir / "report.json").read_text())["status"] != "ready":
        raise ValueError("Appearance matching incomplete")
    db_path = output / "database.db"
    if db_path.exists():
        raise FileExistsError(db_path)
    shutil.copy2(args.sequence / "front-turn-transfer" / "database.db", db_path)
    db = pycolmap.Database(str(db_path))
    db.clear_keypoints()
    db.clear_descriptors()
    db.clear_matches()
    db.clear_two_view_geometries()
    front = {im.name: im for im in db.read_all_images() if im.name.startswith("front/")}
    points = {}
    pairs = []
    for path in sorted(pair_dir.glob("*-front-*.npz")):
        left, _, right = path.stem.split("-")
        a, b = f"front/{left}.jpg", f"front/{right}.jpg"
        with np.load(path) as data:
            ids = data["ids"].astype(np.uint32)
            for name, ind, xy in (
                (a, ids[:, 0], data["xy0"]),
                (b, ids[:, 1], data["xy1"]),
            ):
                pixels = points.setdefault(name, {})
                pixels.update(zip(ind.tolist(), xy))
            db.write_matches(front[a].image_id, front[b].image_id, ids)
        pairs.append(a + " " + b)
    for name, pixels in points.items():
        keypoints = np.zeros((max(pixels, default=-1) + 1, 2), dtype=np.float32)
        for idx, xy in pixels.items():
            keypoints[idx] = xy
        db.write_keypoints(front[name].image_id, keypoints)
    db.close()
    pair_file = output / "front-pairs.txt"
    pair_file.write_text("\n".join(pairs) + "\n")
    pycolmap.verify_matches(str(db_path), str(pair_file))
    settings = front_odometry_settings(list(front))
    model_dir = output / "front-odometry"
    model_dir.mkdir()
    models = pycolmap.incremental_mapping(
        str(db_path), str(args.sequence / "images"), str(model_dir), options=settings
    )
    counts = sorted([model.num_reg_images() for model in models.values()], reverse=True)
    (output / "odometry.json").write_text(
        json.dumps(
            {
                "front_registered_views_per_component": counts,
                "raw_front_image_pairs": len(pairs),
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
