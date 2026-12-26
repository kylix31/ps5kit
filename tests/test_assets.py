import re
from pathlib import Path
from xml.etree import ElementTree

import pytest

ASSETS = Path(__file__).parents[1] / "docs" / "assets"
SHIP = {
    "#0095a8",
    "#5fd4e0",
    "#00606d",
    "#ff7a1a",
    "#ffd166",
    "#c98f52",
    "#8a5a2b",
    "#eaf9fb",
}


@pytest.mark.parametrize(
    ("name", "ink"), [("logo-dark", "#e6edf3"), ("logo-light", "#1f2328")]
)
def test_logo_needs_no_font_and_no_background(name: str, ink: str) -> None:
    root = ElementTree.parse(ASSETS / f"{name}.svg").getroot()
    parts = list(root.iter())
    assert root.get("viewBox") == "0 0 526 108"
    assert {part.tag.rsplit("}")[-1] for part in parts} == {"svg", "g", "path", "rect"}
    assert {part.get("fill") for part in parts} - {None} == {ink, *SHIP}
    assert "526" not in {part.get("width") for part in parts if part is not root}


def test_demo_is_the_checked_recording() -> None:
    demo = (ASSETS / "demo.svg").read_text(encoding="utf-8")
    for text in ("#0d1117", "prefers-reduced-motion", "INSTALLED", "MyGame.pkg"):
        assert text in demo
    assert re.search(r"/home/|/tmp/|\b\d{1,3}(\.\d{1,3}){3}\b", demo) is None
