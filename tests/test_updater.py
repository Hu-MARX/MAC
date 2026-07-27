import hashlib
import io
import json
import zipfile

from mac import updater


def test_release_manifest_selects_platform_asset_and_checksum(monkeypatch):
    payload = {
        "tag_name": "v0.2.0",
        "html_url": "https://github.com/Hu-MARX/MAC/releases/tag/v0.2.0",
        "body": "Safer updater",
        "assets": [
            {
                "name": "MAC-windows.zip",
                "browser_download_url": "https://example/MAC-windows.zip",
                "size": 123,
                "digest": "sha256:" + ("a" * 64),
            },
        ],
    }
    monkeypatch.setattr(updater, "CURRENT_VERSION", "0.1.0")
    monkeypatch.setattr(updater, "_platform_name", lambda: "windows")
    monkeypatch.setattr(
        updater, "_read_url",
        lambda *_args, **_kwargs: json.dumps(payload).encode())

    result = updater.check_for_update()

    assert result["update_available"] is True
    assert result["latest_version"] == "0.2.0"
    assert result["asset"]["name"] == "MAC-windows.zip"
    assert result["asset"]["sha256"] == "a" * 64


def test_release_archive_rejects_path_traversal():
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("../outside.txt", "unsafe")

    try:
        updater.extract_release(output.getvalue(), "MAC-windows.zip")
    except ValueError as exc:
        assert "unsafe archive path" in str(exc)
    else:
        raise AssertionError("unsafe archive was accepted")
