import asyncio
from pathlib import Path

from src.models import ReconReport
from src.reporting.html_report_builder import build_html_report
from src.reporting.issue_formatter import format_issue_report, format_reopen_report
from src.reporting.report_builder import build_qa_report, create_mock_report
from src.tui.app import QATuiApp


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

    asyncio.run(_run())
