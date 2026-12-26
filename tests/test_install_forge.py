from dataclasses import replace

from ps5kit import forge, install

CLEAN = forge.Inspection(
    kind="pkg",
    title_name="Game",
    title_id="PPSA00001",
    content_id="UP0000-PPSA00001_00-GAME",
    version="01.000.000",
    firmware="9.00",
    backport=(),
    emulators=(),
    findings=(),
    total_bytes=3 * 1024**3,
    ps4_kind=False,
)


def _gate(info: forge.Inspection, strict_fw: bool = False) -> install.GateResult:
    return install.evaluate_gate(info, console_fw="14.20", strict_fw=strict_fw)


def test_gate_blocks_emulators_and_findings() -> None:
    emulator = replace(CLEAN, emulators=("Other@fakelib/libScePsml.sprx",))
    assert _gate(emulator).blockers
    assert _gate(replace(CLEAN, findings=("broken",))).blockers


def test_gate_firmware() -> None:
    newer = replace(CLEAN, firmware="15.00")
    assert _gate(newer).blockers == ()
    [warning] = _gate(newer).warnings
    assert warning == (
        "pkg built for firmware 15.00 > console 14.20 (do not move the console to "
        "newer firmware, which removes the jailbreak)"
    )
    assert _gate(newer, strict_fw=True).blockers == (
        "pkg built for firmware 15.00 > console 14.20",
    )
    for info in (CLEAN, replace(CLEAN, firmware=None)):
        assert _gate(info, strict_fw=True) == install.GateResult((), ())


def test_gate_backport_only_warns() -> None:
    gate = _gate(replace(CLEAN, backport=("7.00",)))
    assert gate.blockers == ()
    assert gate.warnings


def test_summary_is_one_paragraph_with_identity_and_reasons() -> None:
    info = replace(CLEAN, findings=("broken",), firmware="15.00")
    text = install.summary(info, _gate(info))
    for part in ("Game", CLEAN.content_id, "15.00", "3.0 GiB", "broken", "console"):
        assert part in text
    assert "\n" not in text


def test_summary_of_unknown_title_firmware_and_small_size() -> None:
    info = replace(CLEAN, title_name=None, firmware=None, total_bytes=5 * 1024**2)
    text = install.summary(info, _gate(info))
    assert "(unknown)" in text
    assert "firmware ?" in text
    assert "5.0 MiB" in text
