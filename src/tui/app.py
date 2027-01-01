import asyncio
from datetime import datetime
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Callable
from urllib.parse import urlparse
import webbrowser

from textual import events, work
from textual.app import App, ComposeResult
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    RichLog,
    Select,
    Static,
    TabbedContent,
    TabPane,
)

from src.models import (
    BugItem,
    FormulaCheckItem,
    LogActivityItem,
    MissedRequirementItem,
    PageFinding,
    PerformanceResult,
    ProjectMetadata,
    ReconReport,
    TestCaseItem,
)
from src.reporting.html_report_builder import HTML_REPORT_PATH, build_html_report
from src.reporting.issue_formatter import format_issue_report
from src.tui.modals import (
    ActionHubModal,
    AutoRegressionModal,
    BugOrMissedReqModal,
    ConfirmModal,
    CustomScenarioModal,
    DomainMismatchModal,
    FindingDetailModal,
    FormAutomationModal,
    FormulaOrLogModal,
    PerfConfigModal,
    ProjectMetaModal,
    RecordScenarioModal,
    extract_interactive_form_fields,
    open_path_in_os,
)

RAW_FINDINGS_PATH = Path("output/raw_findings.json")
EXCEL_REPORT_PATH = Path("output/Manual_Testing_Report.xlsx")
SESSION_PATH = Path("output/session.json")
SESSION_STORAGE_PATH = Path("output/session_storage.json")
SESSION_META_PATH = Path("output/session_meta.json")
EVIDENCE_DIR = Path("output/evidence")
ARCHIVE_DIR = Path("output/archive")
LOGS_DIR = Path("output/logs")
SCENARIO_DATA_DIR = Path("tests/data")
COMPACT_BREAKPOINT = 110

FINDINGS_FILTER_OPTIONS: list[tuple[str, str]] = [
    ("Semua Temuan", "all"),
    ("Fail & Bugs Saja", "issues"),
    ("Pages", "page"),
    ("Test Cases (SIT/UAT)", "testcase"),
    ("Bugs (Reporting Bugs)", "bug"),
    ("Missed Requirements", "missed"),
    ("Formula Audit", "formula"),
    ("Log Activity CRUD", "log"),
    ("Performance", "performance"),
]


def is_valid_http_url(url: str) -> bool:
    parsed = urlparse(url.strip())
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def extract_host(url: str) -> str:
    return urlparse(url.strip()).netloc.lower()


def archive_findings(
    raw_findings_path: Path = RAW_FINDINGS_PATH,
    evidence_dir: Path = EVIDENCE_DIR,
    archive_root: Path = ARCHIVE_DIR,
    excel_report_path: Path = EXCEL_REPORT_PATH,
) -> tuple[Path | None, bool, int, bool]:
    has_findings = raw_findings_path.exists()
    has_excel = excel_report_path.exists()
    evidence_items = list(evidence_dir.iterdir()) if evidence_dir.exists() else []
    if not has_findings and not has_excel and not evidence_items:
        return None, False, 0, False

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    archive_dir = archive_root / timestamp
    suffix = 1
    while archive_dir.exists():
        archive_dir = archive_root / f"{timestamp}_{suffix}"
        suffix += 1
    archive_dir.mkdir(parents=True, exist_ok=True)

    moved_findings = False
    if has_findings:
        shutil.move(str(raw_findings_path), str(archive_dir / raw_findings_path.name))
        moved_findings = True

    moved_excel = False
    if has_excel:
        shutil.move(str(excel_report_path), str(archive_dir / excel_report_path.name))
        moved_excel = True

    moved_evidence = 0
    if evidence_items:
        archive_evidence_dir = archive_dir / evidence_dir.name
        archive_evidence_dir.mkdir(parents=True, exist_ok=True)
        for item in evidence_items:
            shutil.move(str(item), str(archive_evidence_dir / item.name))
            moved_evidence += 1

    return archive_dir, moved_findings, moved_evidence, moved_excel


def clear_saved_session(
    session_path: Path = SESSION_PATH,
    session_storage_path: Path = SESSION_STORAGE_PATH,
    session_meta_path: Path = SESSION_META_PATH,
) -> int:
    removed = 0
    for path in (session_path, session_storage_path, session_meta_path):
        if path.exists():
            path.unlink()
            removed += 1
    return removed


def format_session_kpi(
    session_path: Path = SESSION_PATH,
    session_storage_path: Path = SESSION_STORAGE_PATH,
) -> str:
    mtimes: list[float] = []
    for path in (session_path, session_storage_path):
        if path.exists():
            try:
                mtimes.append(path.stat().st_mtime)
            except OSError:
                pass
    if not mtimes:
        return "Guest"
    latest = datetime.fromtimestamp(max(mtimes)).strftime("%H:%M")
    return f"Auth ({latest})"


def resolve_evidence_path(evidence: str) -> Path | None:
    clean = (evidence or "").strip()
    if not clean or clean.upper() == "N/A":
        return None
    candidate = Path(clean)
    if candidate.exists():
        return candidate
    under_output = Path("output") / clean
    if under_output.exists():
        return under_output
    under_evidence = EVIDENCE_DIR / candidate.name
    if under_evidence.exists():
        return under_evidence
    return None


def format_finding_detail(category: str, item: Any) -> tuple[str, str, Path | None]:
    if category == "Page" and isinstance(item, PageFinding):
        lines = [
            f"URL             : {item.url}",
            f"Title           : {item.title or '-'}",
            f"Auth Mode       : {item.auth_mode}",
            f"Mobile Overflow : {'Ya' if item.mobile_overflow else 'Tidak'}",
            f"Forms Detected  : {len(item.forms)}",
            f"Screenshot      : {item.screenshot or 'N/A'}",
            "",
            f"Console Errors ({len(item.console_errors)}):",
        ]
        if item.console_errors:
            lines.extend(f"  - {err}" for err in item.console_errors)
        else:
            lines.append("  (tidak ada)")
        lines.append("")
        lines.append(f"Network Errors >=400 ({len(item.network_errors)}):")
        if item.network_errors:
            lines.extend(f"  - {err}" for err in item.network_errors)
        else:
            lines.append("  (tidak ada)")
        return f"Detail Page — {item.url}", "\n".join(lines), resolve_evidence_path(item.screenshot)

    if category == "TestCase" and isinstance(item, TestCaseItem):
        lines = [
            f"ID           : {item.id}",
            f"User Story   : {item.user_story or '-'}",
            f"Role         : {item.role}",
            f"Feature/Mod  : {item.module}",
            f"Type         : {item.test_type}",
            f"Source       : {item.source}",
            f"Status       : {item.status} (LMS: {item.status_lms or '-'} | And: {item.status_android} | iOS: {item.status_ios})",
            f"AC / Title   : {item.acceptance_criteria or item.title}",
            f"Pre-Condition: {item.pre_condition}",
            f"Test Data    : {item.test_data}",
            f"PIC Test     : {item.pic_test or '-'}",
            f"Evidence     : {item.attachment_passed or item.evidence}",
            f"Notes        : {item.notes or '-'}",
            "",
            "Steps (LMS):",
            item.steps,
            "",
            "Expected Result:",
            item.expected,
            "",
            "Actual Result:",
            item.actual,
        ]
        return f"Test Case {item.id} [{item.role}] ({item.status})", "\n".join(lines), resolve_evidence_path(item.attachment_passed or item.evidence)

    if category == "Bug" and isinstance(item, BugItem):
        lines = [
            f"ID           : {item.id}",
            f"User Story   : {item.user_story or '-'}",
            f"User / Role  : {item.user_role}",
            f"Platform     : {item.platform}",
            f"Feature/Mod  : {item.module}",
            f"Status       : {item.bug_status} | Priority: {item.priority} | Severity: {item.severity}",
            f"Up / ENV     : {item.up_wave} | {item.env} | Finding at: {item.finding_at}",
            f"Assignee Dev : {item.assignee_dev or '-'}",
            f"Created      : {item.created_by} @ {item.created_at or '-'}",
            f"Dev Done     : {item.dev_done_date or '-'}",
            f"Source       : {item.source} ({item.auth_mode})",
            f"Title        : {item.title}",
            f"Att. Failed  : {item.evidence}",
            f"Att. Passed  : {item.attachment_passed or '-'}",
            f"Notes        : {item.notes or '-'}",
            "",
            "Steps to Reproduce:",
            item.steps,
            "",
            "Expected Result:",
            item.expected,
            "",
            "Actual / Description:",
            item.actual,
        ]
        return f"Bug {item.id} [{item.bug_status} / {item.priority}]", "\n".join(lines), resolve_evidence_path(item.evidence)

    if category == "MissedReq" and isinstance(item, MissedRequirementItem):
        lines = [
            f"ID           : {item.id}",
            f"User / Plat  : {item.user} | {item.platform}",
            f"Feature      : {item.feature}",
            f"Status / Prio: {item.status} | {item.priority}",
            f"Assignee Dev : {item.assignment_dev or '-'}",
            f"Created      : {item.created_by} @ {item.created_at or '-'}",
            f"Taiga Ref    : {item.taiga_ref or '-'}",
            f"Notes        : {item.notes or '-'}",
            "",
            "Description:",
            item.description,
            "",
            "Expected Result:",
            item.expected_result or "-",
        ]
        return f"Missed Req {item.id} [{item.status}]", "\n".join(lines), resolve_evidence_path(item.attachment_failed)

    if category == "Formula" and isinstance(item, FormulaCheckItem):
        lines = [
            f"User         : {item.user}",
            f"Page         : {item.page}",
            f"Value / Type : {item.value} ({item.widget_type})",
            f"Checked QA   : {'True' if item.checked_by_qa else 'False'}",
            f"API          : {item.api or '-'}",
            f"Formula BE   : {item.formula_from_be or '-'}",
            f"Notes        : {item.notes or '-'}",
            "",
            "Description:",
            item.description,
        ]
        return f"Formula — {item.value}", "\n".join(lines), None

    if category == "LogActivity" and isinstance(item, LogActivityItem):
        lines = [
            f"User         : {item.user}",
            f"Menu         : {item.menu}",
            f"Sub Menu     : {item.sub_menu or '-'}",
            "",
            f"Expected Action  : R={item.exp_read} | C={item.exp_create} | D={item.exp_delete} | U={item.exp_update}",
            f"BE & FE TESTED   : R={item.tested_read} | C={item.tested_create} | D={item.tested_delete} | U={item.tested_update}",
        ]
        return f"Log Activity — {item.user} / {item.menu}", "\n".join(lines), None

    if category == "Performance" and isinstance(item, PerformanceResult):
        lines = [
            f"Executed At  : {item.executed_at or '-'}",
            f"Config       : {item.vus} VUs / {item.duration_sec}s",
            f"Status       : {item.status}",
            f"Total Req    : {item.total_requests} (Failed: {item.failed_requests}, Err: {item.error_rate * 100:.2f}%)",
            f"Latency (ms) : Min {item.min_ms:.2f} | Avg {item.avg_latency_ms:.2f} | P90 {item.p90_ms:.2f} | P95 {item.p95_latency_ms:.2f} | Max {item.max_ms:.2f}",
            f"Throughput   : {item.requests_per_second:.2f} RPS",
            f"Summary      : {item.bottleneck_summary or '-'}",
            "",
            f"URLs Tested ({len(item.urls_tested)}):",
        ]
        lines.extend(f"  - {url}" for url in item.urls_tested)
        if item.routes:
            lines.append("")
            lines.append("Route Breakdown:")
            for route in item.routes:
                lines.append(
                    f"  - {route.path}: {route.hits} hits, P95 {route.p95_ms:.1f}ms, Err {route.error_rate * 100:.1f}% [{route.status}]"
                )
        return "Detail Performance (k6)", "\n".join(lines), None

    return f"Detail {category}", str(item), None


class QATuiApp(App):
    TITLE = "QA tools"
    SUB_TITLE = "Recon • Record • Custom API/UI • Regression • Perf • AI Excel"

    CSS = """
    Screen {
        layout: vertical;
        background: #090d16;
        color: #f8fafc;
    }

    Header {
        background: #090d16;
        color: #f8fafc;
        border-bottom: solid #1e293b;
    }

    Footer {
        background: #090d16;
        color: #94a3b8;
        border-top: solid #1e293b;
    }

    #kpi-strip {
        height: 5;
        padding: 0 1;
        background: #090d16;
        border-bottom: solid #1e293b;
    }

    .kpi-card {
        width: 1fr;
        height: 100%;
        background: #0f172a;
        border: solid #1e293b;
        padding: 0 1;
        margin: 0 1 0 0;
        content-align: left middle;
    }

    .kpi-card:last-of-type {
        margin-right: 0;
    }

    .kpi-label {
        color: #94a3b8;
        text-style: bold;
    }

    .kpi-value {
        color: #38bdf8;
        text-style: bold;
    }

    #main-layout {
        layout: horizontal;
        height: 1fr;
        background: #090d16;
    }

    #main-layout.stacked {
        layout: vertical;
    }

    #left-panel {
        width: 40;
        height: 1fr;
        padding: 1 2;
        background: #0f172a;
        border-right: solid #1e293b;
    }

    #main-layout.stacked #left-panel {
        width: 100%;
        height: 45%;
        border-right: none;
        border-bottom: solid #1e293b;
    }

    #right-panel {
        width: 1fr;
        height: 1fr;
        padding: 1 2;
        background: #090d16;
    }

    #main-layout.stacked #right-panel {
        width: 100%;
        height: 1fr;
    }

    .section-title {
        text-style: bold;
        color: #38bdf8;
        margin-top: 1;
        margin-bottom: 1;
    }

    .section-title:first-of-type {
        margin-top: 0;
    }

    .field-label {
        color: #cbd5e1;
        margin-bottom: 0;
    }

    Input {
        background: #090d16;
        color: #f8fafc;
        border: solid #1e293b;
        margin-bottom: 1;
    }

    Input:focus {
        border: solid #38bdf8;
    }

    Select {
        margin-bottom: 1;
    }

    Select > SelectCurrent {
        background: #090d16;
        color: #f8fafc;
        border: solid #1e293b;
    }

    Select:focus > SelectCurrent {
        border: solid #38bdf8;
    }

    Button {
        width: 100%;
        background: #1e293b;
        color: #f8fafc;
        border: solid #1e293b;
        margin-bottom: 1;
    }

    Button:hover {
        background: #0f172a;
        border: solid #38bdf8;
        color: #38bdf8;
    }

    Button:focus {
        border: solid #38bdf8;
    }

    Button.btn-accent {
        background: #0f172a;
        color: #38bdf8;
        border: solid #38bdf8;
        text-style: bold;
    }

    Button.btn-accent:hover {
        background: #38bdf8;
        color: #090d16;
    }

    Button.btn-danger {
        background: #0f172a;
        color: #f8fafc;
        border: solid #334155;
    }

    Button.btn-danger:hover {
        border: solid #38bdf8;
        color: #38bdf8;
    }

    Button:disabled {
        opacity: 0.45;
    }

    TabbedContent {
        height: 1fr;
        background: #0f172a;
        border: solid #1e293b;
    }

    Tabs {
        background: #090d16;
        border-bottom: solid #1e293b;
    }

    Tab {
        background: #090d16;
        color: #94a3b8;
    }

    Tab.-active {
        color: #38bdf8;
        text-style: bold;
    }

    Underline > .underline--bar {
        color: #38bdf8;
        background: #1e293b;
    }

    ContentSwitcher {
        height: 1fr;
        background: #0f172a;
    }

    TabPane {
        height: 1fr;
        padding: 1;
        background: #0f172a;
    }

    #findings-toolbar, #log-toolbar {
        height: auto;
        margin-bottom: 1;
    }

    #findings-filter {
        width: 24;
        margin-right: 1;
        margin-bottom: 0;
    }

    #findings-search {
        width: 1fr;
        margin-bottom: 0;
    }

    #log-toolbar Button {
        width: auto;
        min-width: 16;
        margin-right: 1;
        margin-bottom: 0;
    }

    #findings-hint {
        color: #94a3b8;
        margin-bottom: 1;
    }

    #findings-table {
        height: 1fr;
        background: #090d16;
        color: #f8fafc;
        border: solid #1e293b;
    }

    DataTable > .datatable--header {
        background: #1e293b;
        color: #38bdf8;
        text-style: bold;
    }

    DataTable > .datatable--cursor {
        background: #1e293b;
        color: #f8fafc;
    }

    #process-log {
        height: 1fr;
        background: #090d16;
        color: #cbd5e1;
        border: solid #1e293b;
    }

    #author-watermark {
        height: auto;
        padding: 0 2;
        background: #090d16;
        color: #64748b;
        content-align: right middle;
        border-top: solid #1e293b;
    }
    """

    BINDINGS = [
        ("q", "quit", "Keluar"),
        ("r", "refresh_summary", "Refresh"),
        ("x", "stop_worker", "Stop Worker"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._worker_status = "Idle"
        self._worker_running = False
        self._worker_aborted = False
        self._active_proc: asyncio.subprocess.Process | None = None
        self._row_items: dict[str, tuple[str, Any]] = {}
        self._log_lines: list[str] = []
        self._last_record_config: dict[str, Any] = {
            "module": "General",
            "title": "Manual E2E Flow",
            "status": "Auto",
            "test_type": "E2E",
            "capture_4xx": True,
            "role": "ADMIN",
            "platform": "LMS",
            "finding_at": "Internal QA",
        }
        self._last_perf_config: dict[str, str] = {
            "vus": "10",
            "duration": "10",
        }

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="kpi-strip"):
            with Vertical(classes="kpi-card"):
                yield Static("PAGES", classes="kpi-label")
                yield Static("0", id="kpi-pages", classes="kpi-value")
            with Vertical(classes="kpi-card"):
                yield Static("TEST CASES", classes="kpi-label")
                yield Static("0", id="kpi-tcs", classes="kpi-value")
            with Vertical(classes="kpi-card"):
                yield Static("BUGS", classes="kpi-label")
                yield Static("0", id="kpi-bugs", classes="kpi-value")
            with Vertical(classes="kpi-card"):
                yield Static("SESSION", classes="kpi-label")
                yield Static("Guest", id="kpi-session", classes="kpi-value")
            with Vertical(classes="kpi-card"):
                yield Static("WORKER", classes="kpi-label")
                yield Static("Idle", id="kpi-worker", classes="kpi-value")

        with Container(id="main-layout"):
            with VerticalScroll(id="left-panel"):
                yield Label("Konfigurasi Target", classes="section-title")
                yield Label("Target URL", classes="field-label")
                yield Input(placeholder="https://example.com", id="target-url")
                yield Label("Max Depth", classes="field-label")
                yield Input(value="2", placeholder="2", id="max-depth")

                yield Label("Alur QA Utama", classes="section-title")
                yield Button("Setup & Auth", id="btn-hub-setup")
                yield Button("Recon Scan", id="btn-recon")
                yield Button("Manual QA", id="btn-hub-manual")
                yield Button("Custom Test (API / UI)", id="btn-hub-custom")
                yield Button("Auto & Perf Suite", id="btn-hub-suite")
                yield Button("Report & Data Hub", id="btn-hub-report", classes="btn-accent")

                yield Label("Kontrol Worker", classes="section-title")
                yield Button("Stop Active Worker (x)", id="btn-stop-worker", disabled=True)

            with Vertical(id="right-panel"):
                with TabbedContent(id="right-tabs"):
                    with TabPane("Ringkasan Temuan & Test Cases", id="tab-findings"):
                        with Horizontal(id="findings-toolbar"):
                            yield Select(
                                FINDINGS_FILTER_OPTIONS,
                                value="all",
                                allow_blank=False,
                                id="findings-filter",
                            )
                            yield Input(
                                placeholder="Cari URL, ID, modul, detail, atau status...",
                                id="findings-search",
                            )
                        yield Static(
                            "Pilih baris lalu tekan Enter / klik untuk inspeksi detail & evidence.",
                            id="findings-hint",
                        )
                        yield DataTable(
                            id="findings-table",
                            zebra_stripes=True,
                            cursor_type="row",
                        )
                    with TabPane("Live Execution Log", id="tab-logs"):
                        with Horizontal(id="log-toolbar"):
                            yield Button("Copy Log", id="btn-copy-log")
                            yield Button("Export Log", id="btn-export-log")
                            yield Button("Clear Log", id="btn-clear-log")
                        yield RichLog(id="process-log", highlight=True, markup=True)
        yield Static(
            "Built by [@click=app.open_author][#38bdf8 underline]randizp.my.id[/#38bdf8 underline][/]",
            id="author-watermark",
        )
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#findings-table", DataTable)
        table.add_columns("Kategori", "Item / ID", "Detail", "Source / Mode", "Status")
        self.apply_responsive_layout(self.size.width)
        self.load_initial_target()
        self.refresh_summary_table()

    def on_resize(self, event: events.Resize) -> None:
        self.apply_responsive_layout(event.size.width)

    def apply_responsive_layout(self, width: int) -> None:
        main_layout = self.query_one("#main-layout", Container)
        if width < COMPACT_BREAKPOINT:
            main_layout.add_class("stacked")
        else:
            main_layout.remove_class("stacked")

    def action_open_author(self) -> None:
        webbrowser.open("https://randizp.my.id")
        self.notify("Membuka https://randizp.my.id")

    def load_initial_target(self) -> None:
        report = self._read_current_report()
        if report is None:
            return
        url_input = self.query_one("#target-url", Input)
        if report.target_url and not url_input.value:
            url_input.value = report.target_url

    def _read_current_report(self) -> ReconReport | None:
        if not RAW_FINDINGS_PATH.exists():
            return None
        try:
            return ReconReport.model_validate_json(RAW_FINDINGS_PATH.read_text(encoding="utf-8"))
        except Exception:
            return None

    def _set_worker_state(self, running: bool, label: str = "Idle") -> None:
        self._worker_running = running
        self._worker_status = label
        self.query_one("#kpi-worker", Static).update(self._worker_status)
        self.query_one("#btn-stop-worker", Button).disabled = not running

    def update_kpi_strip(self, report: ReconReport | None) -> None:
        self.query_one("#kpi-session", Static).update(
            format_session_kpi(SESSION_PATH, SESSION_STORAGE_PATH)
        )
        self.query_one("#kpi-worker", Static).update(self._worker_status)

        if report is None:
            self.query_one("#kpi-pages", Static).update("0")
            self.query_one("#kpi-tcs", Static).update("0")
            self.query_one("#kpi-bugs", Static).update("0")
            return

        guest_pages = sum(1 for p in report.pages if p.auth_mode == "guest")
        auth_pages = sum(1 for p in report.pages if p.auth_mode == "authenticated")
        pass_count = sum(1 for tc in report.test_cases if tc.status == "Pass")
        fail_count = sum(1 for tc in report.test_cases if tc.status == "Fail")
        blocked_count = sum(1 for tc in report.test_cases if tc.status == "Blocked")
        high_bugs = sum(1 for bug in report.bugs if bug.severity == "High")

        self.query_one("#kpi-pages", Static).update(f"{len(report.pages)} ({guest_pages}G/{auth_pages}A)")
        self.query_one("#kpi-tcs", Static).update(
            f"{len(report.test_cases)} ({pass_count}P/{fail_count}F/{blocked_count}B)"
        )
        self.query_one("#kpi-bugs", Static).update(f"{len(report.bugs)} ({high_bugs} High)")

    def action_refresh_summary(self) -> None:
        self.refresh_summary_table()

    def action_stop_worker(self) -> None:
        if not self._worker_running or self._active_proc is None:
            self.notify("Tidak ada worker aktif yang sedang berjalan.")
            return
        self._worker_aborted = True
        try:
            self._active_proc.terminate()
            self.log_message("[bold #38bdf8]>>> Menghentikan worker aktif atas permintaan user...[/bold #38bdf8]")
            self.notify("Menghentikan worker aktif...", severity="warning")
        except ProcessLookupError:
            pass
        except Exception as exc:
            self.log_message(f"[bold #f8fafc]Gagal menghentikan worker: {exc}[/bold #f8fafc]")

    def _matches_filter_and_search(
        self,
        category: str,
        row_values: tuple[str, str, str, str, str],
        is_issue: bool,
    ) -> bool:
        filter_val = str(self.query_one("#findings-filter", Select).value or "all")
        query = self.query_one("#findings-search", Input).value.strip().lower()

        if filter_val == "issues" and not is_issue:
            return False
        if filter_val == "page" and category != "Page":
            return False
        if filter_val == "testcase" and category != "TestCase":
            return False
        if filter_val == "bug" and category != "Bug":
            return False
        if filter_val == "missed" and category != "MissedReq":
            return False
        if filter_val == "formula" and category != "Formula":
            return False
        if filter_val == "log" and category != "LogActivity":
            return False
        if filter_val == "performance" and category != "Performance":
            return False

        if query:
            haystack = " ".join(row_values).lower()
            if query not in haystack:
                return False
        return True

    def refresh_summary_table(self) -> None:
        try:
            table = self.query_one("#findings-table", DataTable)
        except NoMatches:
            return
        table.clear()
        self._row_items.clear()

        if not RAW_FINDINGS_PATH.exists():
            self.update_kpi_strip(None)
            table.add_row("Info", str(RAW_FINDINGS_PATH), "Belum ada data temuan", "-", "-")
            return

        try:
            report = ReconReport.model_validate_json(RAW_FINDINGS_PATH.read_text(encoding="utf-8"))
        except Exception as exc:
            self.update_kpi_strip(None)
            table.add_row("Error", str(RAW_FINDINGS_PATH), str(exc), "-", "Invalid")
            return

        self.update_kpi_strip(report)

        filter_val = str(self.query_one("#findings-filter", Select).value or "all")
        query = self.query_one("#findings-search", Input).value.strip()

        if filter_val == "all" and not query:
            table.add_row(
                "Summary",
                report.target_url,
                f"Pages: {len(report.pages)} | TC: {len(report.test_cases)} | Bugs: {len(report.bugs)}",
                report.last_updated or "-",
                "Loaded",
            )

        added = 0
        for idx, page in enumerate(report.pages):
            err_detail = (
                f"Console: {len(page.console_errors)}, "
                f"Net>=400: {len(page.network_errors)}, "
                f"Forms: {len(page.forms)}"
            )
            status = (
                "Overflow"
                if page.mobile_overflow
                else ("Issue" if (page.console_errors or page.network_errors) else "OK")
            )
            row = ("Page", page.url, err_detail, page.auth_mode, status)
            is_issue = status != "OK"
            if self._matches_filter_and_search("Page", row, is_issue):
                key = f"page-{idx}"
                table.add_row(*row, key=key)
                self._row_items[key] = ("Page", page)
                added += 1

        for idx, tc in enumerate(report.test_cases):
            row = ("TestCase", f"{tc.id} - {tc.module}", tc.title, tc.source, tc.status)
            is_issue = tc.status in ("Fail", "Blocked")
            if self._matches_filter_and_search("TestCase", row, is_issue):
                key = f"tc-{idx}"
                table.add_row(*row, key=key)
                self._row_items[key] = ("TestCase", tc)
                added += 1

        for idx, bug in enumerate(report.bugs):
            row = (
                "Bug",
                f"{bug.id} - {bug.module}",
                bug.title,
                f"{bug.source} / {bug.auth_mode}",
                bug.severity,
            )
            if self._matches_filter_and_search("Bug", row, True):
                key = f"bug-{idx}"
                table.add_row(*row, key=key)
                self._row_items[key] = ("Bug", bug)
                added += 1

        for idx, mr in enumerate(report.missed_requirements):
            row = ("MissedReq", f"{mr.id} - {mr.feature}", mr.description, f"{mr.user} / {mr.platform}", mr.status)
            if self._matches_filter_and_search("MissedReq", row, mr.status != "Done"):
                key = f"mr-{idx}"
                table.add_row(*row, key=key)
                self._row_items[key] = ("MissedReq", mr)
                added += 1

        for idx, fc in enumerate(report.formula_checks):
            row = ("Formula", f"{fc.page} - {fc.value}", fc.description, f"{fc.user} / {fc.widget_type}", "Checked" if fc.checked_by_qa else "Pending")
            if self._matches_filter_and_search("Formula", row, not fc.checked_by_qa):
                key = f"formula-{idx}"
                table.add_row(*row, key=key)
                self._row_items[key] = ("Formula", fc)
                added += 1

        for idx, la in enumerate(report.log_activities):
            has_gap = (
                (la.exp_read and not la.tested_read)
                or (la.exp_create and not la.tested_create)
                or (la.exp_delete and not la.tested_delete)
                or (la.exp_update and not la.tested_update)
            )
            row = ("LogActivity", f"{la.user} - {la.menu}", la.sub_menu or "-", "CRUD BE/FE", "Gap" if has_gap else "OK")
            if self._matches_filter_and_search("LogActivity", row, has_gap):
                key = f"log-{idx}"
                table.add_row(*row, key=key)
                self._row_items[key] = ("LogActivity", la)
                added += 1

        if report.performance is not None:
            perf = report.performance
            row = (
                "Performance",
                f"k6 ({perf.vus} VUs / {perf.duration_sec}s)",
                (
                    f"Avg: {perf.avg_latency_ms:.2f}ms | "
                    f"P95: {perf.p95_latency_ms:.2f}ms | "
                    f"RPS: {perf.requests_per_second:.2f} | "
                    f"Err: {perf.error_rate * 100:.2f}%"
                ),
                f"{len(perf.urls_tested)} URLs",
                perf.status,
            )
            is_issue = perf.status in ("Fail", "Blocked")
            if self._matches_filter_and_search("Performance", row, is_issue):
                key = "perf-0"
                table.add_row(*row, key=key)
                self._row_items[key] = ("Performance", perf)
                added += 1

        if added == 0 and (filter_val != "all" or query):
            table.add_row("Info", "Filter aktif", "Tidak ada item yang cocok dengan filter/pencarian.", "-", "-")

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "findings-filter" and self.is_mounted:
            self.refresh_summary_table()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "findings-search" and self.is_mounted:
            self.refresh_summary_table()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        row_key = str(event.row_key.value) if event.row_key is not None else ""
        if row_key not in self._row_items:
            return
        category, item = self._row_items[row_key]
        title, detail_text, evidence_path = format_finding_detail(category, item)
        copy_md = (
            format_issue_report(item, report=self._read_current_report())
            if category == "Bug" and isinstance(item, BugItem)
            else None
        )
        self.push_screen(
            FindingDetailModal(title, detail_text, evidence_path, copy_markdown_text=copy_md)
        )

    def get_target_url(self) -> str:
        return self.query_one("#target-url", Input).value.strip()

    def get_max_depth(self) -> str:
        raw = self.query_one("#max-depth", Input).value.strip()
        return raw if raw.isdigit() else "2"

    def focus_log_tab(self) -> None:
        self.query_one("#right-tabs", TabbedContent).active = "tab-logs"

    def log_message(self, message: str, plain_text: str | None = None) -> None:
        self.query_one("#process-log", RichLog).write(message)
        self._log_lines.append(plain_text if plain_text is not None else message)

    def _ensure_idle_worker(self) -> bool:
        if self._worker_running:
            self.notify(
                f"Worker '{self._worker_status}' masih berjalan. Tekan Stop (x) terlebih dahulu.",
                severity="warning",
            )
            return False
        return True

    def _validate_target_url(self, action_name: str) -> str | None:
        target_url = self.get_target_url()
        if not target_url:
            self.focus_log_tab()
            self.log_message(f"[#38bdf8]Target URL wajib diisi sebelum menjalankan {action_name}.[/#38bdf8]")
            self.notify(f"Target URL wajib diisi untuk {action_name}.", severity="warning")
            return None
        if not is_valid_http_url(target_url):
            self.focus_log_tab()
            self.log_message(
                f"[#38bdf8]Format Target URL tidak valid: '{target_url}'. Gunakan skema http:// atau https://.[/#38bdf8]"
            )
            self.notify("Target URL harus diawali http:// atau https://", severity="error")
            return None
        return target_url

    def _guard_domain_and_run(self, target_url: str, proceed: Callable[[], None]) -> None:
        report = self._read_current_report()
        if report and report.target_url:
            current_host = extract_host(report.target_url)
            new_host = extract_host(target_url)
            if current_host and new_host and current_host != new_host:
                def _on_choice(choice: str | None) -> None:
                    if choice == "archive":
                        self._perform_archive_reset()
                        proceed()
                    elif choice == "continue":
                        proceed()

                self.push_screen(
                    DomainMismatchModal(report.target_url, target_url),
                    callback=_on_choice,
                )
                return
        proceed()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id

        if button_id == "btn-stop-worker":
            self.action_stop_worker()
            return
        if button_id == "btn-copy-log":
            self.copy_execution_log()
            return
        if button_id == "btn-clear-log":
            self.query_one("#process-log", RichLog).clear()
            self._log_lines.clear()
            self.notify("Log dibersihkan.")
            return
        if button_id == "btn-export-log":
            self.export_execution_log()
            return
        if button_id == "btn-hub-setup":
            session_state = format_session_kpi(SESSION_PATH, SESSION_STORAGE_PATH)
            self.push_screen(
                ActionHubModal(
                    title="Setup & Auth Hub",
                    subtitle=f"Status sesi saat ini: {session_state}. Pilih aksi setup atau autentikasi.",
                    actions=[
                        ("auth", "Auth (Login Manual di Chrome)", "accent"),
                        ("project_meta", "Setup Project & Doc Acuan", "default"),
                        ("clear_session", "Clear Session (Switch ke Guest)", "danger"),
                    ],
                ),
                callback=self._on_setup_hub_choice,
            )
            return
        if button_id == "btn-hub-manual":
            self.push_screen(
                ActionHubModal(
                    title="Manual QA Hub",
                    subtitle="Pilih aktivitas exploratory, perekaman flow, atau pencatatan temuan manual.",
                    actions=[
                        ("record", "Record Browser Flow (Manual Action)", "accent"),
                        ("bug_mr", "Tambah Bug / Missed Requirement", "default"),
                        ("formula_log", "Audit Formula / Log Activity CRUD", "default"),
                    ],
                ),
                callback=self._on_manual_hub_choice,
            )
            return
        if button_id == "btn-hub-custom":
            self.push_screen(
                ActionHubModal(
                    title="Custom Test Hub (Form, API & UI)",
                    subtitle="Jalankan Form Automation dinamis per path (Headed), Custom API, atau Custom UI dari satu pintu.",
                    actions=[
                        ("form_auto", "Form Automation (By Path + Headed Browser)", "accent"),
                        ("custom_api", "Custom API (Ad-hoc / api_scenarios.json)", "default"),
                        ("custom_ui", "Custom UI (Ad-hoc / ui_scenarios.json)", "default"),
                        ("open_json", "Buka Folder Scenario Data (tests/data)", "default"),
                    ],
                ),
                callback=self._on_custom_hub_choice,
            )
            return
        if button_id == "btn-hub-suite":
            self.push_screen(
                ActionHubModal(
                    title="Auto & Performance Suite",
                    subtitle="Jalankan regresi otomatis (pytest), uji beban (k6), atau keduanya berurutan.",
                    actions=[
                        ("regression", "Auto Regression (pytest + Playwright)", "accent"),
                        ("perf", "Guarded Performance Test (k6)", "default"),
                        ("full_suite", "Full Suite: Regression (Pending) -> Perf k6", "default"),
                    ],
                ),
                callback=self._on_suite_hub_choice,
            )
            return
        if button_id == "btn-hub-report":
            self.push_screen(
                ActionHubModal(
                    title="Report & Data Hub",
                    subtitle="Bangun laporan QA (AI, Excel, HTML), buka file hasil, atau arsipkan sesi.",
                    actions=[
                        ("ai_excel_html", "AI Synthesis + Excel + Buka HTML Report", "accent"),
                        ("ai_excel", "AI Synthesis + Export Excel", "default"),
                        ("excel_direct", "Export Excel Direct (Tanpa AI)", "default"),
                        ("html_open", "Export & Buka HTML Presentation Report", "default"),
                        ("open_excel", "Buka Laporan Excel (.xlsx)", "default"),
                        ("archive_reset", "Archive & Reset Findings", "danger"),
                    ],
                ),
                callback=self._on_report_hub_choice,
            )
            return

        if not self._ensure_idle_worker():
            return

        if button_id == "btn-recon":
            self._launch_recon()

    def _launch_auth(self) -> None:
        if not self._ensure_idle_worker():
            return
        target_url = self._validate_target_url("Auth")
        if not target_url:
            return
        self._guard_domain_and_run(
            target_url,
            lambda: self.run_worker_command(
                "Auth",
                [sys.executable, "-m", "src.workers.recon_worker", "--auth", target_url],
            ),
        )

    def _launch_recon(self) -> None:
        if not self._ensure_idle_worker():
            return
        target_url = self._validate_target_url("Recon")
        if not target_url:
            return
        self._guard_domain_and_run(
            target_url,
            lambda: self.run_worker_command(
                "Recon",
                [
                    sys.executable,
                    "-m",
                    "src.workers.recon_worker",
                    "--scan",
                    target_url,
                    "--max-depth",
                    self.get_max_depth(),
                ],
            ),
        )

    def _launch_record(self) -> None:
        if not self._ensure_idle_worker():
            return
        target_url = self._validate_target_url("Record")
        if not target_url:
            return
        self._guard_domain_and_run(
            target_url,
            lambda: self.push_screen(
                RecordScenarioModal(
                    default_module=str(self._last_record_config["module"]),
                    default_title=str(self._last_record_config["title"]),
                    default_status=str(self._last_record_config["status"]),
                    default_role=str(self._last_record_config.get("role", "ADMIN")),
                    default_platform=str(self._last_record_config.get("platform", "LMS")),
                    default_finding_at=str(self._last_record_config.get("finding_at", "Internal QA")),
                    default_test_type=str(self._last_record_config.get("test_type", "E2E")),
                    default_capture_4xx=bool(self._last_record_config.get("capture_4xx", True)),
                ),
                callback=lambda payload: self._on_record_submitted(target_url, payload),
            ),
        )

    def _on_setup_hub_choice(self, choice: str | None) -> None:
        if choice == "auth":
            self._launch_auth()
        elif choice == "project_meta":
            report = self._read_current_report()
            self.push_screen(
                ProjectMetaModal(report.metadata if report else ProjectMetadata()),
                callback=self._on_project_meta_saved,
            )
        elif choice == "clear_session":
            self.request_clear_session()

    def _on_manual_hub_choice(self, choice: str | None) -> None:
        if choice == "record":
            self._launch_record()
        elif choice == "bug_mr":
            report = self._read_current_report()
            meta = report.metadata if report else ProjectMetadata()
            self.push_screen(
                BugOrMissedReqModal(
                    default_env=meta.env,
                    default_wave=meta.release_wave,
                    default_pic=meta.qa_pic,
                ),
                callback=self._on_bug_or_mr_saved,
            )
        elif choice == "formula_log":
            self.push_screen(
                FormulaOrLogModal(),
                callback=self._on_formula_or_log_saved,
            )

    def _on_custom_hub_choice(self, choice: str | None) -> None:
        if choice == "open_json":
            self.open_scenario_data_dir()
            return
        if choice in ("form_auto", "custom_api", "custom_ui") and not self._ensure_idle_worker():
            return
        if choice == "form_auto":
            report = self._read_current_report()
            pages_with_forms = (
                [p for p in report.pages if extract_interactive_form_fields(p)]
                if report
                else []
            )
            base_url = self.get_target_url()
            if not base_url and not pages_with_forms:
                self.notify(
                    "Isi Target URL terlebih dahulu sebelum menjalankan Smart Automation.",
                    severity="warning",
                )
                return
            self.push_screen(
                FormAutomationModal(pages_with_forms, base_url=base_url),
                callback=self._on_form_auto_submitted,
            )
        elif choice == "custom_api":
            self.push_screen(
                CustomScenarioModal("api", default_url=self.get_target_url()),
                callback=self._on_custom_api_submitted,
            )
        elif choice == "custom_ui":
            self.push_screen(
                CustomScenarioModal("ui", default_url=self.get_target_url()),
                callback=self._on_custom_ui_submitted,
            )

    def _on_suite_hub_choice(self, choice: str | None) -> None:
        if choice is None or not self._ensure_idle_worker():
            return
        if not RAW_FINDINGS_PATH.exists():
            self.focus_log_tab()
            self.log_message(
                f"[#38bdf8]File temuan belum tersedia: {RAW_FINDINGS_PATH}[/#38bdf8]"
            )
            self.notify("Jalankan Recon terlebih dahulu sebelum Suite.", severity="warning")
            return
        if choice == "regression":
            self.push_screen(
                AutoRegressionModal(),
                callback=self._on_auto_regression_submitted,
            )
        elif choice == "perf":
            self.push_screen(
                PerfConfigModal(
                    default_vus=self._last_perf_config["vus"],
                    default_duration=self._last_perf_config["duration"],
                ),
                callback=self._on_perf_submitted,
            )
        elif choice == "full_suite":
            vus = self._last_perf_config.get("vus", "10")
            duration = self._last_perf_config.get("duration", "10")
            self.run_worker_pipeline(
                "Full Suite",
                [
                    (
                        "Auto Regression (Pending)",
                        [sys.executable, "-m", "src.workers.auto_runner", "--mode", "pending"],
                    ),
                    (
                        f"Guarded Perf k6 ({vus} VUs/{duration}s)",
                        [
                            sys.executable,
                            "-m",
                            "src.workers.perf_runner",
                            "--vus",
                            vus,
                            "--duration",
                            duration,
                        ],
                    ),
                ],
            )

    def _on_report_hub_choice(self, choice: str | None) -> None:
        if choice is None:
            return
        if choice == "open_excel":
            self.open_excel_report()
            return
        if choice == "html_open":
            self.export_and_open_html_report()
            return
        if choice == "archive_reset":
            self.request_archive_reset()
            return
        if not self._ensure_idle_worker():
            return
        if not RAW_FINDINGS_PATH.exists():
            self.focus_log_tab()
            self.log_message(
                f"[#38bdf8]File temuan belum tersedia: {RAW_FINDINGS_PATH}[/#38bdf8]"
            )
            self.notify("Jalankan Recon/Record dulu sebelum generate report.", severity="warning")
            return
        if choice == "excel_direct":
            self.run_worker_command(
                "Export Excel",
                [sys.executable, "-m", "src.reporting.report_builder"],
            )
        elif choice == "ai_excel":
            self.run_worker_command(
                "AI + Excel",
                [sys.executable, "-m", "src.ai.ai_synthesizer"],
            )
        elif choice == "ai_excel_html":
            self.run_worker_pipeline(
                "AI + Excel + HTML",
                [("AI Synthesis + Excel", [sys.executable, "-m", "src.ai.ai_synthesizer"])],
                on_success=self.export_and_open_html_report,
            )

    def _on_auto_regression_submitted(self, mode: str | None) -> None:
        if mode is None or not self._ensure_idle_worker():
            return
        mode_labels = {
            "pending": "Auto Regression (Pending)",
            "failed": "Auto Regression (Re-test Fail)",
            "all": "Auto Regression (All)",
        }
        self.run_worker_command(
            mode_labels.get(mode, "Auto Regression"),
            [sys.executable, "-m", "src.workers.auto_runner", "--mode", mode],
        )

    def _load_or_create_report(self) -> ReconReport:
        existing = self._read_current_report()
        if existing is not None:
            return existing
        return ReconReport(target_url=self.get_target_url() or "https://example.com")

    def _save_report(self, report: ReconReport) -> None:
        RAW_FINDINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        report.last_updated = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        RAW_FINDINGS_PATH.write_text(report.model_dump_json(indent=2), encoding="utf-8")
        self.refresh_summary_table()

    def _on_project_meta_saved(self, payload: dict | None) -> None:
        if payload is None:
            return
        report = self._load_or_create_report()
        report.metadata = report.metadata.model_copy(update=payload)
        if not report.target_url and payload.get("link_staging"):
            report.target_url = str(payload["link_staging"])
        self._save_report(report)
        self.log_message("[bold #38bdf8]Metadata Project & Doc Acuan diperbarui.[/bold #38bdf8]")
        self.notify("Metadata Project & Doc Acuan disimpan.")

    def _on_bug_or_mr_saved(self, payload: dict | None) -> None:
        if payload is None:
            return
        report = self._load_or_create_report()
        now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if payload["kind"] == "missed":
            next_num = len(report.missed_requirements) + 1
            mr = MissedRequirementItem(
                id=f"MR-{next_num:03d}",
                user=payload["user"],
                platform=payload["platform"],
                feature=payload["feature"],
                description=payload["description"],
                expected_result=payload["expected"],
                attachment_passed=payload["att_pass"],
                attachment_failed=payload["att_fail"],
                assignment_dev=payload["assignee_dev"],
                status=payload["status"],
                priority=payload["priority"],
                notes=payload["notes"],
                created_by=payload["created_by"],
                created_at=now_ts,
                taiga_ref=payload["taiga_ref"],
            )
            report.missed_requirements.append(mr)
            self._save_report(report)
            self.log_message(f"[bold #38bdf8]Missed Requirement {mr.id} ({mr.feature}) ditambahkan.[/bold #38bdf8]")
            self.notify(f"Missed Requirement {mr.id} disimpan.")
        else:
            next_num = len(report.bugs) + 1
            prio = payload["priority"] if payload["priority"] in ("High", "Medium", "Low") else "Medium"
            bug = BugItem(
                id=f"BUG-{next_num:03d}",
                module=payload["feature"],
                title=payload["description"][:120],
                severity=prio,
                priority=prio,
                steps=payload["notes"] or "Lihat deskripsi defect.",
                expected=payload["expected"] or "-",
                actual=payload["description"],
                evidence=payload["att_fail"],
                attachment_passed=payload["att_pass"],
                source="Manual",
                auth_mode="authenticated" if SESSION_PATH.exists() else "guest",
                user_role=payload["user"],
                platform=payload["platform"],
                user_story=payload["user_story"],
                assignee_dev=payload["assignee_dev"],
                bug_status=payload["status"],
                up_wave=payload["up_wave"],
                env=payload["env"],
                notes=payload["notes"],
                finding_at=payload["finding_at"],
                created_by=payload["created_by"],
                created_at=now_ts,
            )
            report.bugs.append(bug)
            self._save_report(report)
            self.log_message(f"[bold #38bdf8]Bug {bug.id} ({bug.module}) ditambahkan ke Reporting Bugs.[/bold #38bdf8]")
            self.notify(f"Bug {bug.id} disimpan.")

    def _on_formula_or_log_saved(self, payload: dict | None) -> None:
        if payload is None:
            return
        report = self._load_or_create_report()
        if payload["kind"] == "log":
            la = LogActivityItem(
                user=payload["user"],
                menu=payload["page_menu"],
                sub_menu=payload["val_sub"],
                exp_read=bool(payload["exp_read"]),
                exp_create=bool(payload["exp_create"]),
                exp_delete=bool(payload["exp_delete"]),
                exp_update=bool(payload["exp_update"]),
                tested_read=bool(payload["tested_read"]),
                tested_create=bool(payload["tested_create"]),
                tested_delete=bool(payload["tested_delete"]),
                tested_update=bool(payload["tested_update"]),
            )
            report.log_activities.append(la)
            self._save_report(report)
            self.log_message(f"[bold #38bdf8]Log Activity ({la.user} - {la.menu}) ditambahkan.[/bold #38bdf8]")
            self.notify("Baris Log Activity disimpan.")
        else:
            fc = FormulaCheckItem(
                user=payload["user"],
                page=payload["page_menu"],
                value=payload["val_sub"] or payload["page_menu"],
                widget_type=payload["widget_type"],
                description=payload["description"],
                checked_by_qa=bool(payload["checked_by_qa"]),
                api=payload["api"],
            )
            report.formula_checks.append(fc)
            self._save_report(report)
            self.log_message(f"[bold #38bdf8]Audit Formula ({fc.page} - {fc.value}) ditambahkan.[/bold #38bdf8]")
            self.notify("Baris Audit Formula disimpan.")

    def _on_record_submitted(self, target_url: str, payload: dict | None) -> None:
        if payload is None or not self._ensure_idle_worker():
            return
        module = str(payload.get("module") or "General").strip() or "General"
        title = str(payload.get("title") or "Manual E2E Flow").strip() or "Manual E2E Flow"
        status = str(payload.get("status") or "Auto")
        test_type = str(payload.get("test_type") or "E2E")
        capture_4xx = bool(payload.get("capture_4xx", True))
        role = str(payload.get("role") or "ADMIN")
        platform = str(payload.get("platform") or "LMS")
        finding_at = str(payload.get("finding_at") or "Internal QA")
        self._last_record_config = {
            "module": module,
            "title": title,
            "status": status,
            "test_type": test_type,
            "capture_4xx": capture_4xx,
            "role": role,
            "platform": platform,
            "finding_at": finding_at,
        }
        cmd = [
            sys.executable,
            "-m",
            "src.workers.record_worker",
            "--record",
            target_url,
            "--module",
            module,
            "--title",
            title,
            "--status",
            status,
            "--test-type",
            test_type,
            "--capture-4xx" if capture_4xx else "--no-capture-4xx",
            "--role",
            role,
            "--platform",
            platform,
            "--priority",
            str(payload.get("priority") or "High"),
            "--finding-at",
            finding_at,
        ]
        for flag, key in (
            ("--user-story", "user_story"),
            ("--pre-condition", "pre_condition"),
            ("--expected", "expected"),
            ("--actual", "actual"),
            ("--assignee-dev", "assignee_dev"),
            ("--notes", "notes"),
        ):
            val = str(payload.get(key) or "").strip()
            if val:
                cmd.extend([flag, val])
        self.run_worker_command("Record", cmd)

    def _on_perf_submitted(self, payload: dict | None) -> None:
        if payload is None or not self._ensure_idle_worker():
            return
        vus = str(payload.get("vus") or "10").strip()
        duration = str(payload.get("duration") or "10").strip()
        if not (vus.isdigit() and int(vus) > 0) or not (duration.isdigit() and int(duration) > 0):
            self.focus_log_tab()
            self.log_message("[#38bdf8]VUs dan Duration harus berupa angka positif.[/#38bdf8]")
            self.notify("VUs dan Duration harus berupa angka positif.", severity="error")
            return
        self._last_perf_config = {"vus": vus, "duration": duration}
        self.run_worker_command(
            "Guarded Perf (k6)",
            [
                sys.executable,
                "-m",
                "src.workers.perf_runner",
                "--vus",
                vus,
                "--duration",
                duration,
            ],
        )

    def _on_custom_api_submitted(self, payload: dict | None) -> None:
        if payload is None or not self._ensure_idle_worker():
            return
        base_url = str(payload.get("base_url") or "").strip()
        method = str(payload.get("method") or "GET").strip().upper()
        endpoint = str(payload.get("endpoint") or "").strip()
        expected_status = str(payload.get("expected_status") or "").strip()
        expected_json_key = str(payload.get("expected_json_key") or "").strip()
        headers = str(payload.get("headers") or "").strip()
        body_payload = str(payload.get("payload") or "").strip()
        save_scenario = bool(payload.get("save_scenario"))

        if base_url and not is_valid_http_url(base_url):
            self.focus_log_tab()
            self.log_message(f"[#38bdf8]Base URL tidak valid: {base_url}[/#38bdf8]")
            self.notify("Base URL harus diawali http:// atau https://", severity="error")
            return

        for label_name, raw_json in (("Headers", headers), ("Payload", body_payload)):
            if raw_json:
                try:
                    parsed = json.loads(raw_json)
                    if not isinstance(parsed, dict):
                        raise ValueError("harus berupa JSON object")
                except Exception as exc:
                    self.focus_log_tab()
                    self.log_message(f"[#38bdf8]{label_name} JSON tidak valid: {exc}[/#38bdf8]")
                    self.notify(f"{label_name} harus berupa JSON object valid.", severity="error")
                    return

        cmd = [sys.executable, "-m", "src.workers.custom_api_runner"]
        if base_url:
            cmd.extend(["--url", base_url])
        if endpoint:
            cmd.extend(["--endpoint", endpoint])
            if method in ("GET", "POST"):
                cmd.extend(["--method", method])
            if expected_status:
                if not expected_status.isdigit():
                    self.focus_log_tab()
                    self.log_message(
                        f"[#38bdf8]Expected Status harus berupa angka, diterima: {expected_status}[/#38bdf8]"
                    )
                    self.notify("Expected Status harus berupa angka.", severity="error")
                    return
                cmd.extend(["--expected-status", expected_status])
            if expected_json_key:
                cmd.extend(["--expected-json-key", expected_json_key])
            if headers:
                cmd.extend(["--headers", headers])
            if body_payload:
                cmd.extend(["--payload", body_payload])
            if save_scenario:
                cmd.append("--save-scenario")

        label = "Custom API (Ad-hoc)" if endpoint else "Custom API (JSON)"
        self.run_worker_command(label, cmd)

    def _on_form_auto_submitted(self, payload: dict | None) -> None:
        if payload is None or not self._ensure_idle_worker():
            return
        url = str(payload.get("url") or "").strip()
        mode = str(payload.get("mode") or "ui").strip().lower()
        if not url or not is_valid_http_url(url):
            self.notify("URL target tidak valid.", severity="error")
            return

        path_label = urlparse(url).path or "/"
        if mode == "api":
            method = str(payload.get("method") or "POST").upper()
            body_obj = payload.get("payload") or {}
            expected_status = str(payload.get("expected_status") or "200").strip() or "200"
            expected_json_key = str(payload.get("expected_json_key") or "").strip()
            cmd = [
                sys.executable,
                "-m",
                "src.workers.custom_api_runner",
                "--endpoint",
                url,
                "--method",
                method,
                "--expected-status",
                expected_status,
            ]
            if body_obj:
                cmd.extend(["--payload", json.dumps(body_obj, ensure_ascii=False)])
            if expected_json_key:
                cmd.extend(["--expected-json-key", expected_json_key])
            self.run_worker_command(f"API Auto ({method} {path_label})", cmd)
            return

        fields = payload.get("fields") or []
        cmd = [
            sys.executable,
            "-m",
            "src.workers.form_auto_runner",
            "--url",
            url,
            "--fields-json",
            json.dumps(fields, ensure_ascii=False),
        ]
        if payload.get("expected_url_contains"):
            cmd.extend(["--expected-url-contains", str(payload["expected_url_contains"])])
        if payload.get("expected_text"):
            cmd.extend(["--expected-text", str(payload["expected_text"])])
        if payload.get("headed"):
            cmd.append("--headed")
        if payload.get("save_session"):
            cmd.append("--save-session")
        self.run_worker_command(f"Form Auto ({path_label})", cmd)

    def _on_custom_ui_submitted(self, payload: dict | None) -> None:
        if payload is None or not self._ensure_idle_worker():
            return
        base_url = str(payload.get("base_url") or "").strip()
        path = str(payload.get("path") or "").strip()
        expected_text = str(payload.get("expected_text") or "").strip()
        save_scenario = bool(payload.get("save_scenario"))
        headed = bool(payload.get("headed"))

        if base_url and not is_valid_http_url(base_url):
            self.focus_log_tab()
            self.log_message(f"[#38bdf8]Base URL tidak valid: {base_url}[/#38bdf8]")
            self.notify("Base URL harus diawali http:// atau https://", severity="error")
            return

        cmd = [sys.executable, "-m", "src.workers.custom_ui_runner"]
        if base_url:
            cmd.extend(["--url", base_url])
        if path:
            cmd.extend(["--path", path])
            if expected_text:
                cmd.extend(["--expected-text", expected_text])
            if save_scenario:
                cmd.append("--save-scenario")
        if headed:
            cmd.append("--headed")

        label = "Custom UI (Ad-hoc)" if path else "Custom UI (JSON)"
        self.run_worker_command(label, cmd)

    @work(exclusive=True)
    async def run_worker_pipeline(
        self,
        label: str,
        steps: list[tuple[str, list[str]]],
        on_success: Callable[[], None] | None = None,
    ) -> None:
        self.focus_log_tab()
        self._worker_aborted = False
        self._set_worker_state(True, f"Run: {label}")
        succeeded = True

        try:
            for idx, (step_label, cmd) in enumerate(steps, start=1):
                self._set_worker_state(True, f"{label} ({idx}/{len(steps)})")
                self.log_message(
                    f"[bold #38bdf8]>>> [{idx}/{len(steps)}] {step_label}:[/bold #38bdf8] {' '.join(cmd)}",
                    plain_text=f">>> [{idx}/{len(steps)}] {step_label}: {' '.join(cmd)}",
                )
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                )
                self._active_proc = proc
                assert proc.stdout is not None
                while True:
                    line = await proc.stdout.readline()
                    if not line:
                        break
                    decoded = line.decode("utf-8", errors="replace").rstrip()
                    self.log_message(decoded, plain_text=decoded)

                return_code = await proc.wait()
                if self._worker_aborted:
                    succeeded = False
                    self.log_message(
                        f"[bold #38bdf8]<<< {label} dihentikan oleh user.[/bold #38bdf8]",
                        plain_text=f"<<< {label} dihentikan oleh user.",
                    )
                    self.notify(f"{label} dihentikan.", severity="warning")
                    break
                if return_code != 0:
                    succeeded = False
                    self.log_message(
                        f"[bold #f8fafc]<<< {step_label} gagal (exit code {return_code}). Pipeline dihentikan.[/bold #f8fafc]",
                        plain_text=f"<<< {step_label} gagal (exit code {return_code}). Pipeline dihentikan.",
                    )
                    self.notify(f"{step_label} gagal (exit code {return_code}).", severity="error")
                    break

            if succeeded:
                self.log_message(
                    f"[bold #38bdf8]<<< {label} selesai.[/bold #38bdf8]",
                    plain_text=f"<<< {label} selesai.",
                )
                self.notify(f"{label} selesai.")
        except Exception as exc:
            succeeded = False
            self.log_message(
                f"[bold #f8fafc]Gagal menjalankan {label}: {exc}[/bold #f8fafc]",
                plain_text=f"Gagal menjalankan {label}: {exc}",
            )
            self.notify(f"Error menjalankan {label}: {exc}", severity="error")
        finally:
            self._active_proc = None
            self._worker_aborted = False
            self._set_worker_state(False, "Idle")
            self.refresh_summary_table()

        if succeeded and on_success is not None:
            on_success()

    @work(exclusive=True)
    async def run_worker_command(self, label: str, cmd: list[str]) -> None:
        self.focus_log_tab()
        self._worker_aborted = False
        self._set_worker_state(True, f"Run: {label}")
        self.log_message(
            f"[bold #38bdf8]>>> Menjalankan {label}:[/bold #38bdf8] {' '.join(cmd)}",
            plain_text=f">>> Menjalankan {label}: {' '.join(cmd)}",
        )

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            self._active_proc = proc
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                decoded = line.decode("utf-8", errors="replace").rstrip()
                self.log_message(decoded, plain_text=decoded)

            return_code = await proc.wait()
            if self._worker_aborted:
                self.log_message(
                    f"[bold #38bdf8]<<< {label} dihentikan oleh user.[/bold #38bdf8]",
                    plain_text=f"<<< {label} dihentikan oleh user.",
                )
                self.notify(f"{label} dihentikan.", severity="warning")
            elif return_code == 0:
                self.log_message(
                    f"[bold #38bdf8]<<< {label} selesai (exit code 0).[/bold #38bdf8]",
                    plain_text=f"<<< {label} selesai (exit code 0).",
                )
                self.notify(f"{label} selesai.")
            else:
                self.log_message(
                    f"[bold #f8fafc]<<< {label} gagal (exit code {return_code}).[/bold #f8fafc]",
                    plain_text=f"<<< {label} gagal (exit code {return_code}).",
                )
                self.notify(f"{label} gagal (exit code {return_code}).", severity="error")
        except Exception as exc:
            self.log_message(
                f"[bold #f8fafc]Gagal menjalankan {label}: {exc}[/bold #f8fafc]",
                plain_text=f"Gagal menjalankan {label}: {exc}",
            )
            self.notify(f"Error menjalankan {label}: {exc}", severity="error")
        finally:
            self._active_proc = None
            self._worker_aborted = False
            self._set_worker_state(False, "Idle")
            self.refresh_summary_table()

    def copy_execution_log(self) -> None:
        if not self._log_lines:
            self.notify("Belum ada log untuk disalin.", severity="warning")
            return
        text = "\n".join(self._log_lines)
        copied_os = False
        try:
            if sys.platform.startswith("win"):
                subprocess.run(["clip"], input=text.encode("utf-16le"), check=True)
                copied_os = True
            elif sys.platform == "darwin":
                subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)
                copied_os = True
        except Exception:
            copied_os = False

        try:
            self.copy_to_clipboard(text)
        except Exception:
            if not copied_os:
                self.notify("Gagal menyalin log ke clipboard.", severity="error")
                return
        self.notify(f"Log disalin ke clipboard ({len(self._log_lines)} baris).")

    def export_execution_log(self) -> None:
        if not self._log_lines:
            self.notify("Belum ada log untuk di-export.", severity="warning")
            return
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = LOGS_DIR / f"tui_log_{timestamp}.txt"
        out_path.write_text("\n".join(self._log_lines) + "\n", encoding="utf-8")
        self.log_message(f"[#38bdf8]Log disimpan ke: {out_path.resolve()}[/#38bdf8]")
        self.notify(f"Log diekspor ke {out_path.name}")

    def export_and_open_html_report(self) -> None:
        report = self._read_current_report()
        if report is None:
            self.focus_log_tab()
            self.log_message(
                f"[#38bdf8]File temuan belum tersedia untuk export HTML: {RAW_FINDINGS_PATH}[/#38bdf8]"
            )
            self.notify("Belum ada data temuan untuk Export HTML.", severity="warning")
            return
        try:
            out_path = build_html_report(
                report,
                output_html_path=HTML_REPORT_PATH,
                logs_dir=LOGS_DIR,
            )
            self.log_message(f"[bold #38bdf8]Laporan HTML dibuat:[/bold #38bdf8] {out_path.resolve()}")
            open_path_in_os(out_path)
            self.notify(f"Laporan HTML dibuat & dibuka: {out_path.name}")
        except Exception as exc:
            self.focus_log_tab()
            self.log_message(f"[bold #f8fafc]Gagal membuat/membuka laporan HTML: {exc}[/bold #f8fafc]")
            self.notify(f"Gagal Export HTML: {exc}", severity="error")

    def open_excel_report(self) -> None:
        if not EXCEL_REPORT_PATH.exists():
            self.focus_log_tab()
            self.log_message(f"[#38bdf8]File laporan belum tersedia: {EXCEL_REPORT_PATH}[/#38bdf8]")
            self.notify("Laporan Excel belum tersedia.", severity="warning")
            return
        try:
            open_path_in_os(EXCEL_REPORT_PATH)
            self.log_message(f"[#38bdf8]Membuka Excel: {EXCEL_REPORT_PATH.resolve()}[/#38bdf8]")
        except Exception as exc:
            self.focus_log_tab()
            self.log_message(f"[bold #f8fafc]Gagal membuka Excel: {exc}[/bold #f8fafc]")
            self.notify(f"Gagal membuka Excel: {exc}", severity="error")

    def open_scenario_data_dir(self) -> None:
        SCENARIO_DATA_DIR.mkdir(parents=True, exist_ok=True)
        try:
            open_path_in_os(SCENARIO_DATA_DIR)
            self.log_message(f"[#38bdf8]Membuka folder skenario: {SCENARIO_DATA_DIR.resolve()}[/#38bdf8]")
        except Exception as exc:
            self.focus_log_tab()
            self.log_message(f"[bold #f8fafc]Gagal membuka folder skenario: {exc}[/bold #f8fafc]")
            self.notify(f"Gagal membuka folder skenario: {exc}", severity="error")

    def request_clear_session(self) -> None:
        if not self._ensure_idle_worker():
            return
        if not SESSION_PATH.exists() and not SESSION_STORAGE_PATH.exists():
            self.notify("Session sudah dalam mode Guest.")
            return

        def _on_confirm(confirmed: bool | None) -> None:
            if not confirmed:
                return
            removed = clear_saved_session(SESSION_PATH, SESSION_STORAGE_PATH)
            self.update_kpi_strip(self._read_current_report())
            self.log_message(
                f"[#38bdf8]Session dibersihkan ({removed} file dihapus). Mode kembali ke Guest.[/#38bdf8]"
            )
            self.notify("Session dihapus. Mode sekarang: Guest.")

        self.push_screen(
            ConfirmModal(
                title="Clear Session (Switch to Guest)",
                message="Hapus session.json & session_storage.json agar eksekusi berikutnya berjalan sebagai Guest?",
                confirm_label="Hapus Session",
            ),
            callback=_on_confirm,
        )

    def request_archive_reset(self) -> None:
        if not self._ensure_idle_worker():
            return
        self.push_screen(
            ConfirmModal(
                title="Archive & Reset Findings",
                message="Arsipkan raw_findings.json, laporan Excel, dan semua evidence ke output/archive/ lalu kosongkan state aktif?",
                confirm_label="Archive & Reset",
            ),
            callback=lambda confirmed: self._perform_archive_reset() if confirmed else None,
        )

    def _perform_archive_reset(self) -> None:
        try:
            archive_dir, moved_findings, moved_evidence, moved_excel = archive_findings(
                raw_findings_path=RAW_FINDINGS_PATH,
                evidence_dir=EVIDENCE_DIR,
                archive_root=ARCHIVE_DIR,
                excel_report_path=EXCEL_REPORT_PATH,
            )
        except Exception as exc:
            self.focus_log_tab()
            self.log_message(f"[bold #f8fafc]Gagal mengarsipkan temuan: {exc}[/bold #f8fafc]")
            self.notify(f"Gagal mengarsipkan temuan: {exc}", severity="error")
            return

        self.refresh_summary_table()
        self.focus_log_tab()
        if archive_dir is None:
            self.log_message(
                "[#38bdf8]Tidak ada temuan, laporan Excel, atau evidence aktif untuk diarsipkan.[/#38bdf8]"
            )
            self.notify("Tidak ada data aktif untuk diarsipkan.")
            return

        findings_label = "raw_findings.json" if moved_findings else "tanpa raw_findings.json"
        excel_label = "Manual_Testing_Report.xlsx" if moved_excel else "tanpa Excel"
        self.log_message(
            f"[bold #38bdf8]Arsip selesai:[/bold #38bdf8] {archive_dir} "
            f"({findings_label}, {excel_label}, {moved_evidence} file evidence). State laporan aktif dikosongkan."
        )
        self.notify(f"Arsip selesai: {archive_dir.name}")


def main() -> None:
    app = QATuiApp()
    app.run()


if __name__ == "__main__":
    main()
