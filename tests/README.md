# Why?

While tests aren't required to publish a custom component for Home Assistant, they will generally make development easier because good tests will expose when changes you want to make to the component logic will break expected functionality. Home Assistant uses [`pytest`](https://docs.pytest.org/en/latest/) for its tests, and the tests that have been included are modeled after tests that are written for core Home Assistant integrations. These tests pass with 100% coverage (unless something has changed ;) ) and have comments to help you understand the purpose of different parts of the test.

# Getting Started

To begin, it is recommended to create a virtual environment to install dependencies:
```bash
python3 -m venv venv
source venv/bin/activate
```

You can then install the dependencies that will allow you to run tests:
`pip3 install -r requirements_test.txt -r requirements.txt`

The translation spelling check also needs Java 17 or newer (`mise install` provides it).

This will install `homeassistant`, `pytest`, and `pytest-homeassistant`, a plugin which allows you to leverage helpers that are available in Home Assistant for core integration tests. It needs Python 3.14.2 or newer.

To test against the oldest supported Home Assistant, use a separate virtual environment and install `requirements_test_minimum.txt` instead. It uses `pytest-homeassistant-custom-component`, so tests must import helpers from `.ha` rather than from either package.

# Useful commands

Command | Description
------- | -----------
`pytest tests/` | This will run all tests in `tests/` and tell you how many passed/failed
`pytest --durations=10 --cov-report term-missing --cov=custom_components.pod_point tests` | This tells `pytest` that your target module to test is `custom_components.pod_point` so that it can give you a [code coverage](https://en.wikipedia.org/wiki/Code_coverage) summary, including % of code that was executed and the line numbers of missed executions.
`pytest tests/test_init.py -k test_setup_unload_and_reload_entry` | Runs the `test_setup_unload_and_reload_entry` test function located in `tests/test_init.py`
