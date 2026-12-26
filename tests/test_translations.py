"""British English spelling and grammar check of the English translation strings.

Uses a local LanguageTool server, which needs Java 17 or newer.
"""

from collections.abc import Iterator
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import language_tool_python
import pytest

TRANSLATIONS = (
    Path(__file__).parent.parent / "custom_components" / "pod_point" / "translations"
)

LANGUAGE_TOOL_VERSION = "6.8"

# Realistic stand-ins, so that sentences containing placeholders still parse
PLACEHOLDERS = {
    "ppid": "PSL-123456",
    "error": "timeout",
    "count": "2",
    "reason": "timed out",
    "seconds": "90",
}

# Rules which do not suit this project
DISABLED_RULES = {
    # Rejects "organise" in favour of "organize"; -ise is normal British English
    "OXFORD_SPELLING_Z_NOT_S",
}

# LanguageTool's en-GB accepts -ize as well as -ise, and has no rule to insist on
# the latter. Words such as size, prize, seize and capsize are not -ize spellings
IZE_SPELLING = re.compile(
    r"\b(?!(?:down|up|re|over|under|out|super|mid|cap)?siz|\w*priz|belize)"
    r"\w*[b-df-hj-np-tv-z]iz"
    r"(?:e[sdr]?|ers|ings?|ements?|ab(?:le|ly)|ation(?:s|al|ally)?)\b",
    re.IGNORECASE,
)


def _strings(value: object, path: str = "") -> Iterator[tuple[str, str]]:
    """Yield (key path, string) for every string in a translation file."""
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _strings(child, f"{path}.{key}" if path else key)
    elif isinstance(value, str):
        yield path, value


def _findings(tool: language_tool_python.LanguageTool, text: str) -> list[str]:
    """Describe every problem LanguageTool finds in the text."""
    findings = [
        f"{match[0]!r} Use the British -ise spelling."
        for match in IZE_SPELLING.finditer(text)
    ]
    for match in tool.check(text):
        flagged = text[match.offset : match.offset + match.error_length]
        findings.append(
            f"{flagged!r} [{match.rule_id}] {match.message} "
            f"Suggestions: {match.replacements[:3]}"
        )
    return findings


@pytest.fixture(name="language_tool")
def language_tool_fixture(
    socket_enabled: None,
) -> Iterator[language_tool_python.LanguageTool]:
    """Run a local en-GB LanguageTool server."""
    if shutil.which("java") is None:
        message = "Java 17 or newer is needed to check the translations"
        if os.environ.get("CI"):
            pytest.fail(message)
        pytest.skip(message)

    # Home Assistant's test plugin blocks DNS and non-local connections in this
    # process, so any download has to happen in another one
    subprocess.run(
        [
            sys.executable,
            "-c",
            "from language_tool_python.download_lt import LocalLanguageTool;"
            f"LocalLanguageTool.from_version_name('{LANGUAGE_TOOL_VERSION}').download()",
        ],
        check=True,
    )

    # An IP address, as "localhost" may resolve to ::1 which is blocked
    with language_tool_python.LanguageTool(
        "en-GB",
        host="127.0.0.1",
        language_tool_download_version=LANGUAGE_TOOL_VERSION,
    ) as tool:
        tool.disabled_rules = DISABLED_RULES
        yield tool


# The first run downloads LanguageTool, and the server is slow to start
@pytest.mark.timeout(300)
def test_english_translations(
    language_tool: language_tool_python.LanguageTool,
) -> None:
    """Every English string should be correct British English."""
    # Canaries, to prove the checker is really checking
    assert _findings(language_tool, "The color of the car is red.")
    assert _findings(language_tool, "Go to the center of town.")
    assert _findings(language_tool, "He go to the shops every day.")
    assert not _findings(language_tool, "We need to organise the meeting.")
    for word in ("organize", "authorized", "initializing", "organization"):
        assert IZE_SPELLING.search(word), word
    assert _findings(language_tool, "We need to organize the meeting.")
    assert not _findings(language_tool, "The size of the prize made him seize it.")
    assert not IZE_SPELLING.search("capsize resized downsizing oversized prizes")

    files = sorted(TRANSLATIONS.glob("en*.json"))
    assert files

    failures = []
    for file in files:
        for key, value in _strings(json.loads(file.read_text(encoding="utf-8"))):
            text = re.sub(r"\{(\w+)\}", lambda match: PLACEHOLDERS[match[1]], value)
            failures.extend(
                f"{file.name}: {key}: {finding}"
                for finding in _findings(language_tool, text)
            )

    assert not failures, "\n".join(failures)
