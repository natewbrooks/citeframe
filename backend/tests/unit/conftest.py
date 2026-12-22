"""Shared unit fixtures."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest


@pytest.fixture
def server():
    """Serves `server.replies` in order, then repeats the last. Records requests."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            size = int(self.headers["Content-Length"])
            body = json.loads(self.rfile.read(size))
            state.requests.append(
                (self.path, {k.lower(): v for k, v in self.headers.items()}, body)
            )
            status, reply, delay = state.replies[
                min(len(state.requests), len(state.replies)) - 1
            ]
            time.sleep(delay)
            payload = json.dumps(reply(body) if callable(reply) else reply).encode()
            try:
                self.send_response(status)
                self.end_headers()
                self.wfile.write(payload)
            except OSError:
                pass

        def log_message(self, *args):
            pass

    state = HTTPServer(("127.0.0.1", 0), Handler)
    state.requests, state.replies = [], []
    thread = threading.Thread(target=state.serve_forever, daemon=True)
    thread.start()
    yield state
    state.shutdown()
    state.server_close()
