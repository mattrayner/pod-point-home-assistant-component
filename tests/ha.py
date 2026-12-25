"""Home Assistant test helpers, from whichever test package is installed.

pytest-homeassistant is the official package. Home Assistant releases older than
it need pytest-homeassistant-custom-component. Either one loads itself as a pytest
plugin, and provides the same fixtures.
"""

try:
    from pytest_homeassistant import common
except ModuleNotFoundError:
    from pytest_homeassistant_custom_component import common


def __getattr__(name):
    """Look helpers up in common, which does not export them all to `import *`."""
    return getattr(common, name)
