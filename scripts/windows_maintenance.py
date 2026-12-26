"""Build and verify maintenance packages between two signed Windows releases.

Use python -m scripts.windows_maintenance from the repository root. The
source and destination are installed by the workflow in the runner's temp
directory. Only the application executable and its runtime are in scope.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
from pathlib import Path, PureWindowsPath

from src.release_signature import verify_manifest

EXE = "LocalTranscriberPro.exe"
UPDATE = "LocalTranscriberPro-Maintenance.exe"


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_package(directory, version):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Expected a release version")
    name = f"LocalTranscriberPro-{version}-Windows-x64-Setup.exe"
    package = directory / name
    signed = verify_manifest(
        (directory / "release-manifest.json").read_bytes(),
        (directory / "release-manifest.sig").read_bytes(),
        version, name, package.stat().st_size,
    )
    if signed != checksum(package):
        raise ValueError("Installer does not match its signed manifest")
    return signed


def safe_name(name):
    """Constrain all generated Inno directives to literal bundle files."""
    relative = PureWindowsPath(name)
    if (relative.as_posix() != name or relative.anchor or ".." in relative.parts
            or (name != EXE and (not name.startswith("_internal/") or len(relative.parts) < 2))
            or re.search(r'[\x00-\x1f":*?{}<>|]', name)
            or any(part.endswith((" ", ".")) for part in relative.parts)):
        raise ValueError(f"Unexpected bundle path: {name!r}")
    return relative


def check_entry(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("Refusing linked installation entries")


def inventory(root):
    check_entry(root)
    check_entry(root / EXE)
    runtime = root / "_internal"
    check_entry(runtime)
    if not runtime.is_dir() or not (root / EXE).is_file():
        raise ValueError("Missing application bundle")
    paths = [root / EXE]
    for parent, children, files in os.walk(runtime, onerror=_raise):
        for name in children + files:
            check_entry(Path(parent) / name)
        paths.extend(Path(parent) / name for name in files)
    result = {}
    for path in sorted(paths):
        name = path.relative_to(root).as_posix()
        safe_name(name)
        result[name] = {"size": path.stat().st_size, "sha256": checksum(path)}
    if len(result) < 2:
        raise ValueError("Empty runtime")
    return result


def _raise(error):
    raise error


def plan(before, after):
    for name in before.keys() | after.keys():
        safe_name(name)
    changed = sorted(name for name, item in after.items() if before.get(name) != item)
    obsolete = sorted(before.keys() - after.keys())
    if EXE not in before or EXE not in after or EXE not in changed:
        raise ValueError("Expected two distinct desktop releases")
    return changed, obsolete


def check_inventory(actual, expected):
    if actual != expected:
        missing = expected.keys() - actual.keys()
        extra = actual.keys() - expected.keys()
        changed = sum(actual[name] != expected[name] for name in actual.keys() & expected.keys())
        raise ValueError(f"Installation mismatch: {len(missing)} missing, {len(extra)} unexpected, "
                         f"{changed} different")
    print(f"Verified all {len(actual)} bundle files.")


def render_script(root, before, after, output):
    src = before["files"]
    dst = after["files"]
    changed, obsolete = plan(src, dst)
    version = after["version"]
    if (not re.fullmatch(r"\d+\.\d+\.\d+", version)
            or not re.fullmatch(r"[a-f0-9]{64}", src[EXE]["sha256"])
            or any(any(c in str(path) for c in '"{}\r\n') for path in (root, output))):
        raise ValueError("Invalid setup parameters")
    total = sum(item["size"] for item in dst.values())
    amount = sum(dst[name]["size"] for name in changed)
    print(f"Replacing {len(changed)} files ({amount:,} bytes), retiring {len(obsolete)} files.")
    if amount >= total:
        raise ValueError("Use the full installer for a complete replacement")
    lines = [
        "[Setup]",
        "AppId={{B73984E1-D932-4C45-A042-CE70D7C29D4A}",
        "AppName=Local Transcriber Pro",
        f"AppVersion={version}",
        "AppPublisher=Vhaloo",
        "AppPublisherURL=https://github.com/vhaloo/LocalTranscriberPro",
        "AppSupportURL=https://github.com/vhaloo/LocalTranscriberPro/issues",
        r"DefaultDirName={localappdata}\Programs\Local Transcriber Pro",
        "PrivilegesRequired=lowest",
        "ArchitecturesAllowed=x64compatible",
        "ArchitecturesInstallIn64BitMode=x64compatible",
        "AppMutex=LocalTranscriberPro-Desktop-v2",
        "CloseApplications=no",
        "RestartApplications=no",
        "DisableDirPage=yes",
        "DisableProgramGroupPage=yes",
        "UninstallDisplayIcon={app}\\" + EXE,
        f"UninstallDisplaySize={total}",
        "ExtraDiskSpaceRequired=1073741824",
        "Compression=lzma2/fast",
        "SolidCompression=yes",
        f"OutputDir={output}",
        f"OutputBaseFilename={Path(UPDATE).stem}",
    ]
    if obsolete:
        lines.append("[InstallDelete]")
        for name in obsolete:
            lines.append('Type: files; Name: "{app}\\' + str(safe_name(name)) + '"')
    lines.append("[Files]")
    for name in changed:
        path = safe_name(name)
        dest = "{app}" if name == EXE else "{app}\\" + str(path.parent)
        lines.append(f'Source: "{root / name}"; DestDir: "{dest}"; Flags: ignoreversion')
    lines.extend([
        "[Code]",
        "function PrepareToInstall(var NeedsRestart: Boolean): String;",
        "var Target: String;",
        "begin",
        "  Result := 'Install the matching previous Windows version first.';",
        "  Target := ExpandConstant('{app}\\LocalTranscriberPro.exe');",
        "  if not FileExists(Target) then Exit;",
        "  if CompareText(GetSHA256OfFile(Target), '" + src[EXE]["sha256"] + "') <> 0 then Exit;",
        "  if not WizardSilent then Exit;",
        "  Result := '';",
        "end;",
    ])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["authenticate", "snapshot", "build", "verify"])
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--version")
    parser.add_argument("--file", choices=["before", "after"])
    args = parser.parse_args()
    folder = args.folder.resolve()
    root = args.root.resolve()
    if args.operation == "authenticate":
        print("Verified installer:", verify_package(folder, args.version))
    elif args.operation == "snapshot":
        if not args.file:
            parser.error("--file is required to write a snapshot")
        digest = verify_package(folder.parent / args.file, args.version)
        data = {"version": args.version, "installer_sha256": digest, "files": inventory(root)}
        (folder / f"{args.file}.json").write_text(json.dumps(data, sort_keys=True), "utf-8")
    elif args.operation == "build":
        before, after = [json.loads((folder / f"{side}.json").read_text("utf-8"))
                         for side in ("before", "after")]
        script = render_script(root, before, after, folder)
        (folder.parent / "maintenance.iss").write_text(script, "utf-8-sig")
    else:
        if not args.file:
            parser.error("--file is required to verify an installation")
        expected = json.loads((folder / f"{args.file}.json").read_text("utf-8"))
        check_inventory(inventory(root), expected["files"])


if __name__ == "__main__":
    main()
