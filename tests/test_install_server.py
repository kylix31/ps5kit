from pathlib import Path

import pytest

from ps5kit import ExitCode, Ps5kitError, config, install, net

CID = "UP0000-PPSA00000_00-PS5KITFIXTURE000"


def test_stage_pkg_unsafe_name(tmp_path: Path):
    source = tmp_path / "My Game & DLC.pkg"
    source.write_bytes(b"pkg")
    staging = tmp_path / "deep" / "staging"

    routes = install.stage_pkg(staging, source, CID, None)

    assert list(routes) == [f"/{CID}.pkg"]
    link = routes[f"/{CID}.pkg"]
    assert link.parent == staging
    assert link.is_symlink()
    assert link.readlink() == source.resolve()
    assert not source.is_symlink()
    assert source.read_bytes() == b"pkg"


def test_stage_pkg_registers_crc_route_only_when_given(tmp_path: Path):
    source, crc = tmp_path / "a.pkg", tmp_path / "a.crc"
    source.write_bytes(b"pkg")
    crc.write_bytes(b"crc")

    routes = install.stage_pkg(tmp_path / "staging", source, CID, crc)

    assert set(routes) == {f"/{CID}.pkg", f"/{CID}.crc"}
    assert routes[f"/{CID}.crc"].readlink() == crc.resolve()


def test_stage_pkg_replaces_stale_link_but_never_a_real_file(tmp_path: Path):
    staging = tmp_path / "staging"
    old, new = tmp_path / "old.pkg", tmp_path / "new.pkg"
    old.write_bytes(b"old")
    new.write_bytes(b"new")
    install.stage_pkg(staging, old, CID, None)

    link = install.stage_pkg(staging, new, CID, None)[f"/{CID}.pkg"]
    assert link.read_bytes() == b"new"
    assert old.read_bytes() == b"old"

    link.unlink()
    link.write_bytes(b"real")
    with pytest.raises(FileExistsError):
        install.stage_pkg(staging, new, CID, None)
    assert link.read_bytes() == b"real"


def test_stage_pkg_rejects_traversal_content_id(tmp_path: Path):
    with pytest.raises(ValueError):
        install.stage_pkg(tmp_path / "staging", tmp_path / "a.pkg", "../x", None)


def test_resolve_host_ip(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(net, "local_ip_for", lambda host: f"route-to-{host}")

    assert install.resolve_host_ip(config.Config(host_ip="10.0.0.9")) == "10.0.0.9"
    assert install.resolve_host_ip(config.Config(host="ps5")) == "route-to-ps5"
    with pytest.raises(Ps5kitError) as caught:
        install.resolve_host_ip(config.Config())
    assert caught.value.code == ExitCode.CONFIG
