import hashlib
import shutil
import zipfile
from pathlib import Path
from typing import IO

import pytest

from ps5kit import config
from ps5kit.sidecar import extract_crc, find_crc_member

TINY_PKG = Path(__file__).parent / "fixtures" / "tiny.pkg.zip"
CID = "UP0000-PPSA00000_00-PS5KITFIXTURE000"
MEMBER = f"config/{CID}/playgo-chunk.crc"
PAYLOAD = b"CRCBYTES"


def make_zip(path: Path, member: str, data: bytes) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(member, data)
    return path


def fingerprint(path: Path) -> tuple[int, str]:
    data = path.read_bytes()
    return len(data), hashlib.sha256(data).hexdigest()


def test_extracts_exact_bytes(tmp_path: Path) -> None:
    result = extract_crc(TINY_PKG, CID, root=tmp_path)

    assert result == tmp_path / "crc" / CID / "playgo-chunk.crc"
    assert result.read_bytes() == PAYLOAD


def test_extracts_from_unprefixed_member(tmp_path: Path) -> None:
    pkg = make_zip(tmp_path / "bare.pkg", f"{CID}/playgo-chunk.crc", PAYLOAD)

    result = extract_crc(pkg, CID, root=tmp_path)

    assert result is not None
    assert result.read_bytes() == PAYLOAD


def test_extracts_under_cache_dir_by_default() -> None:
    result = extract_crc(TINY_PKG, CID)

    assert result == config.cache_dir() / "crc" / CID / "playgo-chunk.crc"


def test_find_crc_member_returns_content_id() -> None:
    assert find_crc_member(TINY_PKG) == (CID, MEMBER)


def test_no_zip_tail_returns_none(tmp_path: Path) -> None:
    pkg = tmp_path / "raw.pkg"
    pkg.write_bytes(b"\x00" * (128 * 1024))
    root = tmp_path / "root"

    assert find_crc_member(pkg) is None
    assert extract_crc(pkg, CID, root=root) is None
    assert not root.exists()


def test_zip_without_crc_member_returns_none(tmp_path: Path) -> None:
    pkg = make_zip(tmp_path / "no-crc.pkg", "common/etc/playgo-chunk.dat", b"DATBYTES")
    cached = tmp_path / "crc" / CID / "playgo-chunk.crc"
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"STALE")

    assert extract_crc(pkg, CID, root=tmp_path) is None


def test_other_content_id_returns_none(tmp_path: Path) -> None:
    assert extract_crc(TINY_PKG, "DIFFERENT_CID", root=tmp_path) is None
    assert not (tmp_path / "crc").exists()


@pytest.mark.parametrize("content_id", ["../x", "a/b", ""])
def test_rejects_traversal_content_id(tmp_path: Path, content_id: str) -> None:
    with pytest.raises(ValueError, match="invalid content id"):
        extract_crc(TINY_PKG, content_id, root=tmp_path / "root")

    assert [path for path in tmp_path.rglob("*") if path.is_file()] == []
    assert not (tmp_path / "root").exists()


def test_source_pkg_unmodified(tmp_path: Path) -> None:
    before = fingerprint(TINY_PKG)

    extract_crc(TINY_PKG, CID, root=tmp_path)

    assert fingerprint(TINY_PKG) == before


def test_partial_write_is_not_left_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_mid_copy(source: IO[bytes], target: IO[bytes]) -> None:
        target.write(source.read(3))
        raise OSError("disk full")

    monkeypatch.setattr(shutil, "copyfileobj", fail_mid_copy)

    with pytest.raises(OSError, match="disk full"):
        extract_crc(TINY_PKG, CID, root=tmp_path)

    assert list((tmp_path / "crc" / CID).iterdir()) == []


@pytest.mark.parametrize(
    ("offset", "patch", "name"),
    [
        (6, b"\x63\x00", b"a"),
        (8, b"\x00\x08", b"\xff"),
    ],
    ids=["unsupported-version", "invalid-utf8-name"],
)
def test_malformed_zip_returns_none(
    tmp_path: Path, offset: int, patch: bytes, name: bytes
) -> None:
    pkg = make_zip(tmp_path / "bad.pkg", "a", PAYLOAD)
    data = bytearray(pkg.read_bytes())
    record = data.index(b"PK\x01\x02")
    data[record + offset : record + offset + 2] = patch
    data[record + 46 : record + 47] = name
    pkg.write_bytes(data)

    assert find_crc_member(pkg) is None
    assert extract_crc(pkg, CID, root=tmp_path) is None


def test_extract_finds_requested_cid_among_many(tmp_path: Path) -> None:
    pkg = tmp_path / "many.pkg"
    with zipfile.ZipFile(pkg, "w") as archive:
        archive.writestr("config/CONFIG/playgo-chunk.crc", b"WRONG")
        archive.writestr("config/UP0000-REAL_CID00/playgo-chunk.crc", b"RIGHT")

    result = extract_crc(pkg, "UP0000-REAL_CID00", root=tmp_path)

    assert result is not None
    assert result.read_bytes() == b"RIGHT"


def test_rejects_member_with_trailing_newline(tmp_path: Path) -> None:
    member = "UP0000-REAL_CID00/playgo-chunk.crc\n"
    pkg = make_zip(tmp_path / "newline.pkg", member, PAYLOAD)

    assert find_crc_member(pkg) is None
    assert extract_crc(pkg, "UP0000-REAL_CID00", root=tmp_path) is None


def test_rejects_non_boundary_match(tmp_path: Path) -> None:
    member = "x.UP0000-REAL_CID00/playgo-chunk.crc"
    pkg = make_zip(tmp_path / "boundary.pkg", member, PAYLOAD)

    assert find_crc_member(pkg) is None
    assert extract_crc(pkg, "UP0000-REAL_CID00", root=tmp_path) is None
