"""Safe cross-platform updates from GitHub Releases."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.request import Request, urlopen
import zipfile

from . import config

RELEASE_API = "https://api.github.com/repos/Hu-MARX/MAC/releases/latest"
CURRENT_VERSION = config.APP_VERSION
_EXCLUDED = {".git", ".venv", "data", "backups", ".pytest_cache"}


def _read_url(url: str, timeout: int = 30) -> bytes:
    request = Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": f"MAC/{CURRENT_VERSION}",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    with urlopen(request, timeout=timeout) as response:
        return response.read()


def _platform_name() -> str:
    return {"darwin": "macos"}.get(
        platform.system().lower(), platform.system().lower())


def _version_tuple(value: str) -> tuple[int, ...]:
    cleaned = value.strip().lower().removeprefix("v").split("-", 1)[0]
    try:
        return tuple(int(part) for part in cleaned.split("."))
    except ValueError:
        return (0,)


def check_for_update() -> dict:
    payload = json.loads(_read_url(RELEASE_API).decode("utf-8"))
    latest = str(payload.get("tag_name") or "").removeprefix("v")
    system = _platform_name()
    suffix = ".zip" if system == "windows" else ".tar.gz"
    expected = f"MAC-{system}{suffix}"
    selected = next(
        (item for item in payload.get("assets", [])
         if item.get("name") == expected), None)
    digest = str((selected or {}).get("digest") or "")
    asset = None
    if selected:
        asset = {
            "name": selected["name"],
            "url": selected["browser_download_url"],
            "size": int(selected.get("size") or 0),
            "sha256": digest.removeprefix("sha256:"),
        }
    return {
        "current_version": CURRENT_VERSION,
        "latest_version": latest or CURRENT_VERSION,
        "update_available": (
            bool(asset)
            and _version_tuple(latest) > _version_tuple(CURRENT_VERSION)),
        "platform": system,
        "asset": asset,
        "release_url": payload.get("html_url") or "",
        "notes": payload.get("body") or "",
        "published_at": payload.get("published_at") or "",
    }


def _validate_archive_paths(names: list[str]) -> None:
    for name in names:
        path = PurePosixPath(name.replace("\\", "/"))
        if path.is_absolute() or ".." in path.parts:
            raise ValueError(f"unsafe archive path: {name}")


def extract_release(content: bytes, asset_name: str) -> Path:
    target = Path(tempfile.mkdtemp(prefix="mac-update-"))
    archive_path = target / asset_name
    archive_path.write_bytes(content)
    output = target / "release"
    output.mkdir()
    if asset_name.endswith(".zip"):
        with zipfile.ZipFile(archive_path) as archive:
            _validate_archive_paths(archive.namelist())
            archive.extractall(output)
    elif asset_name.endswith(".tar.gz"):
        with tarfile.open(archive_path, "r:gz") as archive:
            _validate_archive_paths(
                [member.name for member in archive.getmembers()])
            archive.extractall(output, filter="data")
    else:
        raise ValueError(f"unsupported release asset: {asset_name}")
    return output


def _copy_program(source: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for item in source.iterdir():
        if item.name in _EXCLUDED:
            continue
        target = destination / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)


def _backup(version: str) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = config.ROOT / "backups" / f"update-{version}-{stamp}"
    _copy_program(config.ROOT, backup / "program")
    user = backup / "user-data"
    user.mkdir(parents=True)
    for pattern in ("*.db", "*.db-*"):
        for path in config.DATA_DIR.glob(pattern):
            if path.is_file():
                shutil.copy2(path, user / path.name)
    for path in config.ROOT.glob(".env*"):
        if path.is_file() and path.name != ".env.example":
            shutil.copy2(path, user / path.name)
    return backup


def apply_release(manifest: dict) -> dict:
    asset = manifest.get("asset") or {}
    if not asset.get("url") or not asset.get("sha256"):
        raise RuntimeError("release asset or SHA-256 digest is missing")
    content = _read_url(asset["url"], timeout=120)
    if hashlib.sha256(content).hexdigest().lower() != str(
            asset["sha256"]).lower():
        raise RuntimeError("release SHA-256 verification failed")
    release = extract_release(content, asset["name"])
    if not (release / "VERSION").is_file():
        raise RuntimeError("release package is missing VERSION")
    backup = _backup(CURRENT_VERSION)
    try:
        _copy_program(release, config.ROOT)
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "-r",
             str(config.ROOT / "requirements.txt")],
            cwd=config.ROOT, check=True)
    except Exception:
        _copy_program(backup / "program", config.ROOT)
        raise
    return {"ok": True, "version": manifest["latest_version"],
            "backup": str(backup)}


def schedule_update(manifest: dict) -> None:
    config.ensure_dirs()
    pending = config.RUNTIME_DIR / "pending-update.json"
    pending.write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    kwargs: dict = {"close_fds": True}
    if os.name == "nt":
        kwargs["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP
            | subprocess.DETACHED_PROCESS
            | subprocess.CREATE_BREAKAWAY_FROM_JOB)
    else:
        kwargs["start_new_session"] = True
    with (config.RUNTIME_DIR / "update.log").open(
            "a", encoding="utf-8", buffering=1) as output:
        subprocess.Popen(
            [sys.executable, "-m", "mac.updater", "apply-helper",
             "--manifest", str(pending), "--pid", str(os.getpid())],
            cwd=config.ROOT, stdout=output, stderr=subprocess.STDOUT, **kwargs)


def _wait_for_exit(pid: int) -> None:
    from .runtime import process_exists
    deadline = time.monotonic() + 60
    while process_exists(pid) and time.monotonic() < deadline:
        time.sleep(0.25)
    if process_exists(pid):
        raise RuntimeError("MAC did not stop before update timeout")


def _launch_mac() -> None:
    kwargs: dict = {"close_fds": True}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(
        [sys.executable, "-m", "mac.launcher"], cwd=config.ROOT,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    helper = sub.add_parser("apply-helper")
    helper.add_argument("--manifest", type=Path, required=True)
    helper.add_argument("--pid", type=int, required=True)
    args = parser.parse_args(argv)
    if args.command == "apply-helper":
        try:
            _wait_for_exit(args.pid)
            result = apply_release(json.loads(
                args.manifest.read_text(encoding="utf-8")))
            status = result
        except Exception as exc:
            status = {"ok": False, "error": str(exc)}
        (config.RUNTIME_DIR / "last-update.json").write_text(
            json.dumps(status, ensure_ascii=False), encoding="utf-8")
        _launch_mac()
        return 0 if status["ok"] else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
