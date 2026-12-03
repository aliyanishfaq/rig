"""Publish each completed event without leaving a partial field after a failed render."""

from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


@contextmanager
def new_event_directory(destination):
    if destination.exists():
        raise FileExistsError(destination)
    with TemporaryDirectory(dir=destination.parent) as work:
        staged = Path(work) / destination.name
        yield staged
        staged.rename(destination)
