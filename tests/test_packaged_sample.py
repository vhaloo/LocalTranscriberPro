import hashlib
from unittest.mock import Mock

import pytest
import requests

from scripts import validate_frozen


def test_packaged_checks_reuse_the_identical_sample_after_fallback(tmp_path, monkeypatch):
    data = b"fixture"
    monkeypatch.setattr(validate_frozen, "SAMPLE_SHA256", hashlib.sha256(data).hexdigest())
    request = Mock(side_effect=[requests.HTTPError("503"), Mock(content=data)])
    monkeypatch.setattr(validate_frozen.requests, "get", request)
    for name in ("packaged-smoke", "windows-installed-smoke"):
        destination = tmp_path / name
        destination.mkdir()
        path = validate_frozen.prepare_sample(destination)
        assert path.parent == destination and path.read_bytes() == data
    assert request.call_count == 2
    assert request.call_args.args[0].startswith("https://api.github.com/repos/openai/whisper/")


def test_packaging_rejects_substituted_audio(tmp_path, monkeypatch):
    monkeypatch.setattr(validate_frozen.requests, "get", Mock(return_value=Mock(content=b"invalid")))
    with pytest.raises(ValueError, match="Unexpected"):
        validate_frozen.prepare_sample(tmp_path)
    assert not (tmp_path / "jfk.flac").exists()
