#!/usr/bin/env python3
"""Loopback-only, read-only media server with bounded HTTP range streaming."""
import argparse
import json
import mimetypes
import re
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from catalog import load_catalog

ROOT = Path(__file__).resolve().parent
PORT = 8765
REPLAYS = ROOT.parent / 'data/reconstruction/alignment-002/replays'


def byte_range(header, size):
    if header is None:
        return 0, size - 1, False
    match = re.fullmatch(r'bytes=(\d*)-(\d*)', header)
    if not match or not any(match.groups()):
        raise ValueError('Invalid range')
    first, last = match.groups()
    if not first:
        length = int(last)
        if length <= 0:
            raise ValueError('Invalid suffix')
        start, end = max(0, size - length), size - 1
    else:
        start, end = int(first), min(int(last) if last else size - 1, size - 1)
    if start >= size or start > end:
        raise ValueError('Unsatisfiable range')
    return start, end, True


class Handler(BaseHTTPRequestHandler):
    def do_HEAD(self):
        self.serve(head=True)

    def do_GET(self):
        self.serve(head=False)

    def serve(self, head):
        if self.headers.get('Host') not in (f'127.0.0.1:{PORT}', f'localhost:{PORT}'):
            self.send_error(403)
            return
        origin = self.headers.get('Origin')
        if origin and origin not in (f'http://127.0.0.1:{PORT}', f'http://localhost:{PORT}'):
            self.send_error(403)
            return
        path = urlsplit(self.path).path
        if path == '/api/replay':
            file = REPLAYS/'active.json'
        elif path.startswith('/replay-data/'):
            candidate = (REPLAYS / path.removeprefix('/replay-data/')).resolve()
            if candidate.is_relative_to(REPLAYS.resolve()) and candidate.suffix in {'.json','.bin','.jpg','.mp4'}:
                file = candidate
            else:
                file = None
        elif path in ('/api/catalog', '/api/health'):
            payload = self.server.catalog_bytes if path.endswith('catalog') else b'{"app":"tesla-local-viewer","version":1}'
            self.send_response(200)
            self.common_headers('application/json', len(payload))
            self.end_headers()
            if not head:
                self.wfile.write(payload)
            return
        elif path.startswith('/reconstruction/'):
            preview = ROOT.parent / 'data/reconstruction/dynamic-pilot-001/depth-preview'
            candidate = (preview / path[len('/reconstruction/'):]).resolve()
            try:
                candidate.relative_to(preview.resolve())
                file = candidate if candidate.suffix in {'.json', '.depth', '.jpg'} else None
            except ValueError:
                file = None
        elif path.startswith('/world-data/'):
            preview = ROOT.parent / 'data/reconstruction/alignment-002/world-preview'
            candidate = (preview / path[len('/world-data/'):]).resolve()
            try:
                candidate.relative_to(preview.resolve())
                file = candidate if candidate.suffix in {'.json', '.bin', '.jpg'} else None
            except ValueError:
                file = None
        elif path.startswith('/vendor/'):
            vendor = {'/vendor/three.module.js': 'build/three.module.js',
                      '/vendor/three.core.js': 'build/three.core.js',
                      '/vendor/addons/controls/OrbitControls.js': 'examples/jsm/controls/OrbitControls.js'}
            file = ROOT / 'node_modules/three' / vendor[path] if path in vendor else None
        elif path.startswith('/media/'):
            file = self.server.media.get(path[len('/media/'):])
        else:
            allowed = {'/': 'index.html', '/index.html': 'index.html', '/styles.css': 'styles.css',
                       '/world': 'replay.html' if (REPLAYS/'active.json').is_file() else 'world.html',
                       '/world/points': 'world.html', '/replay.css':'replay.css', '/replay-scene.js':'replay-scene.js',
                       '/replay-reference.js':'replay-reference.js','/replay-app.js':'replay-app.js',
                       '/replay-assets.js':'replay-assets.js','/replay-sampling.js':'replay-sampling.js', '/world.css': 'world.css', '/world-app.js': 'world-app.js',
                       '/world-scene.js': 'world-scene.js', '/depth': 'depth.html', '/depth.css': 'depth.css', '/depth-app.js': 'depth-app.js',
                       '/depth-scene.js': 'depth-scene.js', '/app.js': 'app.js', '/player.js': 'player.js', '/timeline.js': 'timeline.js'}
            file = ROOT / 'app' / allowed[path] if path in allowed else None
        if file is None or not file.is_file():
            self.send_error(404)
            return
        size = file.stat().st_size
        try:
            start, end, partial = byte_range(self.headers.get('Range'), size)
        except ValueError:
            self.send_response(416)
            self.send_header('Content-Range', f'bytes */{size}')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        self.send_response(206 if partial else 200)
        self.common_headers(mimetypes.guess_type(file.name)[0] or 'application/octet-stream', end-start+1)
        self.send_header('Accept-Ranges', 'bytes')
        if partial:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.end_headers()
        if head:
            return
        try:
            with file.open('rb') as stream:
                stream.seek(start)
                remaining = end-start+1
                while remaining:
                    chunk = stream.read(min(256 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass  # Seeking cancels the browser's previous range request.

    def common_headers(self, content_type, length):
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(length))
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Content-Security-Policy', "default-src 'self'; media-src 'self'; style-src 'self'; script-src 'self' 'sha256-xKC5iFyQS8Rg2vT8X0L9L5p2MBtIeO2cFdQA+73n0ZA='; img-src 'self'; frame-ancestors 'none'")

    def log_message(self, *_args):
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--open', action='store_true')
    args = parser.parse_args()
    catalog, media = load_catalog()
    try:
        server = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    except OSError:
        from urllib.request import urlopen
        try:
            health = json.load(urlopen(f'http://127.0.0.1:{PORT}/api/health', timeout=2))
            if health.get('app') != 'tesla-local-viewer':
                raise RuntimeError('Port is in use by another application')
        except Exception as error:
            raise RuntimeError(f'Cannot start Tesla Viewer on port {PORT}: {error}') from error
        if args.open:
            webbrowser.open(f'http://127.0.0.1:{PORT}')
        return
    server.catalog_bytes = json.dumps(catalog).encode()
    server.media = media
    if args.open:
        threading.Timer(0.3, lambda: webbrowser.open(f'http://127.0.0.1:{PORT}')).start()
    print(f'Tesla Viewer: http://127.0.0.1:{PORT} — Ctrl+C to stop', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
