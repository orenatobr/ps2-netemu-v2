"""The installer package lists itself in the Video column of the XMB, not with the PS3 and PSN games."""
import xml.etree.ElementTree as ET
from pathlib import Path

SFO = Path(__file__).resolve().parent.parent / "installer" / "pkg" / "sfo.xml"


def sfo_value(name: str) -> str:
    """Returns the text of one PARAM.SFO value of the package template."""
    for value in ET.parse(SFO).getroot().iter("value"):
        if value.get("name") == name:
            return (value.text or "").strip()
    raise KeyError(name)


def test_category_is_video() -> None:
    # AV puts the icon in the Video column. HG (the default of a game) mixes it with the PS3 and PSN games;
    # SF hides it and an unknown code is shown as "Unknown" and does not start (tested on a console, see CHANGELOG).
    assert sfo_value("CATEGORY") == "AV"
