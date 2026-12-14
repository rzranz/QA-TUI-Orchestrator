import asyncio
from datetime import datetime
import os
from pathlib import Path
import shutil
import subprocess
import sys

from textual import events, work
from textual.app import App, ComposeResult
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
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

from src.models import ReconReport

RAW_FINDINGS_PATH = Path("output/raw_findings.json")
EXCEL_REPORT_PATH = Path("output/Manual_Testing_Report.xlsx")
SESSION_PATH = Path("output/session.json")
SESSION_STORAGE_PATH = Path("output/session_storage.json")
EVIDENCE_DIR = Path("output/evidence")
ARCHIVE_DIR = Path("output/archive")
SCENARIO_DATA_DIR = Path("tests/data")
COMPACT_BREAKPOINT = 110
RECORD_STATUS_OPTIONS: list[tuple[str, str]] = [
    ("Pass", "Pass"),
    ("Fail", "Fail"),
    ("Blocked", "Blocked"),
]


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


class QATuiApp(App):
    TITLE = "QA tools"
    SUB_TITLE = "Recon • Record • AI Synthesis • Excel Report"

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
    """

    BINDINGS = [
        ("q", "quit", "Keluar"),
        ("r", "refresh_summary", "Refresh Ringkasan"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._worker_status = "Idle"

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
                yield Label("Record Module", classes="field-label")
                yield Input(value="General", placeholder="Module", id="record-module")
                yield Label("Record Title", classes="field-label")
                yield Input(value="Manual Flow", placeholder="Test Title", id="record-title")
                yield Label("Record Status", classes="field-label")
                yield Select(
                    RECORD_STATUS_OPTIONS,
                    value="Pass",
                    allow_blank=False,
                    id="record-status",
                )
                yield Label("Perf VUs", classes="field-label")
                yield Input(value="10", placeholder="10", id="perf-vus")
                yield Label("Perf Duration (s)", classes="field-label")
                yield Input(value="10", placeholder="10", id="perf-duration")

                yield Label("Aksi Orkestrasi", classes="section-title")
                yield Button("1. Auth (Login Manual)", id="btn-auth")
                yield Button("2. Recon (Read-Only Crawl)", id="btn-recon")
                yield Button("3. Record (Rekam Aksi)", id="btn-record")
                yield Button("4. Export Excel Direct", id="btn-export-excel")
                yield Button("5. AI Synthesis + Excel", id="btn-ai-excel", classes="btn-accent")
                yield Button("6. Buka Laporan Excel", id="btn-open-excel")
                yield Button("7. Run Auto Regression (pytest)", id="btn-auto-regression")
                yield Button("8. Run Guarded Perf (k6)", id="btn-perf-k6")
                yield Button("9. Archive & Reset Findings", id="btn-archive-reset")
                yield Button("10. Run Custom API (JSON)", id="btn-custom-api")
                yield Button("11. Run Custom UI (JSON)", id="btn-custom-ui")
                yield Button("12. Open Scenario Data (JSON)", id="btn-open-scenario-data")

            with Vertical(id="right-panel"):
                with TabbedContent(id="right-tabs"):
                    with TabPane("Ringkasan Temuan & Test Cases", id="tab-findings"):
                        yield DataTable(id="findings-table", zebra_stripes=True)
                    with TabPane("Live Execution Log", id="tab-logs"):
                        yield RichLog(id="process-log", highlight=True, markup=True)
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

    def load_initial_target(self) -> None:
        if not RAW_FINDINGS_PATH.exists():
            return
        try:
            report = ReconReport.model_validate_json(RAW_FINDINGS_PATH.read_text(encoding="utf-8"))
            url_input = self.query_one("#target-url", Input)
            if report.target_url and not url_input.value:
                url_input.value = report.target_url
        except Exception:
            pass

    def update_kpi_strip(self, report: ReconReport | None) -> None:
        session_active = SESSION_PATH.exists() or SESSION_STORAGE_PATH.exists()
        self.query_one("#kpi-session", Static).update("Auth" if session_active else "Guest")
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

    def refresh_summary_table(self) -> None:
        table = self.query_one("#findings-table", DataTable)
        table.clear()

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

        table.add_row(
            "Summary",
            report.target_url,
            f"Pages: {len(report.pages)} | TC: {len(report.test_cases)} | Bugs: {len(report.bugs)}",
            report.last_updated or "-",
            "Loaded",
        )

        for page in report.pages:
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
            table.add_row("Page", page.url, err_detail, page.auth_mode, status)

        for tc in report.test_cases:
            table.add_row("TestCase", f"{tc.id} - {tc.module}", tc.title, tc.source, tc.status)

        for bug in report.bugs:
            table.add_row(
                "Bug",
                f"{bug.id} - {bug.module}",
                bug.title,
                f"{bug.source} / {bug.auth_mode}",
                bug.severity,
            )

        if report.performance is not None:
            perf = report.performance
            table.add_row(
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

    def get_target_url(self) -> str:
        return self.query_one("#target-url", Input).value.strip()

    def get_max_depth(self) -> str:
        raw = self.query_one("#max-depth", Input).value.strip()
        return raw if raw.isdigit() else "2"

    def get_record_status(self) -> str:
        value = self.query_one("#record-status", Select).value
        return str(value) if value in ("Pass", "Fail", "Blocked") else "Pass"

    def get_perf_vus(self) -> str:
        raw = self.query_one("#perf-vus", Input).value.strip()
        return raw if raw.isdigit() and int(raw) > 0 else "10"

    def get_perf_duration(self) -> str:
        raw = self.query_one("#perf-duration", Input).value.strip()
        return raw if raw.isdigit() and int(raw) > 0 else "10"

    def focus_log_tab(self) -> None:
        self.query_one("#right-tabs", TabbedContent).active = "tab-logs"

    def log_message(self, message: str) -> None:
        self.query_one("#process-log", RichLog).write(message)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        target_url = self.get_target_url()

        if button_id == "btn-auth":
            if not target_url:
                self.focus_log_tab()
                self.log_message("[#38bdf8]Target URL wajib diisi sebelum menjalankan Auth.[/#38bdf8]")
                return
            self.run_worker_command(
                "Auth",
                [sys.executable, "-m", "src.workers.recon_worker", "--auth", target_url],
            )
        elif button_id == "btn-recon":
            if not target_url:
                self.focus_log_tab()
                self.log_message("[#38bdf8]Target URL wajib diisi sebelum menjalankan Recon.[/#38bdf8]")
                return
            self.run_worker_command(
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
            )
        elif button_id == "btn-record":
            if not target_url:
                self.focus_log_tab()
                self.log_message("[#38bdf8]Target URL wajib diisi sebelum menjalankan Record.[/#38bdf8]")
                return
            module = self.query_one("#record-module", Input).value.strip() or "General"
            title = self.query_one("#record-title", Input).value.strip() or "Manual Flow"
            status = self.get_record_status()
            self.run_worker_command(
                "Record",
                [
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
                ],
            )
        elif button_id == "btn-export-excel":
            if not RAW_FINDINGS_PATH.exists():
                self.focus_log_tab()
                self.log_message(
                    f"[#38bdf8]File temuan belum tersedia untuk export: {RAW_FINDINGS_PATH}[/#38bdf8]"
                )
                return
            self.run_worker_command(
                "Export Excel",
                [sys.executable, "-m", "src.reporting.report_builder"],
            )
        elif button_id == "btn-ai-excel":
            self.run_worker_command(
                "AI + Excel",
                [sys.executable, "-m", "src.ai.ai_synthesizer"],
            )
        elif button_id == "btn-open-excel":
            self.open_excel_report()
        elif button_id == "btn-auto-regression":
            if not RAW_FINDINGS_PATH.exists():
                self.focus_log_tab()
                self.log_message(
                    f"[#38bdf8]File temuan belum tersedia untuk Auto Regression: {RAW_FINDINGS_PATH}[/#38bdf8]"
                )
                return
            self.run_worker_command(
                "Auto Regression",
                [sys.executable, "-m", "src.workers.auto_runner"],
            )
        elif button_id == "btn-perf-k6":
            if not RAW_FINDINGS_PATH.exists():
                self.focus_log_tab()
                self.log_message(
                    f"[#38bdf8]File temuan belum tersedia untuk Guarded Perf (k6): {RAW_FINDINGS_PATH}[/#38bdf8]"
                )
                return
            self.run_worker_command(
                "Guarded Perf (k6)",
                [
                    sys.executable,
                    "-m",
                    "src.workers.perf_runner",
                    "--vus",
                    self.get_perf_vus(),
                    "--duration",
                    self.get_perf_duration(),
                ],
            )
        elif button_id == "btn-archive-reset":
            self.archive_and_reset_findings()
        elif button_id == "btn-custom-api":
            self.run_worker_command(
                "Custom API (JSON)",
                [sys.executable, "-m", "src.workers.custom_api_runner"],
            )
        elif button_id == "btn-custom-ui":
            self.run_worker_command(
                "Custom UI (JSON)",
                [sys.executable, "-m", "src.workers.custom_ui_runner"],
            )
        elif button_id == "btn-open-scenario-data":
            self.open_scenario_data_dir()

    @work(exclusive=True)
    async def run_worker_command(self, label: str, cmd: list[str]) -> None:
        self.focus_log_tab()
        self._worker_status = f"Run: {label}"
        self.query_one("#kpi-worker", Static).update(self._worker_status)
        log = self.query_one("#process-log", RichLog)
        log.write(f"[bold #38bdf8]>>> Menjalankan {label}:[/bold #38bdf8] {' '.join(cmd)}")

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                log.write(line.decode("utf-8", errors="replace").rstrip())

            return_code = await proc.wait()
            if return_code == 0:
                log.write(f"[bold #38bdf8]<<< {label} selesai (exit code 0).[/bold #38bdf8]")
            else:
                log.write(f"[bold #f8fafc]<<< {label} gagal (exit code {return_code}).[/bold #f8fafc]")
        except Exception as exc:
            log.write(f"[bold #f8fafc]Gagal menjalankan {label}: {exc}[/bold #f8fafc]")
        finally:
            self._worker_status = "Idle"
            self.refresh_summary_table()

    def open_excel_report(self) -> None:
        if not EXCEL_REPORT_PATH.exists():
            self.focus_log_tab()
            self.log_message(f"[#38bdf8]File laporan belum tersedia: {EXCEL_REPORT_PATH}[/#38bdf8]")
            return

        resolved = EXCEL_REPORT_PATH.resolve()
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(resolved))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(resolved)])
            else:
                subprocess.Popen(["xdg-open", str(resolved)])
            self.log_message(f"[#38bdf8]Membuka Excel: {resolved}[/#38bdf8]")
        except Exception as exc:
            self.focus_log_tab()
            self.log_message(f"[bold #f8fafc]Gagal membuka Excel: {exc}[/bold #f8fafc]")

    def open_scenario_data_dir(self) -> None:
        SCENARIO_DATA_DIR.mkdir(parents=True, exist_ok=True)
        resolved = SCENARIO_DATA_DIR.resolve()
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(resolved))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(resolved)])
            else:
                subprocess.Popen(["xdg-open", str(resolved)])
            self.log_message(f"[#38bdf8]Membuka folder skenario: {resolved}[/#38bdf8]")
        except Exception as exc:
            self.focus_log_tab()
            self.log_message(f"[bold #f8fafc]Gagal membuka folder skenario: {exc}[/bold #f8fafc]")

    def archive_and_reset_findings(self) -> None:
        if self._worker_status != "Idle":
            self.focus_log_tab()
            self.log_message(
                "[#38bdf8]Tunggu worker selesai sebelum menjalankan Archive & Reset Findings.[/#38bdf8]"
            )
            return

        try:
            archive_dir, moved_findings, moved_evidence, moved_excel = archive_findings()
        except Exception as exc:
            self.focus_log_tab()
            self.log_message(f"[bold #f8fafc]Gagal mengarsipkan temuan: {exc}[/bold #f8fafc]")
            return

        self.refresh_summary_table()
        self.focus_log_tab()
        if archive_dir is None:
            self.log_message("[#38bdf8]Tidak ada temuan, laporan Excel, atau evidence aktif untuk diarsipkan.[/#38bdf8]")
            return

        findings_label = "raw_findings.json" if moved_findings else "tanpa raw_findings.json"
        excel_label = "Manual_Testing_Report.xlsx" if moved_excel else "tanpa Excel"
        self.log_message(
            f"[bold #38bdf8]Arsip selesai:[/bold #38bdf8] {archive_dir} "
            f"({findings_label}, {excel_label}, {moved_evidence} file evidence). State laporan aktif dikosongkan."
        )


def main() -> None:
    app = QATuiApp()
    app.run()


if __name__ == "__main__":
    main()
