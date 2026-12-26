import io
import urllib.error
from unittest.mock import Mock

import pytest

from scripts import prepare_js_runtime


def test_license_retry_is_bounded_and_uses_matching_version(monkeypatch):
    url = "https://raw.githubusercontent.com/nodejs/node/v22.12.0/LICENSE"
    response = b"Node.js test. Permission granted."
    request = Mock(side_effect=[urllib.error.HTTPError(url, 503, "busy", {}, None),
                                TimeoutError(), io.BytesIO(response)])
    delays = []
    monkeypatch.setattr(prepare_js_runtime.urllib.request, "urlopen", request)
    monkeypatch.setattr(prepare_js_runtime.time, "sleep", delays.append)
    assert prepare_js_runtime._download_license("v22.12.0") == response
    assert delays == [1, 3]
    first, fallback, last = request.call_args_list
    assert first.args == last.args == (url,)
    assert fallback.args[0].full_url == "https://api.github.com/repos/nodejs/node/contents/LICENSE?ref=v22.12.0"


def test_missing_or_invalid_license_stops_packaging(monkeypatch):
    request = Mock(side_effect=[urllib.error.HTTPError("", 404, "missing", {}, None), io.BytesIO(b"error page")])
    monkeypatch.setattr(prepare_js_runtime.urllib.request, "urlopen", request)
    with pytest.raises(urllib.error.HTTPError):
        prepare_js_runtime._download_license("v22.12.0")
    with pytest.raises(ValueError):
        prepare_js_runtime._download_license("v22.12.0")
    assert request.call_count == 2
