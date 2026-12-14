from playwright.sync_api import sync_playwright
import pytest

from src.workers.custom_ui_runner import (
    EVIDENCE_DIR,
    SCENARIOS_PATH,
    SESSION_PATH,
    UiScenario,
    execute_ui_scenario,
    load_ui_scenarios,
)

SCENARIOS = load_ui_scenarios(SCENARIOS_PATH)


@pytest.fixture(scope="session")
def ui_browser():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        yield browser
        browser.close()


@pytest.mark.parametrize(
    "scenario",
    SCENARIOS,
    ids=[scenario.id for scenario in SCENARIOS],
)
def test_ui_driven_scenario(ui_browser, scenario: UiScenario) -> None:
    result = execute_ui_scenario(
        ui_browser,
        scenario,
        session_path=SESSION_PATH,
        evidence_dir=EVIDENCE_DIR,
    )
    assert result["status"] == "Pass", result["actual"]
