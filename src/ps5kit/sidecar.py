import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from ps5kit import config

_CONTENT_ID = r"[A-Za-z0-9_-]{1,64}"
_CRC_NAME = "playgo-chunk.crc"


def validate_content_id(value: str) -> str:
    """The content id becomes a directory name, so this blocks path traversal."""
    if not re.fullmatch(_CONTENT_ID, value):
        raise ValueError(f"invalid content id: {value!r}")
    return value


def _crc_members(pkg: Path) -> list[tuple[str, str]]:
    """An archive zipfile cannot list counts as having no sidecar, not as an error."""
    try:
        with zipfile.ZipFile(pkg) as archive:
            names = archive.namelist()
    except (zipfile.BadZipFile, NotImplementedError, UnicodeDecodeError):
        return []
    pattern = rf"(?:^|/)({_CONTENT_ID})/playgo-chunk\.crc\Z"
    return [
        (validate_content_id(match[1]), name)
        for name in names
        if (match := re.search(pattern, name))
    ]


def _find_member_for(pkg: Path, content_id: str) -> str | None:
    return next((name for cid, name in _crc_members(pkg) if cid == content_id), None)


def find_crc_member(pkg: Path) -> tuple[str, str] | None:
    """Matches the end of the name, with or without a 'config/' prefix."""
    return next(iter(_crc_members(pkg)), None)


def extract_crc(pkg: Path, content_id: str, root: Path | None = None) -> Path | None:
    """Replaces atomically so a partial write never leaves a file at the final path."""
    validate_content_id(content_id)
    name = _find_member_for(pkg, content_id)
    if name is None:
        return None
    dest_dir = (root or config.cache_dir()) / "crc" / content_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / _CRC_NAME
    with (
        zipfile.ZipFile(pkg) as archive,
        archive.open(name) as member,
        tempfile.NamedTemporaryFile(delete=False, dir=dest_dir) as temp,
    ):
        partial = Path(temp.name)
        try:
            shutil.copyfileobj(member, temp)
            temp.close()
            os.replace(partial, dest)
        finally:
            partial.unlink(missing_ok=True)
    return dest
