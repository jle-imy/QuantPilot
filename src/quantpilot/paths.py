"""Shared path syntax checks; validation never touches the filesystem."""

import os
from pathlib import Path, PureWindowsPath


def validate_path(path: Path) -> None:
    """Reject ambiguous or invalid local paths before configuration or file I/O.

    Ordinary relative paths are valid. Callers resolve them against their own
    documented base directory and translate ValueError to their domain error.
    """
    if not isinstance(path, Path):
        raise ValueError("path must be a pathlib.Path")
    raw = str(path)
    if not raw.strip() or "\x00" in raw:
        raise ValueError("path must be nonempty and cannot contain NUL")
    if os.name != "nt":
        return
    if (path.drive or path.root) and not path.is_absolute():
        raise ValueError("drive-relative and root-relative paths are ambiguous")
    if path.drive.startswith(("\\\\?\\", "\\\\.\\")):
        raise ValueError("Windows device and extended path syntax is not supported")
    for part in path.parts:
        if part == path.anchor or part == "..":
            continue
        if (
            PureWindowsPath(part).is_reserved()
            or part.endswith((".", " "))
            or any(character in '<>:"|?*' or ord(character) < 32 for character in part)
        ):
            raise ValueError("Invalid or reserved Windows path component")
