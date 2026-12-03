"""Select timestamped camera samples without modifying the source archive."""
from bisect import bisect_left
from datetime import datetime
from pathlib import Path
import json
import subprocess

CAMERAS = ('front', 'back', 'left_pillar', 'right_pillar', 'left_repeater', 'right_repeater')
import os
ROOT = Path(os.environ.get("RIG_PROJECT_ROOT", Path(__file__).resolve().parents[3])).resolve()
INDEX = ROOT / 'data/Tesla Event Index 2026-11-23/event-index.json'


def timestamp(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()


def nearest_sample(times, target):
    """Return the closest actual presentation timestamp, preferring earlier on a tie."""
    if not times:
        raise ValueError('Video contains no timestamped frames')
    position = bisect_left(times, target)
    candidates = [i for i in (position-1, position) if 0 <= i < len(times)]
    return min(candidates, key=lambda i: (abs(times[i]-target), i))


def probe_frames(path):
    result = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
        '-show_frames', '-show_entries', 'frame=best_effort_timestamp_time', '-of', 'json', str(path)],
        capture_output=True, text=True, check=True)
    frames = json.loads(result.stdout)['frames']
    if any('best_effort_timestamp_time' not in frame for frame in frames):
        raise ValueError(f'Frame without presentation timestamp: {path}')
    times = [float(frame['best_effort_timestamp_time']) for frame in frames]
    if times != sorted(times):
        raise ValueError(f'Nonmonotonic presentation timestamps: {path}')
    return times


def select_segment(segment_id, allow_partial=False):
    index = json.loads(INDEX.read_text())
    clips = {clip['id']:clip for clip in index['clips']}
    for event in index['events']:
        for segment in event['segments']:
            if segment['id'] == segment_id:
                if not allow_partial and set(segment['camera_clip_ids']) != set(CAMERAS):
                    raise ValueError('Pilot requires all six cameras')
                if len(segment['camera_clip_ids']) < 3:
                    raise ValueError('Calibration requires at least three available cameras')
                selected = {camera:clips[clip_id] for camera,clip_id in segment['camera_clip_ids'].items()}
                for clip in selected.values():
                    if not clip['output'] or not clip['duration_seconds']:
                        raise ValueError('Pilot contains unreadable video')
                    if any(flag.startswith(('damaged_', 'visible_corruption')) for flag in clip['quality_flags']):
                        raise ValueError('Pilot contains known damaged footage')
                return event,segment,selected
    raise ValueError(f'Segment not found: {segment_id}')
