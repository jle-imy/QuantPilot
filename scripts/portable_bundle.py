"""Prepare and publish the Windows portable release from a local CPython installation."""

import os
import re
import shutil
import stat
import sys
import sysconfig
import zipfile
from collections.abc import Callable, Iterator
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory


def checked_mode(path: Path) -> int:
    info = path.lstat()
    if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"Unexpected reparse point: {path}")
    return info.st_mode


def copy_file(src: Path, dst: Path) -> None:
    if not stat.S_ISREG(checked_mode(src)):
        raise ValueError(f"Expected regular file: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)


def copy_tree(src: Path, dst: Path, exclude: set[str], include: Callable[[Path], bool]) -> None:
    if not stat.S_ISDIR(checked_mode(src)):
        raise ValueError(f"Expected directory: {src}")
    for item in src.iterdir():
        if item.name.lower() in exclude or item.name.startswith("."):
            continue
        mode = checked_mode(item)
        if stat.S_ISDIR(mode):
            copy_tree(item, dst / item.name, exclude, include)
        elif stat.S_ISREG(mode) and include(item):
            copy_file(item, dst / item.name)


def prepare(root: Path, source_stage: Path, runtime: Path, bundle_runtime: Path) -> None:
    if sys.version_info[:2] != (3, 11) or sysconfig.get_platform() != "win-amd64":
        raise ValueError("The build virtual environment must use 64-bit CPython 3.11.")

    for path in (*reversed(runtime.parents), runtime):
        if not stat.S_ISDIR(checked_mode(path)):
            raise ValueError(f"Expected runtime directory: {path}")
    if (runtime / "pyvenv.cfg").exists():
        raise ValueError("PythonRuntimeDir must be a standalone CPython distribution, not a venv.")

    for name in ("python.exe", "python311.dll", "LICENSE.txt"):
        copy_file(runtime / name, bundle_runtime / name)
    for name in ("pythonw.exe", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        if (runtime / name).exists():
            copy_file(runtime / name, bundle_runtime / name)

    copy_tree(
        runtime / "DLLs",
        bundle_runtime / "DLLs",
        set(),
        lambda path: path.suffix.lower() in {".dll", ".pyd"},
    )
    stdlib_excluded = {
        "site-packages",
        "test",
        "tests",
        "idlelib",
        "tkinter",
        "turtledemo",
        "ensurepip",
        "__pycache__",
        "venv",
    }
    copy_tree(
        runtime / "Lib",
        bundle_runtime / "Lib",
        stdlib_excluded,
        lambda path: path.suffix.lower() in {".py", ".txt", ".pickle", ".dat"},
    )
    (bundle_runtime / "python311._pth").write_bytes(b"Lib\r\nDLLs\r\nLib/site-packages\r\n")
    (bundle_runtime / "Lib" / "site-packages").mkdir()

    for name in ("pyproject.toml", "README.md", "LICENSE"):
        copy_file(root / name, source_stage / name)
    package = root / "src" / "quantpilot"
    if not stat.S_ISDIR(checked_mode(package.parent)):
        raise ValueError(f"Expected source directory: {package.parent}")
    copy_tree(
        package,
        source_stage / "src" / "quantpilot",
        {"__pycache__"},
        lambda path: path.suffix == ".py" or path.name == "py.typed",
    )
    sample = Path("ui", "601398-synthetic.csv")
    copy_file(package / sample, source_stage / "src" / "quantpilot" / sample)


def prepare_output(directory: Path) -> None:
    for part in (*reversed(directory.parents), directory):
        try:
            mode = checked_mode(part)
        except FileNotFoundError:
            part.mkdir()
        else:
            if not stat.S_ISDIR(mode):
                raise ValueError(f"Expected output directory: {part}")


def bundle_files(directory: Path, root: Path) -> Iterator[Path]:
    forbidden = {
        ".db",
        ".dpapi",
        ".sqlite",
        ".sqlite3",
        ".sqlite3-wal",
        ".sqlite3-shm",
        ".sqlite3-journal",
        ".sqlite-wal",
        ".sqlite-shm",
        ".sqlite-journal",
    }
    for item in sorted(directory.iterdir()):
        relative = item.relative_to(root)
        name = item.name.lower()
        if name == ".env" or name.startswith(".env.") or item.suffix.lower() in forbidden:
            raise ValueError(f"Private file in portable bundle: {relative}")
        mode = checked_mode(item)
        # pip's generated launchers contain absolute build-interpreter paths.
        if relative.parent.parts == ("runtime", "Lib", "site-packages") and name in {
            "bin",
            "scripts",
        }:
            continue
        if stat.S_ISDIR(mode):
            yield from bundle_files(item, root)
        elif stat.S_ISREG(mode):
            yield item
        else:
            raise ValueError(f"Expected regular file: {item}")


def publish(bundle_root: Path, bundle_name: str, output: Path) -> None:
    if not re.fullmatch(r"QuantPilot-[0-9][0-9A-Za-z.+!]*-win64", bundle_name):
        raise ValueError(f"Unexpected portable bundle name: {bundle_name}")
    if not output.is_absolute():
        raise ValueError(f"Output directory must be absolute: {output}")
    prepare_output(output)
    zip_path = output / f"{bundle_name}-portable.zip"
    sha_path = output / f"{zip_path.name}.sha256"
    lock_path = output / f".{zip_path.name}.lock"
    with lock_path.open("xb"):
        pass
    try:
        previous = []
        for asset in (zip_path, sha_path):
            try:
                mode = checked_mode(asset)
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(mode):
                raise ValueError(f"Expected regular release asset: {asset}")
            previous.append(asset)
        if len(previous) == 1:
            raise ValueError("Output has an incomplete release pair; choose a fresh OutputDir.")

        with TemporaryDirectory(prefix=".portable-publish-", dir=output) as staging:
            stage = Path(staging)
            pending_zip = stage / zip_path.name
            pending_sha = stage / sha_path.name
            with zipfile.ZipFile(
                pending_zip, "x", zipfile.ZIP_DEFLATED, compresslevel=6
            ) as archive:
                for item in bundle_files(bundle_root, bundle_root):
                    name = Path(bundle_name) / item.relative_to(bundle_root)
                    archive.write(item, name.as_posix())
            with pending_zip.open("rb") as handle:
                digest = file_digest(handle, "sha256").hexdigest()
            pending_sha.write_bytes(f"{digest}  {zip_path.name}\n".encode("ascii"))

            backup = stage / "previous.zip"
            if previous:
                shutil.copyfile(zip_path, backup)
            os.replace(pending_zip, zip_path)
            try:
                os.replace(pending_sha, sha_path)
            except BaseException:
                if previous:
                    os.replace(backup, zip_path)
                else:
                    zip_path.unlink()
                raise
    finally:
        lock_path.unlink()
    print(zip_path)


def main() -> None:
    command = sys.argv[1]
    if command == "prepare":
        root, source, runtime, bundle = map(Path, sys.argv[2:])
        prepare(root, source, runtime, bundle)
    elif command == "publish":
        _, _, bundle_argument, name, output = sys.argv
        publish(Path(bundle_argument), name, Path(output))
    else:
        raise ValueError(f"Unknown portable build command: {command}")


if __name__ == "__main__":
    main()
