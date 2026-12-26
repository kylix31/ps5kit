from pathlib import Path

import pytest

from ps5kit import ExitCode, Ps5kitError, config


def write_config(text: str) -> Path:
    path = config.config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_defaults_when_file_missing():
    cfg = config.load()
    assert cfg.port == 18995
    assert cfg.bind == "0.0.0.0"
    assert cfg.firmware == "14.20"
    assert cfg.dump_forge == "ps5-dump-forge"
    assert cfg.host is None
    assert cfg.suite_elf == Path.home() / ".cache/ps5kit/payloads/ps5_suite_server.elf"


def test_xdg_config_home_respected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert config.config_path() == tmp_path / "xdg" / "ps5kit" / "config.toml"


def test_flag_overrides_toml():
    write_config('[ps5]\nhost = "a"\n[server]\nport = 1\n')
    original = config.load()
    merged = config.with_overrides(original, host="b", port=2)
    assert (merged.host, merged.port) == ("b", 2)
    assert (original.host, original.port) == ("a", 1)


@pytest.mark.parametrize(
    "text",
    [
        "[ps5\n",
        '[server]\nport = "x"\n',
        "[server]\nport = 70000\n",
        '[ps5]\nhost = "-c"\n',
        '[ps5]\nhost = "a;reboot"\n',
        "ps5 = 1\n",
    ],
)
def test_invalid_values_exit_20(text: str):
    write_config(text)
    with pytest.raises(Ps5kitError) as excinfo:
        config.load()
    assert excinfo.value.code == 20


@pytest.mark.parametrize("override", [{"host": "-c"}, {"port": 70000}])
def test_invalid_override_exit_20(override: dict[str, object]):
    with pytest.raises(Ps5kitError) as excinfo:
        config.with_overrides(config.load(), **override)
    assert excinfo.value.code == 20


@pytest.mark.parametrize("host", ["a..b", ".", "a" * 64])
def test_host_rejects_names_dns_cannot_encode(host: str):
    with pytest.raises(Ps5kitError) as excinfo:
        config.with_overrides(config.Config(), host=host)
    assert excinfo.value.code == ExitCode.CONFIG


@pytest.mark.parametrize(
    "host", ["192.168.0.10", "ps5.local", "ps5.local.", "fe80::1", "my_ps5"]
)
def test_host_accepts_names_and_addresses(host: str):
    assert config.with_overrides(config.Config(), host=host).host == host


def test_require_host_hint():
    with pytest.raises(Ps5kitError) as excinfo:
        config.require_host(config.load())
    assert "ps5kit config set ps5.host" in str(excinfo.value.next_step)
    assert "--host" in str(excinfo.value.next_step)
    assert excinfo.value.code == ExitCode.CONFIG == 20


def test_set_value_preserves_other_keys():
    path = write_config("[server]\nport = 1\n")
    config.set_value("server.port", "19000")
    config.set_value("ps5.host", "10.0.0.2")
    assert config.load().port == 19000
    assert "port = 19000" in path.read_text()

    before = path.read_bytes()
    for key, value in [("ps5.bogus", "x"), ("server.port", "abc"), ("ps5.host", "-c")]:
        with pytest.raises(Ps5kitError) as excinfo:
            config.set_value(key, value)
        assert excinfo.value.code == 20
    assert path.read_bytes() == before


def test_set_value_writes_through_symlink(tmp_path: Path):
    target = tmp_path / "dotfiles.toml"
    target.write_text("")
    link = config.config_path()
    link.parent.mkdir(parents=True)
    link.symlink_to(target)
    config.set_value("ps5.host", "10.0.0.2")
    assert link.is_symlink()
    assert "10.0.0.2" in target.read_text()


@pytest.mark.parametrize(
    "value", ["not an ip", "1.2.3.4:80", "[::1]", "::1", "192.168.1.256"]
)
def test_host_ip_rejects_non_ipv4(value: str):
    write_config(f'[server]\nhost_ip = "{value}"\n')
    with pytest.raises(Ps5kitError, match="host_ip must be an IPv4 literal") as excinfo:
        config.load()
    assert excinfo.value.code == ExitCode.CONFIG


@pytest.mark.parametrize("value", ["192.168.1.10", ""])
def test_host_ip_accepts_ipv4_and_empty(value: str):
    write_config(f'[server]\nhost_ip = "{value}"\n')
    assert config.load().host_ip == value


def test_host_ip_validation_covers_with_overrides():
    with pytest.raises(Ps5kitError, match="host_ip must be an IPv4 literal") as excinfo:
        config.with_overrides(config.load(), host_ip="bogus")
    assert excinfo.value.code == ExitCode.CONFIG
    merged = config.with_overrides(config.load(), host_ip="192.168.1.10")
    assert merged.host_ip == "192.168.1.10"


@pytest.mark.parametrize("value", ["abc", "14", "14.20.1", "v14.20"])
def test_firmware_rejects_bad_format(value: str):
    write_config(f'[ps5]\nfirmware = "{value}"\n')
    with pytest.raises(Ps5kitError, match="firmware must be MAJOR.MINOR") as excinfo:
        config.load()
    assert excinfo.value.code == ExitCode.CONFIG


@pytest.mark.parametrize("value", ["14.20", ""])
def test_firmware_accepts_dotted_and_empty(value: str):
    write_config(f'[ps5]\nfirmware = "{value}"\n')
    assert config.load().firmware == value


def test_animations_switch_roundtrips_as_toml_boolean():
    assert config.load().animations is True
    config.set_value("ui.animations", "false")
    assert config.load().animations is False
    assert "animations = false" in config.config_path().read_text()


@pytest.mark.parametrize("value", ["no", "0", ""])
def test_animations_rejects_other_words(value: str):
    with pytest.raises(Ps5kitError, match="invalid value for ui.animations") as excinfo:
        config.set_value("ui.animations", value)
    assert excinfo.value.code == ExitCode.CONFIG


def test_boolean_words_stay_text_for_other_keys():
    config.set_value("ps5.host", "true")
    assert config.load().host == "true"


def test_unknown_user_in_a_payload_path_is_not_a_crash() -> None:
    config.set_value("payloads.suite_elf", "~nosuchuser/suite.elf")
    assert config.load().suite_elf == Path("~nosuchuser/suite.elf")
