"""Assert a running release stack: SPA deep link, no `/api` shadowing, readiness and mode."""

import argparse
import json
from urllib.error import HTTPError
from urllib.request import urlopen

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--mode", choices=("self_hosted", "demo"), required=True)
parser.add_argument("--port", default="8000")
arguments = parser.parse_args()
base = f"http://127.0.0.1:{arguments.port}"


def get(path: str) -> tuple[int, bytes]:
    try:
        with urlopen(base + path, timeout=5) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


for page in ("/", "/findings", "/privacy"):
    status, body = get(page)
    assert status == 200 and b"<title>Citeframe</title>" in body, page
status, body = get("/api/v1/nope")
assert status == 404 and json.loads(body)["error"]["code"] == "not_found"
assert get("/api/v1/health/ready") == (200, b'{"status":"ready"}')
capabilities = json.loads(get("/api/v1/capabilities")[1])
assert capabilities["deployment_mode"] == arguments.mode
assert capabilities["live_ai_enabled"] is False
if arguments.mode == "demo":
    samples = json.loads(get("/api/v1/documents")[1])
    assert samples["total"] >= 3 and all(i["status"] == "ready" for i in samples["items"])
print("Release smoke passed")
