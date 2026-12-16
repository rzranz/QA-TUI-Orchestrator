import os
from pathlib import Path
import subprocess
import sys
from typing import Literal

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, Label, Select, Static

from src.models import ReconReport

RAW_FINDINGS_PATH = Path("output/raw_findings.json")

RECORD_STATUS_OPTIONS: list[tuple[str, str]] = [
    ("Pass", "Pass"),
    ("Fail", "Fail"),
    ("Blocked", "Blocked"),
]

API_METHOD_OPTIONS: list[tuple[str, str]] = [
    ("GET", "GET"),
    ("POST", "POST"),
]

AUTO_REGRESSION_MODE_OPTIONS: list[tuple[str, str]] = [
    ("Pending Saja (Skenario baru & AI Draft)", "pending"),
    ("Re-test yang Fail Saja (Verifikasi perbaikan bug)", "failed"),
    ("Jalankan Semua Auto Regression (Pending + Fail + Pass)", "all"),
]

SHARED_MODAL_CSS = """
#modal-dialog {
    width: 74;
    max-width: 92%;
    max-height: 90%;
    height: auto;
    padding: 1 2;
    background: #0f172a;
    border: solid #38bdf8;
}

#modal-title {
    text-style: bold;
    color: #38bdf8;
    margin-bottom: 1;
}

#modal-body {
    height: auto;
    max-height: 28;
}

#modal-message {
    color: #e2e8f0;
    margin-bottom: 1;
}

#modal-actions {
    height: auto;
    margin-top: 1;
}

#modal-actions Button {
    width: 1fr;
    margin-bottom: 0;
    margin-right: 1;
}

#modal-actions Button:last-of-type {
    margin-right: 0;
}

Checkbox {
    background: #0f172a;
    color: #cbd5e1;
    border: none;
    padding: 0;
    margin-bottom: 1;
}
"""


def load_target_url_from_findings(raw_findings_path: Path | None = None) -> str:
    path = raw_findings_path if raw_findings_path is not None else RAW_FINDINGS_PATH
    if not path.exists():
        return ""
    try:
        report = ReconReport.model_validate_json(path.read_text(encoding="utf-8"))
        return (report.target_url or "").strip()
    except Exception:
        return ""


def open_path_in_os(path: Path) -> None:
    resolved = path.resolve()
    if sys.platform.startswith("win"):
        os.startfile(str(resolved))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(resolved)])
    else:
        subprocess.Popen(["xdg-open", str(resolved)])


class ConfirmModal(ModalScreen[bool]):
    DEFAULT_CSS = (
        """
        ConfirmModal {
            align: center middle;
            background: rgba(9, 13, 22, 0.78);
        }
        """
        + SHARED_MODAL_CSS
    )

    BINDINGS = [
        ("escape", "cancel", "Batal"),
    ]

    def __init__(
        self,
        title: str,
        message: str,
        confirm_label: str = "Lanjutkan",
        cancel_label: str = "Batal",
    ) -> None:
        super().__init__()
        self._title = title
        self._message = message
        self._confirm_label = confirm_label
        self._cancel_label = cancel_label

    def compose(self) -> ComposeResult:
        with Vertical(id="modal-dialog"):
            yield Label(self._title, id="modal-title")
            yield Static(self._message, id="modal-message")
            with Horizontal(id="modal-actions"):
                yield Button(self._confirm_label, id="btn-confirm-yes", classes="btn-accent")
                yield Button(self._cancel_label, id="btn-confirm-no")

    def on_mount(self) -> None:
        self.query_one("#btn-confirm-no", Button).focus()

    def action_cancel(self) -> None:
        self.dismiss(False)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(event.button.id == "btn-confirm-yes")


class DomainMismatchModal(ModalScreen[Literal["archive", "continue", "cancel"]]):
    DEFAULT_CSS = (
        """
        DomainMismatchModal {
            align: center middle;
            background: rgba(9, 13, 22, 0.78);
        }
        """
        + SHARED_MODAL_CSS
    )

    BINDINGS = [
        ("escape", "cancel", "Batal"),
    ]

    def __init__(self, current_url: str, new_url: str) -> None:
        super().__init__()
        self._current_url = current_url
        self._new_url = new_url

    def compose(self) -> ComposeResult:
        msg = (
            f"Laporan aktif saat ini berasal dari target berbeda:\n"
            f"• Target aktif : {self._current_url}\n"
            f"• Target baru  : {self._new_url}\n\n"
            f"Pilih 'Archive & Lanjut' agar temuan project lama tidak tercampur."
        )
        with Vertical(id="modal-dialog"):
            yield Label("Peringatan Perbedaan Domain Target", id="modal-title")
            yield Static(msg, id="modal-message")
            with Horizontal(id="modal-actions"):
                yield Button("Archive & Lanjut", id="btn-domain-archive", classes="btn-accent")
                yield Button("Lanjut Tanpa Reset", id="btn-domain-continue")
                yield Button("Batal", id="btn-domain-cancel")

    def on_mount(self) -> None:
        self.query_one("#btn-domain-archive", Button).focus()

    def action_cancel(self) -> None:
        self.dismiss("cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "btn-domain-archive":
            self.dismiss("archive")
        elif event.button.id == "btn-domain-continue":
            self.dismiss("continue")
        else:
            self.dismiss("cancel")


class FindingDetailModal(ModalScreen[None]):
    DEFAULT_CSS = (
        """
        FindingDetailModal {
            align: center middle;
            background: rgba(9, 13, 22, 0.78);
        }

        #detail-scroll {
            height: auto;
            max-height: 24;
            padding: 1;
            background: #090d16;
            border: solid #1e293b;
            margin-bottom: 1;
        }

        #detail-content {
            color: #e2e8f0;
        }
        """
        + SHARED_MODAL_CSS
    )

    BINDINGS = [
        ("escape", "close", "Tutup"),
    ]

    def __init__(
        self,
        title: str,
        detail_text: str,
        evidence_path: Path | None = None,
    ) -> None:
        super().__init__()
        self._title = title
        self._detail_text = detail_text
        self._evidence_path = evidence_path

    def compose(self) -> ComposeResult:
        has_evidence = self._evidence_path is not None and self._evidence_path.exists()
        with Vertical(id="modal-dialog"):
            yield Label(self._title, id="modal-title")
            with VerticalScroll(id="detail-scroll"):
                yield Static(self._detail_text, id="detail-content")
            with Horizontal(id="modal-actions"):
                if has_evidence:
                    yield Button("Buka Evidence", id="btn-detail-evidence", classes="btn-accent")
                yield Button("Tutup", id="btn-detail-close")

    def on_mount(self) -> None:
        self.query_one("#btn-detail-close", Button).focus()

    def action_close(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "btn-detail-evidence" and self._evidence_path is not None:
            try:
                open_path_in_os(self._evidence_path)
                self.app.notify(f"Membuka evidence: {self._evidence_path.name}")
            except Exception as exc:
                self.app.notify(f"Gagal membuka evidence: {exc}", severity="error")
            return
        self.dismiss(None)


class RecordScenarioModal(ModalScreen[dict | None]):
    DEFAULT_CSS = (
        """
        RecordScenarioModal {
            align: center middle;
            background: rgba(9, 13, 22, 0.78);
        }
        """
        + SHARED_MODAL_CSS
    )

    BINDINGS = [
        ("escape", "cancel", "Batal"),
    ]

    def __init__(
        self,
        default_module: str = "General",
        default_title: str = "Manual Flow",
        default_status: str = "Pass",
    ) -> None:
        super().__init__()
        self._default_module = default_module
        self._default_title = default_title
        self._default_status = default_status if default_status in ("Pass", "Fail", "Blocked") else "Pass"

    def compose(self) -> ComposeResult:
        with Vertical(id="modal-dialog"):
            yield Label("Record Manual Flow", id="modal-title")
            yield Label("Module", classes="field-label")
            yield Input(value=self._default_module, placeholder="General", id="modal-record-module")
            yield Label("Test Title", classes="field-label")
            yield Input(value=self._default_title, placeholder="Manual Flow", id="modal-record-title")
            yield Label("Status", classes="field-label")
            yield Select(
                RECORD_STATUS_OPTIONS,
                value=self._default_status,
                allow_blank=False,
                id="modal-record-status",
            )
            with Horizontal(id="modal-actions"):
                yield Button("Run", id="btn-record-run", classes="btn-accent")
                yield Button("Cancel", id="btn-record-cancel")

    def on_mount(self) -> None:
        self.query_one("#modal-record-title", Input).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def _submit(self) -> None:
        module = self.query_one("#modal-record-module", Input).value.strip() or "General"
        title = self.query_one("#modal-record-title", Input).value.strip() or "Manual Flow"
        status_val = self.query_one("#modal-record-status", Select).value
        status = str(status_val) if status_val in ("Pass", "Fail", "Blocked") else "Pass"
        self.dismiss({"module": module, "title": title, "status": status})

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "btn-record-run":
            self._submit()
        else:
            self.dismiss(None)


class PerfConfigModal(ModalScreen[dict | None]):
    DEFAULT_CSS = (
        """
        PerfConfigModal {
            align: center middle;
            background: rgba(9, 13, 22, 0.78);
        }
        """
        + SHARED_MODAL_CSS
    )

    BINDINGS = [
        ("escape", "cancel", "Batal"),
    ]

    def __init__(self, default_vus: str = "10", default_duration: str = "10") -> None:
        super().__init__()
        self._default_vus = default_vus
        self._default_duration = default_duration

    def compose(self) -> ComposeResult:
        with Vertical(id="modal-dialog"):
            yield Label("Guarded Performance Test (k6)", id="modal-title")
            yield Label("Virtual Users (VUs)", classes="field-label")
            yield Input(value=self._default_vus, placeholder="10", id="modal-perf-vus")
            yield Label("Duration (detik)", classes="field-label")
            yield Input(value=self._default_duration, placeholder="10", id="modal-perf-duration")
            with Horizontal(id="modal-actions"):
                yield Button("Run", id="btn-perf-run", classes="btn-accent")
                yield Button("Cancel", id="btn-perf-cancel")

    def on_mount(self) -> None:
        self.query_one("#modal-perf-vus", Input).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def _submit(self) -> None:
        vus = self.query_one("#modal-perf-vus", Input).value.strip() or "10"
        duration = self.query_one("#modal-perf-duration", Input).value.strip() or "10"
        self.dismiss({"vus": vus, "duration": duration})

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "btn-perf-run":
            self._submit()
        else:
            self.dismiss(None)


class AutoRegressionModal(ModalScreen[str | None]):
    DEFAULT_CSS = (
        """
        AutoRegressionModal {
            align: center middle;
            background: rgba(9, 13, 22, 0.78);
        }
        """
        + SHARED_MODAL_CSS
    )

    BINDINGS = [
        ("escape", "cancel", "Batal"),
    ]

    def __init__(self, default_mode: str = "pending") -> None:
        super().__init__()
        self._default_mode = default_mode if default_mode in ("pending", "failed", "all") else "pending"

    def compose(self) -> ComposeResult:
        with Vertical(id="modal-dialog"):
            yield Label("Auto Regression (pytest + Playwright)", id="modal-title")
            yield Static(
                "Pilih cakupan Test Case yang akan dijalankan otomatis. Skenario Form Positive tetap dilewati demi keamanan read-only.",
                id="modal-message",
            )
            yield Label("Mode Eksekusi", classes="field-label")
            yield Select(
                AUTO_REGRESSION_MODE_OPTIONS,
                value=self._default_mode,
                allow_blank=False,
                id="modal-regression-mode",
            )
            with Horizontal(id="modal-actions"):
                yield Button("Run", id="btn-regression-run", classes="btn-accent")
                yield Button("Cancel", id="btn-regression-cancel")

    def on_mount(self) -> None:
        self.query_one("#btn-regression-run", Button).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "btn-regression-run":
            val = self.query_one("#modal-regression-mode", Select).value
            self.dismiss(str(val) if val in ("pending", "failed", "all") else "pending")
        else:
            self.dismiss(None)


class CustomScenarioModal(ModalScreen[dict | None]):
    DEFAULT_CSS = (
        """
        CustomScenarioModal {
            align: center middle;
            background: rgba(9, 13, 22, 0.78);
        }
        """
        + SHARED_MODAL_CSS
    )

    BINDINGS = [
        ("escape", "cancel", "Cancel"),
    ]

    def __init__(self, mode: Literal["api", "ui"], default_url: str = "") -> None:
        super().__init__()
        self.mode = mode
        self._initial_url = load_target_url_from_findings() or default_url.strip()

    def compose(self) -> ComposeResult:
        title = "Custom API Scenario" if self.mode == "api" else "Custom UI Scenario"
        with Vertical(id="modal-dialog"):
            yield Label(title, id="modal-title")
            with VerticalScroll(id="modal-body"):
                yield Label("Base URL", classes="field-label")
                yield Input(
                    value=self._initial_url,
                    placeholder="https://example.com",
                    id="modal-base-url",
                )
                if self.mode == "api":
                    yield Label("HTTP Method", classes="field-label")
                    yield Select(
                        API_METHOD_OPTIONS,
                        value="GET",
                        allow_blank=False,
                        id="modal-method",
                    )
                    yield Label("Endpoint", classes="field-label")
                    yield Input(
                        placeholder="/api/health — kosongkan untuk jalankan semua di api_scenarios.json",
                        id="modal-endpoint",
                    )
                    yield Label("Expected Status", classes="field-label")
                    yield Input(
                        placeholder="200",
                        id="modal-expected-status",
                    )
                    yield Label("Expected JSON Key (Opsional)", classes="field-label")
                    yield Input(
                        placeholder="Contoh: data.id atau status",
                        id="modal-expected-json-key",
                    )
                    yield Label("Headers JSON (Opsional)", classes="field-label")
                    yield Input(
                        placeholder='{"Accept": "application/json"}',
                        id="modal-headers",
                    )
                    yield Label("Payload JSON untuk POST (Opsional)", classes="field-label")
                    yield Input(
                        placeholder='{"key": "value"}',
                        id="modal-payload",
                    )
                    yield Checkbox(
                        "Simpan ke tests/data/api_scenarios.json (jika endpoint diisi)",
                        value=False,
                        id="modal-save-scenario",
                    )
                else:
                    yield Label("Path", classes="field-label")
                    yield Input(
                        placeholder="/ — kosongkan untuk jalankan semua di ui_scenarios.json",
                        id="modal-path",
                    )
                    yield Label("Expected Text (Opsional)", classes="field-label")
                    yield Input(
                        placeholder="Teks yang diharapkan muncul (kosongkan = cek load tanpa error)",
                        id="modal-expected-text",
                    )
                    yield Checkbox(
                        "Simpan ke tests/data/ui_scenarios.json (jika path diisi)",
                        value=False,
                        id="modal-save-scenario",
                    )
            with Horizontal(id="modal-actions"):
                yield Button("Run", id="btn-modal-run", classes="btn-accent")
                yield Button("Cancel", id="btn-modal-cancel")

    def on_mount(self) -> None:
        focus_id = "#modal-endpoint" if self.mode == "api" else "#modal-path"
        if not self._initial_url:
            focus_id = "#modal-base-url"
        self.query_one(focus_id, Input).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def _submit(self) -> None:
        base_url = self.query_one("#modal-base-url", Input).value.strip()
        save_scenario = self.query_one("#modal-save-scenario", Checkbox).value
        if self.mode == "api":
            method_val = self.query_one("#modal-method", Select).value
            method = str(method_val) if method_val in ("GET", "POST") else "GET"
            endpoint = self.query_one("#modal-endpoint", Input).value.strip()
            expected_status = self.query_one("#modal-expected-status", Input).value.strip() or "200"
            expected_json_key = self.query_one("#modal-expected-json-key", Input).value.strip()
            headers = self.query_one("#modal-headers", Input).value.strip()
            payload = self.query_one("#modal-payload", Input).value.strip()
            self.dismiss(
                {
                    "base_url": base_url,
                    "method": method,
                    "endpoint": endpoint,
                    "expected_status": expected_status,
                    "expected_json_key": expected_json_key,
                    "headers": headers,
                    "payload": payload,
                    "save_scenario": save_scenario,
                }
            )
        else:
            path = self.query_one("#modal-path", Input).value.strip()
            expected_text = self.query_one("#modal-expected-text", Input).value.strip()
            self.dismiss(
                {
                    "base_url": base_url,
                    "path": path,
                    "expected_text": expected_text,
                    "save_scenario": save_scenario,
                }
            )

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "btn-modal-run":
            self._submit()
        elif event.button.id == "btn-modal-cancel":
            self.dismiss(None)
