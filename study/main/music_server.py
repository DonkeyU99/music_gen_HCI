"""Study launcher for concurrent Stability requests; the team's server stays unchanged."""
import argparse
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import threading
import time
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import server as shared


class MusicSlots:
    """Bound music jobs across all study spaces; retain per-request queue timing."""
    def __init__(self, limit):
        if type(limit) is not int or not 1 <= limit <= 12:
            raise ValueError('Music concurrency must be between 1 and 12.')
        self.limit = limit
        self.slots = threading.BoundedSemaphore(limit)
        self.local = threading.local()

    def __enter__(self):
        start = time.monotonic()
        self.slots.acquire()
        self.local.wait = time.monotonic() - start
        return self

    def __exit__(self, *args):
        self.slots.release()

    def wait_seconds(self):
        return getattr(self.local, 'wait', 0)


def configure(engine, concurrency=4):
    # Called once at startup. Only the remote API adapter is stateless per job;
    # local GPU engines must keep the team's original serial execution.
    if not isinstance(engine, shared.StabilityAPI):
        raise ValueError('Parallel study music requires the Stability API adapter.')
    slots = MusicSlots(concurrency)
    shared.LOCK = slots

    class MusicHandler(shared.Handler):
        model = engine

        def send(self, code, body, ctype, **headers):
            if urlparse(self.path).path == '/health' and code == 200:
                body = json.dumps({**json.loads(body), 'musicConcurrency': slots.limit}).encode()
            if code == 200 and ctype == 'audio/wav':
                headers['X-Music-Queue-Seconds'] = f'{slots.wait_seconds():.6f}'
            return super().send(code, body, ctype, **headers)

        def log_message(self, fmt, *args):
            # Do not log query strings containing participant-written prompts.
            pass

    return MusicHandler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8772)
    parser.add_argument('--engine', choices=['stability'], default='stability')
    parser.add_argument('--music-concurrency', type=int, choices=range(1, 13), default=4)
    args = parser.parse_args()
    key = os.environ.get('STABILITY_API_KEY')
    if not key:
        parser.error('Set STABILITY_API_KEY in the runtime environment.')
    handler = configure(shared.StabilityAPI(key), args.music_concurrency)
    http = ThreadingHTTPServer(('127.0.0.1', args.port), handler)
    print(f'Stability study music ready on 127.0.0.1:{args.port}; '
          f'up to {args.music_concurrency} music jobs at once.', flush=True)
    http.serve_forever()


if __name__ == '__main__':
    main()
