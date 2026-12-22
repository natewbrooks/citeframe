"""Assert the running local UI, same-origin proxy, and backend health."""

import argparse
import json
from urllib.error import HTTPError
from urllib.request import urlopen

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--database-down", action="store_true")
arguments = parser.parse_args()
with urlopen("http://127.0.0.1:5173", timeout=5) as response:
    assert b"Citeframe" in response.read()
for port in (8000, 5173):
    with urlopen(f"http://127.0.0.1:{port}/api/v1/health/live", timeout=5) as response:
        assert json.load(response) == {"status": "alive"}
    try:
        response = urlopen(f"http://127.0.0.1:{port}/api/v1/health/ready", timeout=5)
    except HTTPError as error:
        assert arguments.database_down and error.code == 503
        assert json.load(error) == {"status": "unavailable"}
    else:
        with response:
            assert not arguments.database_down
            assert json.load(response) == {"status": "ready"}
print("Local stack smoke passed")
