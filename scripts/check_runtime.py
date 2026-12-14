"""Black-box smoke for an isolated local pilot with no API key. Does not trigger generation."""
import json
import sys
from urllib.request import Request, urlopen
from urllib.error import HTTPError

base = sys.argv[1].rstrip("/")
if not base.startswith("http://127.0.0.1:"):
    raise SystemExit("Use a loopback test server")


def fetch(route, data=None, status=200):
    req = Request(base + route, data=json.dumps(data).encode() if data else None,
                  headers={"Content-Type": "application/json"})
    try:
        result = urlopen(req, timeout=4)
    except HTTPError as e:
        result = e
    with result:
        assert result.status == status, (route, result.status)
        return result.read()


assert not json.loads(fetch("/readyz"))["model_configured"]
assert b"pilot.js" in fetch("/")
for name in ("pilot.js", "pilot.css", "audio.js", "capture.worklet.js", "landscape.js"):
    assert fetch("/static/" + name)
fetch("/classic", status=404)
fetch("/static/index.html", status=404)
answer = json.loads(fetch("/api/ask", {"question":"I worry about exam results","mode":"guide"}))
assert answer["kind"] == "fallback" and answer["verses"] and "trace" not in answer
assert json.loads(fetch("/api/ask", {"question":"I feel sad","mode":"listen"}))["kind"] == "listen"
print("Runtime smoke passed")
