import asyncio
import json
from pathlib import Path

from textual.widgets import Checkbox, Input, Select

from src.models import PageFinding, ReconReport
from src.reporting.html_report_builder import build_html_report
from src.reporting.issue_formatter import format_issue_report, format_reopen_report
from src.reporting.report_builder import build_qa_report, create_mock_report
from src.tui.app import QATuiApp
from src.tui.modals import FormAutomationModal, RecordScenarioModal
from src.workers.custom_api_runner import ApiScenario
from src.workers.path_inspector import (
    extract_openapi_fields,
    extract_validation_error_fields,
    infer_inspect_mode,
    resolve_target_url,
)
from src.workers.recon_worker import get_nested_path_prefix, resolve_recon_start_url
from src.workers.record_worker import (
    CapturedError,
    build_recorded_bugs,
    extract_response_snippet,
    should_ignore_4xx_response,
)


def test_mock_report_schema_and_exports(tmp_path: Path) -> None:
    report = create_mock_report()
    validated = ReconReport.model_validate(report.model_dump())
    assert len(validated.test_cases) >= 1
    assert len(validated.bugs) >= 1

    xlsx_path = tmp_path / "Manual_Testing_Report.xlsx"
    html_path = tmp_path / "QA_Report.html"

    build_qa_report(validated, xlsx_path)
    out_html = build_html_report(validated, html_path, logs_dir=tmp_path / "logs")

    assert xlsx_path.exists() and xlsx_path.stat().st_size > 0
    assert out_html.exists() and out_html.stat().st_size > 0
    html_text = out_html.read_text(encoding="utf-8")
    assert "BUG-001" in html_text


def test_issue_formatter_outputs() -> None:
    report = create_mock_report()
    bug = report.bugs[0]

    issue_md = format_issue_report(bug, report=report)
    reopen_md = format_reopen_report(bug, ticket_id="101", reason="still failing on staging")

    assert bug.title in issue_md
    assert "Hasil yang Diharapkan" in issue_md
    assert "[Issues Re-Open] #101" in reopen_md


def test_tui_mounts_headless() -> None:
    async def _run() -> None:
        app = QATuiApp()
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause()
            assert app.title == "QA tools"
            assert app.query_one("#findings-table") is not None
            assert app.query_one("#process-log") is not None
            assert app.query_one("#author-watermark") is not None
            for btn_id in (
                "#btn-hub-setup",
                "#btn-recon",
                "#btn-hub-manual",
                "#btn-hub-custom",
                "#btn-hub-suite",
                "#btn-hub-report",
            ):
                assert app.query_one(btn_id) is not None
            await pilot.click("#btn-hub-custom")
            await pilot.pause()
            assert app.screen.query_one("#hub-form_auto") is not None
            assert app.screen.query_one("#hub-custom_api") is not None
            assert app.screen.query_one("#hub-custom_ui") is not None
            await pilot.press("escape")
            await pilot.pause()

    asyncio.run(_run())


def test_recon_path_prefix_and_post_auth_redirect(tmp_path: Path) -> None:
    assert get_nested_path_prefix("http://localhost:3000/admin/users") is None
    assert get_nested_path_prefix("http://localhost:3000/admin/123") == "/admin"
    assert get_nested_path_prefix("http://localhost:3000/admin/users/42") == "/admin/users"

    meta_path = tmp_path / "session_meta.json"
    meta_path.write_text(
        json.dumps({"post_auth_url": "http://localhost:3000/admin/dashboard"}),
        encoding="utf-8",
    )
    resolved, note = resolve_recon_start_url(
        "http://localhost:3000/admin/login", "authenticated", session_meta_path=meta_path
    )
    assert resolved == "http://localhost:3000/admin/dashboard"
    assert note is not None

    resolved_fallback, _ = resolve_recon_start_url(
        "http://localhost:3000/admin/login", "authenticated", session_meta_path=tmp_path / "missing.json"
    )
    assert resolved_fallback == "http://localhost:3000/admin"

    resolved_guest, note_guest = resolve_recon_start_url(
        "http://localhost:3000/admin/login", "guest", session_meta_path=meta_path
    )
    assert resolved_guest == "http://localhost:3000/admin/login"
    assert note_guest is None


def test_form_automation_modal_renders_path_specific_fields() -> None:
    login_page = PageFinding(
        url="http://localhost:3000/admin/login",
        title="Admin Login",
        forms=[
            {
                "index": 0,
                "fields": [
                    {"tag": "input", "type": "text", "name": "username", "id": "user-id", "required": True, "label": "Username"},
                    {"tag": "input", "type": "password", "name": "password", "id": "pass-id", "required": True, "label": "Password"},
                    {"tag": "button", "type": "submit", "name": "", "id": ""},
                ],
            }
        ],
    )

    async def _run() -> None:
        app = QATuiApp()
        async with app.run_test(size=(140, 42)) as pilot:
            app.push_screen(FormAutomationModal([login_page]))
            await pilot.pause(0.1)
            field_0 = app.screen.query_one("#dyn-field-0", Input)
            field_1 = app.screen.query_one("#dyn-field-1", Input)
            assert field_0.password is False
            assert field_1.password is True
            assert len(app.screen.query("#dynamic-form-fields Input")) == 2
            await pilot.press("escape")
            await pilot.pause()

    asyncio.run(_run())


def test_record_e2e_error_capture_and_dedicated_evidence() -> None:
    snippet_json = extract_response_snippet('{"message": "Invalid password", "errors": {"password": ["too short"]}, "debug": "x"}')
    assert "Invalid password" in snippet_json
    assert "too short" in snippet_json

    snippet_html = extract_response_snippet("<html><style>body{}</style><body><h1>502 Bad Gateway</h1></body></html>")
    assert "502 Bad Gateway" in snippet_html

    assert should_ignore_4xx_response(404, "https://app.test/favicon.ico", "authenticated") is True
    assert should_ignore_4xx_response(401, "https://app.test/api/session", "guest") is True
    assert should_ignore_4xx_response(422, "https://app.test/api/orders", "authenticated") is False

    captured = [
        CapturedError(
            kind="network_4xx",
            summary="HTTP 422 POST /api/orders",
            detail="422 POST https://app.test/api/orders",
            page_url="https://app.test/checkout",
            step_index=3,
            step_text="Klik Submit Order",
            timestamp="13:15:02",
            evidence="evidence/TC-001_err_01.png",
            status_code=422,
            method="POST",
            endpoint_url="https://app.test/api/orders",
            response_snippet='{"message": "Stok habis"}',
        ),
        CapturedError(
            kind="console",
            summary="TypeError: Cannot read properties of undefined",
            detail="TypeError: Cannot read properties of undefined (reading 'id')",
            page_url="https://app.test/checkout",
            step_index=3,
            step_text="Klik Submit Order",
            timestamp="13:15:03",
            evidence="evidence/TC-001_err_02.png",
        ),
    ]
    bugs = build_recorded_bugs(
        existing_bugs=[],
        module="Checkout",
        tc_id="TC-001",
        title="Checkout E2E",
        steps="1. Buka halaman\n2. Klik Submit Order",
        evidence="evidence/TC-001.png",
        auth_mode="authenticated",
        console_errors=[],
        network_errors=[],
        status="Fail",
        captured_errors=captured,
    )
    assert len(bugs) == 2
    assert bugs[0].evidence == "evidence/TC-001_err_01.png"
    assert bugs[0].platform == "BE"
    assert "Stok habis" in bugs[0].actual
    assert "https://app.test/checkout" in bugs[0].actual
    assert bugs[1].evidence == "evidence/TC-001_err_02.png"
    assert bugs[1].severity == "Medium"


def test_record_scenario_modal_defaults_to_e2e_auto() -> None:
    async def _run() -> None:
        app = QATuiApp()
        async with app.run_test(size=(140, 42)) as pilot:
            app.push_screen(RecordScenarioModal())
            await pilot.pause()
            assert app.screen.query_one("#modal-record-type", Select).value == "E2E"
            assert app.screen.query_one("#modal-record-status", Select).value == "Auto"
            assert app.screen.query_one("#modal-record-capture-4xx", Checkbox).value is True
            await pilot.press("escape")
            await pilot.pause()

    asyncio.run(_run())


def test_path_inspector_openapi_and_validation_extraction() -> None:
    assert resolve_target_url("http://localhost:3000/admin/dashboard", "/login") == "http://localhost:3000/login"
    assert infer_inspect_mode("/login") == "ui"
    assert infer_inspect_mode("/api/v1/login") == "api"
    assert infer_inspect_mode("/login", "api") == "api"

    spec = {
        "paths": {
            "/api/login": {
                "post": {
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/LoginRequest"}
                            }
                        }
                    }
                }
            }
        },
        "components": {
            "schemas": {
                "LoginRequest": {
                    "type": "object",
                    "required": ["username", "password"],
                    "properties": {
                        "username": {"type": "string", "example": "admin"},
                        "password": {"type": "string", "format": "password"},
                    },
                }
            }
        },
    }
    res = extract_openapi_fields(spec, "/api/login")
    assert res is not None
    method, fields = res
    assert method == "POST"
    assert [f["name"] for f in fields] == ["username", "password"]
    assert fields[0]["required"] is True
    assert fields[1]["type"] == "password"

    fastapi_422 = json.dumps(
        {
            "detail": [
                {"loc": ["body", "username"], "msg": "Field required"},
                {"loc": ["body", "password"], "msg": "Field required"},
            ]
        }
    )
    f_fields = extract_validation_error_fields(fastapi_422)
    assert [f["name"] for f in f_fields] == ["username", "password"]
    assert f_fields[1]["type"] == "password"

    laravel_422 = json.dumps({"errors": {"email": ["The email field is required."], "otp": ["Required"]}})
    l_fields = extract_validation_error_fields(laravel_422)
    assert [f["name"] for f in l_fields] == ["email", "otp"]
    assert l_fields[0]["type"] == "email"

    for m in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        sc = ApiScenario(id="API-1", name="Test", module="Auth", method=m, endpoint="/api/x", expected_status=200)
        assert sc.method == m


def test_smart_automation_modal_works_without_recon() -> None:
    async def _run() -> None:
        app = QATuiApp()
        async with app.run_test(size=(140, 42)) as pilot:
            app.push_screen(FormAutomationModal([], base_url="http://localhost:3000"))
            await pilot.pause()
            assert app.screen.query_one("#modal-form-path-input", Input).value == "/login"
            assert app.screen.query_one("#btn-form-inspect") is not None
            app.screen.query_one("#modal-form-add-var", Input).value = "password"
            await pilot.click("#btn-form-add-var")
            await pilot.pause()
            dyn = app.screen.query_one("#dyn-field-0", Input)
            assert dyn.password is True
            await pilot.press("escape")
            await pilot.pause()

    asyncio.run(_run())
