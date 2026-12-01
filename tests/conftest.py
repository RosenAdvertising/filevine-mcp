"""Shared fixtures for the offline regression suite."""

from unittest.mock import Mock

import pytest

from filevine_mcp import client, server


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv(
        "FILEVINE_ALLOWED_DESTINATION_HOSTS",
        ".example.com,8.8.8.8,2606:4700:4700::1111",
    )
    instance = object.__new__(client.FileVineClient)
    instance.post = Mock(return_value={"ok": True})
    instance.put = Mock(return_value={"ok": True})
    monkeypatch.setattr(server, "FileVineClient", lambda: instance)
    return instance
