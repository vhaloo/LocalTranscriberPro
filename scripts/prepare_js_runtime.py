"""Validate the build-time Node runtime and preserve its redistribution license."""

from __future__ import annotations

import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path


def _validate_license(content: bytes) -> None:
    if len(content) > 1024 * 1024 or b"Node.js" not in content or b"Permission" not in content:
        raise ValueError("Invalid Node redistribution license")


def _download_license(version: str) -> bytes:
    url = f"https://raw.githubusercontent.com/nodejs/node/{version}/LICENSE"
    api = urllib.request.Request(
        f"https://api.github.com/repos/nodejs/node/contents/LICENSE?ref={version}",
        headers={"Accept": "application/vnd.github.raw+json"},
    )
    for endpoint, delay in ((url, 1), (api, 3), (url, 9), (api, 0)):
        try:
            with urllib.request.urlopen(endpoint, timeout=30) as response:
                content = response.read(1024 * 1024 + 1)
            _validate_license(content)
            return content
        except (urllib.error.URLError, TimeoutError) as error:
            if not delay or (isinstance(error, urllib.error.HTTPError) and error.code not in {429, 500, 502, 503, 504}):
                raise
            time.sleep(delay)
    raise RuntimeError("Could not prepare the Node license")


def main() -> None:
    executable = shutil.which("node")
    if not executable:
        raise RuntimeError("Node >=22 is required to package online-video support")
    version = subprocess.check_output([executable, "--version"], text=True).strip()
    match = re.fullmatch(r"v(\d+)\.\d+\.\d+", version)
    if not match or int(match.group(1)) < 22:
        raise RuntimeError("Node >=22 is required to package online-video support")
    folder = Path(__file__).resolve().parents[1] / "artifacts" / "vendor" / "node"
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / "version.txt"
    license_file = folder / "LICENSE.txt"
    if not license_file.is_file() or not marker.is_file() or marker.read_text(encoding="utf-8").strip() != version:
        license_file.write_bytes(_download_license(version))
        marker.write_text(version + "\n", encoding="utf-8")
    _validate_license(license_file.read_bytes())
    print(f"Packaging Node {version} and its license")


if __name__ == "__main__":
    main()
