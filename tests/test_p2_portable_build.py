import os
import subprocess
import sys
import zipfile
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import portable_bundle

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows portable builder")

_BUNDLE_NAME = "QuantPilot-0.1.0-win64"
_ZIP_NAME = f"{_BUNDLE_NAME}-portable.zip"


def _junction(link: Path, destination: Path) -> None:
    subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(destination)],
        capture_output=True,
        check=True,
    )


def test_prepare_uses_only_project_inputs_and_standalone_runtime(tmp_path: Path) -> None:
    root, source, runtime, bundle = (tmp_path / name for name in ("repo", "src", "host", "app"))
    package = root / "src" / "quantpilot"
    (package / "ui").mkdir(parents=True)
    for name in ("pyproject.toml", "README.md", "LICENSE"):
        (root / name).write_text("fixture", encoding="utf-8")
    (package / "__init__.py").touch()
    (package / "unrelated.csv").touch()
    (package / "ui" / "601398-synthetic.csv").touch()
    (runtime / "DLLs").mkdir(parents=True)
    (runtime / "Lib" / "site-packages").mkdir(parents=True)
    for name in ("python.exe", "python311.dll", "LICENSE.txt", "unrelated.txt", "python311._pth"):
        (runtime / name).touch()
    (runtime / "Lib" / "os.py").touch()
    (runtime / "Lib" / "site-packages" / "host_only.py").touch()
    (runtime / "DLLs" / "_socket.pyd").touch()
    (runtime / "DLLs" / "personal.sqlite3").touch()
    portable_bundle.prepare(root, source, runtime, bundle)
    assert (source / "src" / "quantpilot" / "ui" / "601398-synthetic.csv").is_file()
    assert not (source / "src" / "quantpilot" / "unrelated.csv").exists()
    assert sorted(p.name for p in (bundle / "DLLs").iterdir()) == ["_socket.pyd"]
    assert not (bundle / "unrelated.txt").exists()
    assert not list((bundle / "Lib" / "site-packages").iterdir())
    assert (bundle / "python311._pth").read_text(encoding="ascii").splitlines() == [
        "Lib",
        "DLLs",
        "Lib/site-packages",
    ]

    _junction(runtime / "Lib" / "linked", package)
    with pytest.raises(ValueError, match="Unexpected reparse point"):
        portable_bundle.prepare(root, source, runtime, bundle)


def test_publish_stores_expected_relocatable_members_and_checksum(tmp_path: Path) -> None:
    bundle = tmp_path / "source"
    scripts = bundle / "runtime" / "Lib" / "site-packages" / "bin"
    scripts.mkdir(parents=True)
    (scripts / "streamlit.exe").touch()
    windows_scripts = scripts.with_name("Scripts")
    windows_scripts.mkdir()
    (windows_scripts / "quantpilot.exe").touch()
    (bundle / "Start-QuantPilot.cmd").write_text("synthetic", encoding="utf-8")
    out = tmp_path / "中文 [空 格] & !"
    portable_bundle.publish(bundle, _BUNDLE_NAME, out)

    archive = out / _ZIP_NAME
    with zipfile.ZipFile(archive) as zipped:
        assert zipped.namelist() == [f"{_BUNDLE_NAME}/Start-QuantPilot.cmd"]
    checksum = sha256(archive.read_bytes()).hexdigest()
    assert (out / f"{_ZIP_NAME}.sha256").read_bytes() == f"{checksum}  {_ZIP_NAME}\n".encode()

    (bundle / "Start-QuantPilot.cmd").write_text("updated fixture", encoding="utf-8")
    portable_bundle.publish(bundle, _BUNDLE_NAME, out)
    assert sha256(archive.read_bytes()).hexdigest() != checksum
    assert {p.name for p in out.iterdir()} == {_ZIP_NAME, f"{_ZIP_NAME}.sha256"}


@pytest.mark.parametrize("name", [".ENV.personal", "cache.sqlite3-wal", "tushare-token.DPAPI"])
def test_private_bundle_member_cannot_replace_previous_release(tmp_path: Path, name: str) -> None:
    bundle = tmp_path / "source"
    bundle.mkdir()
    (bundle / "README.md").touch()
    out = tmp_path / "out"
    portable_bundle.publish(bundle, _BUNDLE_NAME, out)
    before = {p.name: p.read_bytes() for p in out.iterdir()}
    (bundle / name).touch()

    with pytest.raises(ValueError, match="Private file in portable bundle"):
        portable_bundle.publish(bundle, _BUNDLE_NAME, out)
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before


def test_publish_rolls_back_when_checksum_replacement_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bundle = tmp_path / "source"
    bundle.mkdir()
    (bundle / "README.md").touch()
    out = tmp_path / "out"
    portable_bundle.publish(bundle, _BUNDLE_NAME, out)
    before = {p.name: p.read_bytes() for p in out.iterdir()}

    def replace(source: Path, target: Path) -> None:
        if target.suffix == ".sha256":
            raise PermissionError("synthetic checksum lock")
        os.replace(source, target)

    monkeypatch.setattr(portable_bundle, "os", SimpleNamespace(replace=replace))
    (bundle / "README.md").write_text("updated fixture", encoding="utf-8")
    with pytest.raises(PermissionError, match="synthetic checksum lock"):
        portable_bundle.publish(bundle, _BUNDLE_NAME, out)
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before


def test_publish_rejects_output_link_without_touching_external_target(tmp_path: Path) -> None:
    external = tmp_path / "external"
    external.mkdir()
    (external / _ZIP_NAME).write_bytes(b"external fixture")
    output = tmp_path / "linked"
    _junction(output, external)

    with pytest.raises(ValueError, match="Unexpected reparse point"):
        portable_bundle.publish(tmp_path / "unused", _BUNDLE_NAME, output)
    assert (external / _ZIP_NAME).read_bytes() == b"external fixture"
    assert [file.name for file in external.iterdir()] == [_ZIP_NAME]


def test_publish_rejects_existing_incomplete_pair(tmp_path: Path) -> None:
    bundle = tmp_path / "source"
    bundle.mkdir()
    out = tmp_path / "out"
    out.mkdir()
    (out / _ZIP_NAME).write_bytes(b"existing fixture")

    with pytest.raises(ValueError, match="incomplete release pair"):
        portable_bundle.publish(bundle, _BUNDLE_NAME, out)
    assert {p.name: p.read_bytes() for p in out.iterdir()} == {_ZIP_NAME: b"existing fixture"}
