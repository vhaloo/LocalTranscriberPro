"""Native packaged CPU recognition and bundled offline-voice smoke checks."""
from __future__ import annotations

import argparse
import functools
import hashlib
import http.server
import json
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

import requests
from platformdirs import user_cache_dir

SAMPLE_SHA256 = "63a4b1e4c1dc655ac70961ffbf518acd249df237e5a0152faae9a4a836949715"


def prepare_sample(folder):
    """Require the same test recording for all builds and installer checks."""
    sample = folder / "jfk.flac"
    cached = folder.parent / "packaged-smoke" / "jfk.flac"
    if cached.is_file() and hashlib.sha256(cached.read_bytes()).hexdigest() == SAMPLE_SHA256:
        if sample != cached:
            shutil.copyfile(cached, sample)
        return sample
    last_error = None
    for url in (
        "https://raw.githubusercontent.com/openai/whisper/main/tests/jfk.flac",
        "https://api.github.com/repos/openai/whisper/contents/tests/jfk.flac?ref=main",
    ):
        try:
            response = requests.get(url, headers={"Accept": "application/vnd.github.raw+json"}, timeout=60)
            response.raise_for_status()
        except requests.RequestException as error:
            last_error = error
            continue
        if hashlib.sha256(response.content).hexdigest() != SAMPLE_SHA256:
            raise ValueError("Unexpected test recording")
        sample.write_bytes(response.content)
        return sample
    raise RuntimeError("Test recording unavailable") from last_error


if __name__ == '__main__':
    from faster_whisper import WhisperModel

    parser = argparse.ArgumentParser()
    parser.add_argument('executable', type=Path)
    parser.add_argument('--folder', type=Path, default=Path('artifacts/packaged-smoke'))
    parser.add_argument('--case', type=int, choices=range(6), help='Run one native case when investigating a fixture failure')
    args = parser.parse_args()
    executable = args.executable.resolve()
    folder = args.folder.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    sample = prepare_sample(folder)
    # Prepare locally before the genuine executable is required to stay offline.
    model = WhisperModel('tiny', device='cpu', download_root=str(Path(user_cache_dir('LocalTranscriberPro', 'Vhaloo')) / 'models'))
    del model
    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def handle(self):
            try:
                super().handle()
            except (ConnectionResetError, BrokenPipeError):
                # Extractors may stop a format probe before consuming its body.
                pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(QuietHandler, directory=str(folder)))
    server.daemon_threads = True
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    # Repository checkouts can be synchronized or read-only on a workstation.
    # Keep transient imports in the OS temp area, independently of saved reports.
    temporary_import = tempfile.TemporaryDirectory(prefix='ltp-packaged-import-')
    import_folder = Path(temporary_import.name).resolve()
    assert import_folder.parent == Path(tempfile.gettempdir()).resolve()
    cases = [
        ['--smoke-test', str(sample), '--model', 'tiny', '--device', 'cpu', '--offline'],
        ['--voice-test', 'fr', '--voice-text', 'Bonjour, ceci est une vérification locale.', '--offline'],
        ['--voice-test', 'en', '--voice-text', 'Hello, this is a local verification.', '--offline'],
        ['--youtube-test', f'http://127.0.0.1:{server.server_port}/jfk.flac', '--model', 'tiny', '--device', 'cpu', '--offline'],
        ['--smoke-test', str(sample), '--model', 'tiny', '--device', 'cpu-virtual', '--offline'],
        ['--translation-runtime-test', '--offline'],
    ]
    try:
        for index, command in enumerate(cases):
            if args.case is not None and args.case != index:
                continue
            report = folder / f'report-{index}.json'
            diagnostic = import_folder / report.name if index == 3 else report
            completed = subprocess.run([str(executable), *command, '--diagnostic-output', str(diagnostic)], timeout=300)
            if diagnostic != report and diagnostic.is_file():
                shutil.copyfile(diagnostic, report)
            if not report.is_file():
                raise RuntimeError(f'Packaged diagnostic {index} exited {completed.returncode} without a report')
            result = json.loads(report.read_text('utf-8'))
            assert completed.returncode == 0 and result['success'], result
            if index in (0, 3, 4):
                assert result['status']['model_id'] == 'tiny' and result['status']['device'] == 'cpu'
                assert result['progress_completed']
            if index == 4:
                assert result['status']['memory_mode'] == 'virtual' and result['status']['worker_pid']
                assert result['status']['requested_device'] == 'cpu-virtual' and not result['status']['fallback_reason']
            if index == 5:
                assert result['tokenizer_version'] == '0.2.2' and result['cpu_compute_types'] and result['worker_pid']
        assert not list((import_folder / 'youtube-qa').glob('ltp-video-*')), 'Online import left temporary audio behind'
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)
        temporary_import.cleanup()
    if args.case is None:
        print('Native CPU ASR, isolated CPU paging, translation tokenizer, bundled voices and HTTP audio import passed.')
    else:
        print(f'Native packaged case {args.case} passed.')
