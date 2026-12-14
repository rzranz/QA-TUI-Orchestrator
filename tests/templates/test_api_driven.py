from pathlib import Path

from playwright.sync_api import sync_playwright
import pytest

from src.workers.custom_api_runner import (
    SCENARIOS_PATH,
    SESSION_PATH,
    ApiScenario,
    execute_api_scenario,
    load_api_scenarios,
)

SCENARIOS = load_api_scenarios(SCENARIOS_PATH)


@pytest.fixture(scope="session")
def api_request_context():
    with sync_playwright() as pw:
        context_kwargs: dict[str, str] = {}
        if Path(SESSION_PATH).exists():
            context_kwargs["storage_state"] = str(SESSION_PATH)
        request_context = pw.request.new_context(**context_kwargs)
        yield request_context
        request_context.dispose()


@pytest.mark.parametrize(
    "scenario",
    SCENARIOS,
    ids=[scenario.id for scenario in SCENARIOS],
)
def test_api_driven_scenario(api_request_context, scenario: ApiScenario) -> None:
    result = execute_api_scenario(api_request_context, scenario)
    assert result["status"] == "Pass", result["actual"]
