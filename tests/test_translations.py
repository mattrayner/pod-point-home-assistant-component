"""Checks on the packaged English translation strings."""

import json
from pathlib import Path

EN_JSON = (
    Path(__file__).parent.parent
    / "custom_components"
    / "pod_point"
    / "translations"
    / "en.json"
)


def test_firmware_issue_description_wording() -> None:
    """The firmware repair notice should say 'your device'."""
    translations = json.loads(EN_JSON.read_text(encoding="utf-8"))
    description = translations["issues"]["firmware_update"]["description"]

    assert "for your device" in description
