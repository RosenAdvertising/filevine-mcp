"""In-process HTTP responses and a Filevine client without stored credentials."""

from typing import Any, cast

from filevine_mcp import client


class Response:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code = status
        self.ok = 200 <= status < 400
        self._body = body
        self.headers = headers or {}
        self.content = b"" if body is None else b"present"

    def json(self):
        return self._body


class Session:
    def __init__(self, results):
        self.results = iter(results)
        self.calls = []
        self.headers = {}

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        result = next(self.results)
        if isinstance(result, Exception):
            raise result
        return result


def make_client(session) -> Any:
    instance = cast(Any, client.FileVineClient.__new__(client.FileVineClient))
    instance.tm = type(
        "Tokens",
        (),
        {
            "is_expired": lambda self: False,
            "fetch": lambda self: None,
            "get_valid_token": lambda self: "fake-token",
        },
    )()
    instance.session = session
    return instance
