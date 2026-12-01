from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

ROLES = ("front", "back", "left_pillar", "right_pillar", "left_repeater", "right_repeater")


@dataclass(frozen=True)
class Settings:
    project_root: Path
    data_dir: Path
    api_url: str = "http://127.0.0.1:8008"
    max_file_bytes: int = 1024 * 1024 * 1024

    @classmethod
    def from_env(cls):
        root = Path(os.environ.get("RIG_PROJECT_ROOT", Path(__file__).resolve().parents[2])).resolve()
        return cls(
            root,
            Path(os.environ.get("RIG_PIPELINE_DATA", root / "data/rig-pipeline")).resolve(),
            os.environ.get("RIG_API_URL", "http://127.0.0.1:8008").rstrip("/"),
            int(os.environ.get("RIG_MAX_FILE_BYTES", 1024**3)),
        )

    @property
    def python(self):
        return Path(
            os.environ.get("RIG_PROCESSING_PYTHON", self.project_root / "data/tools/reconstruction-venv/bin/python")
        )

    def initialize(self):
        self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        (self.data_dir / "jobs").mkdir(exist_ok=True, mode=0o700)

    def processing_options(self):
        return {"project_root": self.project_root, "python": self.python}
