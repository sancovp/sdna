"""Files that hold a person's words, prompts or keys: readable by that person alone, wherever their folder stands."""

import os
import stat
import tempfile
from pathlib import Path


def private_dir(path) -> Path:
    """Make the folder and what is missing above it, open to its person alone.

    A folder that is there keeps its mode, but one that stands in a folder everybody may write in, as the machine's
    temporary one is: there it is closed to everybody else, and refused when somebody else made it.
    """
    path = Path(path)
    missing = [folder for folder in (path, *path.parents) if not folder.exists()]
    for folder in reversed(missing):
        folder.mkdir(mode=0o700, exist_ok=True)
    if hasattr(os, "getuid") and path.absolute().parent.stat().st_mode & stat.S_IWOTH:
        for made in (path.lstat(), path.stat()):
            if made.st_uid not in (os.getuid(), 0):
                raise PermissionError(f"{path} was made by another user of this machine, so nothing private is kept in it")
        if path.stat().st_uid == os.getuid():
            path.chmod(0o700)
    return path


def write_private(path, text: str) -> None:
    """Write the file whole, in one step, readable and writable by its person alone, whoever could read what stood there."""
    path = Path(path)
    handle, part = tempfile.mkstemp(prefix=f".{path.name[:80]}.", suffix=".part", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text)
        os.replace(part, path)
    except BaseException:
        os.unlink(part)
        raise


def new_private_file(path) -> None:
    """Make an empty file for a program to write into, readable by its person alone; an error when something stands there."""
    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
