"""In-memory S3 transport hooked in before botocore sends, so retries still run."""

import io
from urllib.parse import parse_qs, unquote, urlparse
from xml.sax.saxutils import escape

from botocore.awsrequest import AWSResponse
from urllib3.response import HTTPResponse

BUCKET = "bucket"


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.faults = []
        self.calls = 0

    def __call__(self, client):
        client.meta.events.register("before-send.s3.*", self.handle)

    def respond(self, url, status, body=b"", headers=None, method="GET"):
        headers = {"Content-Length": str(len(body))} | (headers or {})
        raw = HTTPResponse(
            body=io.BytesIO(body),
            status=status,
            headers=headers,
            preload_content=False,
            request_method=method,
        )
        return AWSResponse(url, status, headers, raw)

    def handle(self, request, **kwargs):
        self.calls += 1
        if self.faults:
            fault = self.faults.pop(0)
            if isinstance(fault, Exception):
                raise fault
            return self.respond(request.url, fault)
        url = urlparse(request.url)
        assert url.scheme == "https"
        bucket, _, key = unquote(url.path).lstrip("/").partition("/")
        assert bucket == BUCKET
        query = parse_qs(url.query, keep_blank_values=True)
        if not key and request.method == "GET":
            return self.list(request.url, query)
        if request.method == "PUT":
            body = request.body
            self.objects[key] = body if isinstance(body, bytes) else body.read()
            return self.respond(request.url, 200, headers={"ETag": '"x"'})
        if key not in self.objects:
            code = b"<Error><Code>NoSuchKey</Code></Error>"
            return self.respond(
                request.url, 404, code if request.method == "GET" else b""
            )
        if request.method == "DELETE":
            del self.objects[key]
            return self.respond(request.url, 204)
        data = self.objects[key]
        if request.method == "HEAD":
            return self.respond(
                request.url,
                200,
                headers={"Content-Length": str(len(data))},
                method="HEAD",
            )
        return self.respond(request.url, 200, data)

    def list(self, url, query):
        prefix = query.get("prefix", [""])[0]
        after = query.get("start-after", [""])[0]
        limit = int(query["max-keys"][0])
        keys = sorted(k for k in self.objects if k.startswith(prefix) and k > after)
        page = keys[:limit]
        contents = "".join(f"<Contents><Key>{escape(k)}</Key></Contents>" for k in page)
        truncated = "true" if len(keys) > limit else "false"
        body = (
            "<ListBucketResult>"
            f"<IsTruncated>{truncated}</IsTruncated>{contents}"
            "</ListBucketResult>"
        )
        return self.respond(
            url, 200, body.encode(), {"Content-Type": "application/xml"}
        )
