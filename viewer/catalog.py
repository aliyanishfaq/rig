"""Read-only projection of the existing event index."""
import json
from pathlib import Path

INDEX = Path(__file__).resolve().parents[1] / 'data/Tesla Event Index 2026-11-23/event-index.json'


def load_catalog():
    index = json.loads(INDEX.read_text())
    media = {}
    clips = {}
    for clip in index['clips']:
        if not clip.get('segment_id') or not clip.get('output'):
            continue
        media[str(clip['id'])] = Path(clip['output'])
        clips[str(clip['id'])] = {key: clip.get(key) for key in (
            'id', 'camera', 'camera_basis', 'capture_start_utc', 'duration_seconds',
            'quality_flags', 'group', 'location_tags')}
    return {'events': index['events'], 'clips': clips, 'summary': index['summary']}, media
