import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Literal
from urllib.parse import urlparse

from textual import work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, Label, Select, Static

from src.models import (
    BUG_ENVS,
    BUG_FINDING_AT,
    BUG_PLATFORMS,
    BUG_PRIORITIES,
    BUG_STATUSES,
    BUG_UP_WAVES,
    BUG_USER_ROLES,
    FORMULA_ROLES,
    FORMULA_TYPES,
    PageFinding,
    ProjectMetadata,
    ReconReport,
    SIT_ROLES,
)

RAW_FINDINGS_PATH = Path("output/raw_findings.json")

RECORD_STATUS_OPTIONS: list[tuple[str, str]] = [
    ("Auto (Otomatis Fail jika ada error)", "Auto"),
    ("Pass", "Pass"),
    ("Fail", "Fail"),
    ("Blocked", "Blocked"),
]

RECORD_TEST_TYPE_OPTIONS: list[tuple[str, str]] = [
    ("E2E (Alur Lintas Halaman)", "E2E"),
    ("Positive (Happy Path)", "Positive"),
    ("Negative (Uji Error / Validasi)", "Negative"),
]

API_METHOD_OPTIONS: list[tuple[str, str]] = [
    ("GET", "GET"),
    ("POST", "POST"),
    ("PUT", "PUT"),
    ("PATCH", "PATCH"),
    ("DELETE", "DELETE"),
]

INSPECT_MODE_OPTIONS: list[tuple[str, str]] = [
    ("Auto (UI Form / API)", "auto"),
    ("Web UI Form (Playwright)", "ui"),
    ("API Endpoint (OpenAPI / Probe)", "api"),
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


class ActionHubModal(ModalScreen[str | None]):
    DEFAULT_CSS = (
        """
        ActionHubModal {
            align: center middle;
            background: rgba(9, 13, 22, 0.78);
        }

        #hub-actions {
            height: auto;
            max-height: 24;
            margin-bottom: 1;
        }

        #hub-actions Button {
            width: 100%;
            margin-bottom: 1;
        }

        #hub-actions Button:last-of-type {
            margin-bottom: 0;
        }
        """
        + SHARED_MODAL_CSS
    )

    BINDINGS = [
        ("escape", "cancel", "Tutup"),
    ]

    def __init__(
        self,
        title: str,
        subtitle: str,
        actions: list[tuple[str, str, str]],
    ) -> None:
        super().__init__()
        self._title = title
        self._subtitle = subtitle
        self._actions = actions
        self._id_map: dict[str, str] = {}

    def compose(self) -> ComposeResult:
        with Vertical(id="modal-dialog"):
            yield Label(self._title, id="modal-title")
            if self._subtitle:
                yield Static(self._subtitle, id="modal-message")
            with VerticalScroll(id="hub-actions"):
                for action_id, label, variant in self._actions:
                    btn_id = f"hub-{action_id}"
                    self._id_map[btn_id] = action_id
                    classes = (
                        "btn-accent"
                        if variant == "accent"
                        else ("btn-danger" if variant == "danger" else "")
                    )
                    yield Button(label, id=btn_id, classes=classes)
            with Horizontal(id="modal-actions"):
                yield Button("Tutup (ESC)", id="btn-hub-close")

    def on_mount(self) -> None:
        if self._actions:
            first_id = f"hub-{self._actions[0][0]}"
            self.query_one(f"#{first_id}", Button).focus()
        else:
            self.query_one("#btn-hub-close", Button).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        btn_id = event.button.id or ""
        if btn_id in self._id_map:
            self.dismiss(self._id_map[btn_id])
            return
        self.dismiss(None)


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
        copy_markdown_text: str | None = None,
    ) -> None:
        super().__init__()
        self._title = title
        self._detail_text = detail_text
        self._evidence_path = evidence_path
        self._copy_markdown_text = copy_markdown_text

    def compose(self) -> ComposeResult:
        has_evidence = self._evidence_path is not None and self._evidence_path.exists()
        with Vertical(id="modal-dialog"):
            yield Label(self._title, id="modal-title")
            with VerticalScroll(id="detail-scroll"):
                yield Static(self._detail_text, id="detail-content")
            with Horizontal(id="modal-actions"):
                if self._copy_markdown_text:
                    yield Button("Copy Issue (MD)", id="btn-detail-copy-md", classes="btn-accent")
                if has_evidence:
                    yield Button("Buka Evidence", id="btn-detail-evidence", classes="btn-accent")
                yield Button("Tutup", id="btn-detail-close")

    def on_mount(self) -> None:
        self.query_one("#btn-detail-close", Button).focus()

    def action_close(self) -> None:
        self.dismiss(None)

    def _copy_text(self, text: str) -> bool:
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
            self.app.copy_to_clipboard(text)
            return True
        except Exception:
            return copied_os

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "btn-detail-copy-md" and self._copy_markdown_text:
            if self._copy_text(self._copy_markdown_text):
                self.app.notify("Issue Markdown disalin ke clipboard.")
            else:
                self.app.notify("Gagal menyalin Issue Markdown.", severity="error")
            return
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
        default_status: str = "Auto",
        default_role: str = "ADMIN",
        default_platform: str = "LMS",
        default_finding_at: str = "Internal QA",
        default_test_type: str = "E2E",
        default_capture_4xx: bool = True,
    ) -> None:
        super().__init__()
        self._default_module = default_module
        self._default_title = default_title
        self._default_status = (
            default_status if default_status in ("Auto", "Pass", "Fail", "Blocked") else "Auto"
        )
        self._default_role = default_role if default_role in SIT_ROLES else "ADMIN"
        self._default_platform = default_platform if default_platform in BUG_PLATFORMS else "LMS"
        self._default_finding_at = default_finding_at if default_finding_at in BUG_FINDING_AT else "Internal QA"
        self._default_test_type = default_test_type if default_test_type in ("E2E", "Positive", "Negative") else "E2E"
        self._default_capture_4xx = bool(default_capture_4xx)

    def compose(self) -> ComposeResult:
        with Vertical(id="modal-dialog"):
            yield Label("Record Manual E2E (Console, Response & Error Evidence)", id="modal-title")
            with VerticalScroll(id="modal-body"):
                yield Label("Tipe Pengujian", classes="field-label")
                yield Select(
                    RECORD_TEST_TYPE_OPTIONS,
                    value=self._default_test_type,
                    allow_blank=False,
                    id="modal-record-type",
                )
                yield Checkbox(
                    "Tangkap Error HTTP 4xx + Response Body (otomatis screenshot di halaman error)",
                    value=self._default_capture_4xx,
                    id="modal-record-capture-4xx",
                )
                yield Label("Status Eksekusi", classes="field-label")
                yield Select(
                    RECORD_STATUS_OPTIONS,
                    value=self._default_status,
                    allow_blank=False,
                    id="modal-record-status",
                )
                yield Label("Role (SIT / UAT)", classes="field-label")
                yield Select(
                    [(r, r) for r in SIT_ROLES],
                    value=self._default_role,
                    allow_blank=False,
                    id="modal-record-role",
                )
                yield Label("User Story (mis. CN-001- As a Trainer, I want to ...)", classes="field-label")
                yield Input(placeholder="Opsional — otomatis dibuat jika kosong", id="modal-record-story")
                yield Label("Feature / Module", classes="field-label")
                yield Input(value=self._default_module, placeholder="Nudging", id="modal-record-module")
                yield Label("Acceptance Criteria / Test Title", classes="field-label")
                yield Input(value=self._default_title, placeholder="1. See and hide count home nudging", id="modal-record-title")
                yield Label("Pre Conditions (Kondisi awal sebelum step)", classes="field-label")
                yield Input(placeholder="Sebagai Trainer, saya sudah membuat program...", id="modal-record-pre")
                yield Label("Expected Result (Hasil yang diharapkan)", classes="field-label")
                yield Input(placeholder="1. User dapat melihat ... (kosongkan = auto template)", id="modal-record-expected")
                yield Label("Actual Result / Catatan Penjelasan", classes="field-label")
                yield Input(placeholder="Kosongkan = otomatis ringkas error atau As Expected", id="modal-record-actual")
                yield Label("Platform", classes="field-label")
                yield Select(
                    [(p, p) for p in BUG_PLATFORMS],
                    value=self._default_platform,
                    allow_blank=False,
                    id="modal-record-platform",
                )
                yield Label("Priority (jika Fail / Bug)", classes="field-label")
                yield Select(
                    [(p, p) for p in BUG_PRIORITIES],
                    value="High",
                    allow_blank=False,
                    id="modal-record-priority",
                )
                yield Label("Finding At (Fase Temuan)", classes="field-label")
                yield Select(
                    [(f, f) for f in BUG_FINDING_AT],
                    value=self._default_finding_at,
                    allow_blank=False,
                    id="modal-record-finding-at",
                )
                yield Label("Assignee Dev (mis. FE Syahidul Akbar)", classes="field-label")
                yield Input(placeholder="Opsional: FE / BE / Mobile <Nama>", id="modal-record-assignee")
                yield Label("Notes Tambahan", classes="field-label")
                yield Input(placeholder="Catatan diskusi QA-Dev (opsional)", id="modal-record-notes")
            with Horizontal(id="modal-actions"):
                yield Button("Run Record", id="btn-record-run", classes="btn-accent")
                yield Button("Cancel", id="btn-record-cancel")

    def on_mount(self) -> None:
        self.query_one("#modal-record-title", Input).focus()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "modal-record-type":
            cb = self.query_one("#modal-record-capture-4xx", Checkbox)
            cb.value = str(event.value) != "Negative"

    def action_cancel(self) -> None:
        self.dismiss(None)

    def _submit(self) -> None:
        role = str(self.query_one("#modal-record-role", Select).value or "ADMIN")
        user_story = self.query_one("#modal-record-story", Input).value.strip()
        module = self.query_one("#modal-record-module", Input).value.strip() or "General"
        title = self.query_one("#modal-record-title", Input).value.strip() or "Manual Flow"
        pre_condition = self.query_one("#modal-record-pre", Input).value.strip()
        expected = self.query_one("#modal-record-expected", Input).value.strip()
        actual = self.query_one("#modal-record-actual", Input).value.strip()
        status_val = self.query_one("#modal-record-status", Select).value
        status = str(status_val) if status_val in ("Auto", "Pass", "Fail", "Blocked") else "Auto"
        test_type_val = self.query_one("#modal-record-type", Select).value
        test_type = str(test_type_val) if test_type_val in ("E2E", "Positive", "Negative") else "E2E"
        capture_4xx = self.query_one("#modal-record-capture-4xx", Checkbox).value
        platform = str(self.query_one("#modal-record-platform", Select).value or "LMS")
        priority = str(self.query_one("#modal-record-priority", Select).value or "High")
        finding_at = str(self.query_one("#modal-record-finding-at", Select).value or "Internal QA")
        assignee_dev = self.query_one("#modal-record-assignee", Input).value.strip()
        notes = self.query_one("#modal-record-notes", Input).value.strip()
        self.dismiss(
            {
                "role": role,
                "user_story": user_story,
                "module": module,
                "title": title,
                "pre_condition": pre_condition,
                "expected": expected,
                "actual": actual,
                "status": status,
                "test_type": test_type,
                "capture_4xx": capture_4xx,
                "platform": platform,
                "priority": priority,
                "finding_at": finding_at,
                "assignee_dev": assignee_dev,
                "notes": notes,
            }
        )

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "btn-record-run":
            self._submit()
        else:
            self.dismiss(None)


class ProjectMetaModal(ModalScreen[dict | None]):
    DEFAULT_CSS = (
        """
        ProjectMetaModal {
            align: center middle;
            background: rgba(9, 13, 22, 0.78);
        }
        """
        + SHARED_MODAL_CSS
    )
    BINDINGS = [("escape", "cancel", "Batal")]

    def __init__(self, metadata: ProjectMetadata | None = None) -> None:
        super().__init__()
        self._meta = metadata or ProjectMetadata()

    def compose(self) -> ComposeResult:
        m = self._meta
        with Vertical(id="modal-dialog"):
            yield Label("Setup Project & Doc Acuan (Header SIT/UAT)", id="modal-title")
            with VerticalScroll(id="modal-body"):
                yield Label("Nomor UAT", classes="field-label")
                yield Input(value=m.uat_number, id="meta-uat-num")
                yield Label("Nama Client & Platform", classes="field-label")
                yield Input(value=m.client_name, id="meta-client")
                yield Label("Nama Project", classes="field-label")
                yield Input(value=m.project_name, placeholder="Platform Optimization", id="meta-project")
                yield Label("QA PIC / Created By (mis. Alex - QA)", classes="field-label")
                yield Input(value=m.qa_pic, id="meta-pic")
                yield Label("Default Environment", classes="field-label")
                yield Select([(e, e) for e in BUG_ENVS], value=m.env if m.env in BUG_ENVS else "Staging", allow_blank=False, id="meta-env")
                yield Label("Default Release Wave (Up)", classes="field-label")
                yield Select([(w, w) for w in BUG_UP_WAVES], value=m.release_wave if m.release_wave in BUG_UP_WAVES else "Up 1 W 1", allow_blank=False, id="meta-wave")
                yield Label("Link Product Backlog (PB)", classes="field-label")
                yield Input(value=m.pb_link, placeholder="https://...", id="meta-pb")
                yield Label("Link Figma", classes="field-label")
                yield Input(value=m.figma_link, placeholder="https://figma.com/...", id="meta-figma")
                yield Label("Link Staging", classes="field-label")
                yield Input(value=m.link_staging, placeholder="https://staging...", id="meta-staging")
                yield Label("Link Dev", classes="field-label")
                yield Input(value=m.link_dev, placeholder="https://dev...", id="meta-dev")
                yield Label("Link Prod", classes="field-label")
                yield Input(value=m.link_prod, placeholder="https://...", id="meta-prod")
                yield Label("Tech Docs — Back-End", classes="field-label")
                yield Input(value=m.doc_backend, placeholder="URL Swagger / Postman", id="meta-be")
                yield Label("Tech Docs — Front-End", classes="field-label")
                yield Input(value=m.doc_frontend, placeholder="URL Docs FE", id="meta-fe")
                yield Label("Tech Docs — Mobile", classes="field-label")
                yield Input(value=m.doc_mobile, placeholder="URL Docs Mobile", id="meta-mob")
            with Horizontal(id="modal-actions"):
                yield Button("Simpan Metadata", id="btn-meta-save", classes="btn-accent")
                yield Button("Batal", id="btn-meta-cancel")

    def on_mount(self) -> None:
        self.query_one("#meta-client", Input).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def _submit(self) -> None:
        self.dismiss(
            {
                "uat_number": self.query_one("#meta-uat-num", Input).value.strip() or "(Nomor UAT)",
                "client_name": self.query_one("#meta-client", Input).value.strip() or "(ISI NAME CLIENT- Platform)",
                "project_name": self.query_one("#meta-project", Input).value.strip(),
                "qa_pic": self.query_one("#meta-pic", Input).value.strip() or "QA Team",
                "env": str(self.query_one("#meta-env", Select).value or "Staging"),
                "release_wave": str(self.query_one("#meta-wave", Select).value or "Up 1 W 1"),
                "pb_link": self.query_one("#meta-pb", Input).value.strip(),
                "figma_link": self.query_one("#meta-figma", Input).value.strip(),
                "link_staging": self.query_one("#meta-staging", Input).value.strip(),
                "link_dev": self.query_one("#meta-dev", Input).value.strip(),
                "link_prod": self.query_one("#meta-prod", Input).value.strip(),
                "doc_backend": self.query_one("#meta-be", Input).value.strip(),
                "doc_frontend": self.query_one("#meta-fe", Input).value.strip(),
                "doc_mobile": self.query_one("#meta-mob", Input).value.strip(),
            }
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "btn-meta-save":
            self._submit()
        else:
            self.dismiss(None)


class BugOrMissedReqModal(ModalScreen[dict | None]):
    DEFAULT_CSS = (
        """
        BugOrMissedReqModal {
            align: center middle;
            background: rgba(9, 13, 22, 0.78);
        }
        """
        + SHARED_MODAL_CSS
    )
    BINDINGS = [("escape", "cancel", "Batal")]

    def __init__(self, default_env: str = "Staging", default_wave: str = "Up 1 W 1", default_pic: str = "QA Team") -> None:
        super().__init__()
        self._env = default_env if default_env in BUG_ENVS else "Staging"
        self._wave = default_wave if default_wave in BUG_UP_WAVES else "Up 1 W 1"
        self._pic = default_pic or "QA Team"

    def compose(self) -> ComposeResult:
        with Vertical(id="modal-dialog"):
            yield Label("Input Bug Report / Missed Requirement", id="modal-title")
            with VerticalScroll(id="modal-body"):
                yield Label("Jenis Catatan", classes="field-label")
                yield Select(
                    [("Reporting Bug (Defect)", "bug"), ("List Missed Requirement (Gap Scope)", "missed")],
                    value="bug",
                    allow_blank=False,
                    id="bm-kind",
                )
                yield Label("User / Role", classes="field-label")
                yield Select([(r, r) for r in BUG_USER_ROLES], value="Trainer", allow_blank=False, id="bm-user")
                yield Label("Platform", classes="field-label")
                yield Select([(p, p) for p in BUG_PLATFORMS], value="LMS", allow_blank=False, id="bm-platform")
                yield Label("User Story ID (mis. SB046)", classes="field-label")
                yield Input(placeholder="SB046", id="bm-story")
                yield Label("Feature (mis. Trainer - edit detail profile)", classes="field-label")
                yield Input(placeholder="Nama fitur...", id="bm-feature")
                yield Label("Description (Actual Defect / Gap)", classes="field-label")
                yield Input(placeholder="Jelaskan ketidaksesuaian aktual secara spesifik...", id="bm-desc")
                yield Label("Expected Result", classes="field-label")
                yield Input(placeholder="Jelaskan perilaku/validasi yang diharapkan...", id="bm-expected")
                yield Label("Attachment Failed (URL Drive / Loom / path)", classes="field-label")
                yield Input(placeholder="https://drive.google.com/... atau evidence/...", id="bm-att-fail")
                yield Label("Attachment Passed (jika sudah retest)", classes="field-label")
                yield Input(placeholder="Opsional: bukti lolos retest", id="bm-att-pass")
                yield Label("Assignee Dev (mis. FE Syahidul Akbar)", classes="field-label")
                yield Input(placeholder="FE / BE / Mobile <Nama>", id="bm-dev")
                yield Label("Status", classes="field-label")
                yield Select([(s, s) for s in BUG_STATUSES], value="New", allow_blank=False, id="bm-status")
                yield Label("Priority", classes="field-label")
                yield Select([(p, p) for p in BUG_PRIORITIES], value="Medium", allow_blank=False, id="bm-prio")
                yield Label("Up (Release Wave — khusus Bug)", classes="field-label")
                yield Select([(w, w) for w in BUG_UP_WAVES], value=self._wave, allow_blank=False, id="bm-wave")
                yield Label("ENV", classes="field-label")
                yield Select([(e, e) for e in BUG_ENVS], value=self._env, allow_blank=False, id="bm-env")
                yield Label("Finding At (khusus Bug)", classes="field-label")
                yield Select([(f, f) for f in BUG_FINDING_AT], value="Internal QA", allow_blank=False, id="bm-finding")
                yield Label("Ticket Ref URL (khusus Missed Requirement)", classes="field-label")
                yield Input(placeholder="https://tracker.example.com/project/.../issue/...", id="bm-taiga")
                yield Label("Notes", classes="field-label")
                yield Input(placeholder="Catatan tambahan / diskusi QA-Dev", id="bm-notes")
            with Horizontal(id="modal-actions"):
                yield Button("Simpan", id="btn-bm-save", classes="btn-accent")
                yield Button("Batal", id="btn-bm-cancel")

    def on_mount(self) -> None:
        self.query_one("#bm-feature", Input).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def _submit(self) -> None:
        feature = self.query_one("#bm-feature", Input).value.strip()
        desc = self.query_one("#bm-desc", Input).value.strip()
        if not feature or not desc:
            self.app.notify("Feature dan Description wajib diisi.", severity="warning")
            return
        self.dismiss(
            {
                "kind": str(self.query_one("#bm-kind", Select).value or "bug"),
                "user": str(self.query_one("#bm-user", Select).value or "All User"),
                "platform": str(self.query_one("#bm-platform", Select).value or "LMS"),
                "user_story": self.query_one("#bm-story", Input).value.strip(),
                "feature": feature,
                "description": desc,
                "expected": self.query_one("#bm-expected", Input).value.strip(),
                "att_fail": self.query_one("#bm-att-fail", Input).value.strip() or "N/A",
                "att_pass": self.query_one("#bm-att-pass", Input).value.strip(),
                "assignee_dev": self.query_one("#bm-dev", Input).value.strip(),
                "status": str(self.query_one("#bm-status", Select).value or "New"),
                "priority": str(self.query_one("#bm-prio", Select).value or "Medium"),
                "up_wave": str(self.query_one("#bm-wave", Select).value or self._wave),
                "env": str(self.query_one("#bm-env", Select).value or self._env),
                "finding_at": str(self.query_one("#bm-finding", Select).value or "Internal QA"),
                "taiga_ref": self.query_one("#bm-taiga", Input).value.strip(),
                "notes": self.query_one("#bm-notes", Input).value.strip(),
                "created_by": self._pic,
            }
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "btn-bm-save":
            self._submit()
        else:
            self.dismiss(None)


class FormulaOrLogModal(ModalScreen[dict | None]):
    DEFAULT_CSS = (
        """
        FormulaOrLogModal {
            align: center middle;
            background: rgba(9, 13, 22, 0.78);
        }
        """
        + SHARED_MODAL_CSS
    )
    BINDINGS = [("escape", "cancel", "Batal")]

    def compose(self) -> ComposeResult:
        with Vertical(id="modal-dialog"):
            yield Label("Input Audit Formula / Log Activity CRUD", id="modal-title")
            with VerticalScroll(id="modal-body"):
                yield Label("Sheet Tujuan", classes="field-label")
                yield Select(
                    [("Formula (Audit Metric & API)", "formula"), ("Log Activity (Matriks CRUD BE & FE)", "log")],
                    value="formula",
                    allow_blank=False,
                    id="fl-kind",
                )
                yield Label("User / Role", classes="field-label")
                yield Select([(r, r) for r in FORMULA_ROLES], value="Admin", allow_blank=False, id="fl-user")
                yield Label("Page (Formula) / Menu (Log Activity)", classes="field-label")
                yield Input(placeholder="Main Dashboard / Management", id="fl-page-menu")
                yield Label("Value Metric (Formula) / Sub Menu (Log Activity)", classes="field-label")
                yield Input(placeholder="Passing Rate / All User", id="fl-val-sub")
                yield Label("Widget Type (khusus Formula)", classes="field-label")
                yield Select([(t, t) for t in FORMULA_TYPES], value="Card", allow_blank=False, id="fl-wtype")
                yield Label("Description / Rumus Bisnis (khusus Formula)", classes="field-label")
                yield Input(placeholder="avg passing rate semua trainee", id="fl-desc")
                yield Label("API Endpoint & Field (khusus Formula)", classes="field-label")
                yield Input(placeholder="/v1/report/dashboard-widget?roles=admin -> passing_rate", id="fl-api")
                yield Checkbox("Checking by QA = True (Formula)", value=True, id="fl-checked")
                yield Label("Log Activity — Expected Action (R/C/D/U)", classes="field-label")
                yield Checkbox("Expected: Read", value=True, id="fl-er")
                yield Checkbox("Expected: Create", value=False, id="fl-ec")
                yield Checkbox("Expected: Delete", value=False, id="fl-ed")
                yield Checkbox("Expected: Update", value=False, id="fl-eu")
                yield Label("Log Activity — BE & FE TESTED (R/C/D/U)", classes="field-label")
                yield Checkbox("Tested: Read", value=True, id="fl-tr")
                yield Checkbox("Tested: Create", value=False, id="fl-tc")
                yield Checkbox("Tested: Delete", value=False, id="fl-td")
                yield Checkbox("Tested: Update", value=False, id="fl-tu")
            with Horizontal(id="modal-actions"):
                yield Button("Simpan", id="btn-fl-save", classes="btn-accent")
                yield Button("Batal", id="btn-fl-cancel")

    def on_mount(self) -> None:
        self.query_one("#fl-page-menu", Input).focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def _submit(self) -> None:
        page_menu = self.query_one("#fl-page-menu", Input).value.strip()
        if not page_menu:
            self.app.notify("Page / Menu wajib diisi.", severity="warning")
            return
        self.dismiss(
            {
                "kind": str(self.query_one("#fl-kind", Select).value or "formula"),
                "user": str(self.query_one("#fl-user", Select).value or "Admin"),
                "page_menu": page_menu,
                "val_sub": self.query_one("#fl-val-sub", Input).value.strip(),
                "widget_type": str(self.query_one("#fl-wtype", Select).value or "Card"),
                "description": self.query_one("#fl-desc", Input).value.strip(),
                "api": self.query_one("#fl-api", Input).value.strip(),
                "checked_by_qa": self.query_one("#fl-checked", Checkbox).value,
                "exp_read": self.query_one("#fl-er", Checkbox).value,
                "exp_create": self.query_one("#fl-ec", Checkbox).value,
                "exp_delete": self.query_one("#fl-ed", Checkbox).value,
                "exp_update": self.query_one("#fl-eu", Checkbox).value,
                "tested_read": self.query_one("#fl-tr", Checkbox).value,
                "tested_create": self.query_one("#fl-tc", Checkbox).value,
                "tested_delete": self.query_one("#fl-td", Checkbox).value,
                "tested_update": self.query_one("#fl-tu", Checkbox).value,
            }
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "btn-fl-save":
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
                    yield Checkbox(
                        "Tampilkan Browser saat berjalan (Headed + Slow-Mo)",
                        value=False,
                        id="modal-ui-headed",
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
            headed = self.query_one("#modal-ui-headed", Checkbox).value
            self.dismiss(
                {
                    "base_url": base_url,
                    "path": path,
                    "expected_text": expected_text,
                    "save_scenario": save_scenario,
                    "headed": headed,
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


def extract_interactive_form_fields(page: PageFinding) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for form in page.forms:
        for raw in form.get("fields") or []:
            tag = str(raw.get("tag") or "input").lower()
            ftype = str(raw.get("type") or "").lower()
            if tag == "button" or ftype in ("submit", "button", "reset", "hidden"):
                continue
            fid = str(raw.get("id") or "").strip()
            fname = str(raw.get("name") or "").strip()
            label = " ".join(str(raw.get("label") or "").split()).rstrip("*").strip()
            placeholder = str(raw.get("placeholder") or "").strip()
            dedup_key = (fid, fname, label or placeholder)
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            display_name = label or fname or fid or placeholder or (ftype or tag)
            fields.append(
                {
                    "id": fid,
                    "name": fname,
                    "tag": tag,
                    "type": ftype,
                    "label": label,
                    "placeholder": placeholder,
                    "required": bool(raw.get("required")),
                    "display_name": display_name,
                }
            )
    return fields


class FormAutomationModal(ModalScreen[dict | None]):
    DEFAULT_CSS = (
        """
        FormAutomationModal {
            align: center middle;
            background: rgba(9, 13, 22, 0.78);
        }

        #dynamic-form-fields {
            height: auto;
            margin-bottom: 1;
        }

        #inspect-row, #add-var-row {
            height: auto;
            margin-bottom: 1;
        }

        #modal-form-path-input, #modal-form-add-var {
            width: 1fr;
            margin-right: 1;
        }

        #btn-form-inspect, #btn-form-add-var {
            width: auto;
            min-width: 16;
            height: 3;
        }

        #form-inspect-status {
            color: #38bdf8;
            margin-bottom: 1;
            height: auto;
        }
        """
        + SHARED_MODAL_CSS
    )

    BINDINGS = [
        ("escape", "cancel", "Batal"),
    ]

    def __init__(self, pages: list[PageFinding] | None = None, base_url: str = "") -> None:
        super().__init__()
        self._base_url = (base_url or "").strip()
        self._page_map: dict[str, tuple[PageFinding, list[dict[str, Any]]]] = {}
        self._path_options: list[tuple[str, str]] = []
        for page in (pages or []):
            interactive = extract_interactive_form_fields(page)
            if not interactive:
                continue
            path_label = urlparse(page.url).path or "/"
            self._page_map[page.url] = (page, interactive)
            self._path_options.append(
                (f"{path_label} ({len(interactive)} field)", page.url)
            )
        self._selected_url = self._path_options[0][1] if self._path_options else ""
        self._active_mode: Literal["ui", "api"] = "ui"
        self._active_method: str = "POST"
        self._active_fields: list[dict[str, Any]] = []
        if self._selected_url and not self._base_url:
            parsed = urlparse(self._selected_url)
            if parsed.scheme and parsed.netloc:
                self._base_url = f"{parsed.scheme}://{parsed.netloc}"

    def compose(self) -> ComposeResult:
        initial_path = urlparse(self._selected_url).path if self._selected_url else "/login"
        with Vertical(id="modal-dialog"):
            yield Label("Smart Automation (Inspect Path / Endpoint -> Isi Variabel)", id="modal-title")
            with VerticalScroll(id="modal-body"):
                if self._path_options:
                    yield Label("Shortcut Path dari Recon (Opsional)", classes="field-label")
                    yield Select(
                        self._path_options,
                        value=self._selected_url,
                        allow_blank=False,
                        id="modal-form-path",
                    )
                yield Label("Path / Endpoint Target (ketik lalu klik Inspect Path)", classes="field-label")
                with Horizontal(id="inspect-row"):
                    yield Input(
                        value=initial_path,
                        placeholder="Contoh: /login, /users/create, atau /api/login",
                        id="modal-form-path-input",
                    )
                    yield Button("Inspect Path", id="btn-form-inspect", classes="btn-accent")
                yield Label("Mode Inspeksi", classes="field-label")
                yield Select(
                    INSPECT_MODE_OPTIONS,
                    value="auto",
                    allow_blank=False,
                    id="modal-form-mode",
                )
                yield Static(
                    "Ketik path/endpoint lalu klik 'Inspect Path' untuk mendeteksi variabel yang wajib diisi.",
                    id="form-inspect-status",
                )
                yield Vertical(id="dynamic-form-fields")
                yield Label("Tambah Variabel Manual (Opsional, mis. username atau role)", classes="field-label")
                with Horizontal(id="add-var-row"):
                    yield Input(
                        placeholder="Nama variabel baru (mis. email / otp)",
                        id="modal-form-add-var",
                    )
                    yield Button("+ Variabel", id="btn-form-add-var")
                yield Label("HTTP Method (khusus mode API)", classes="field-label")
                yield Select(
                    API_METHOD_OPTIONS,
                    value=self._active_method,
                    allow_blank=False,
                    id="modal-form-api-method",
                )
                yield Label("Expected Status HTTP (mode API) / Expected URL Contains (mode UI)", classes="field-label")
                yield Input(
                    placeholder="UI: /dashboard | API: 200",
                    id="modal-form-expected-url",
                )
                yield Label("Expected Text (mode UI) / Expected JSON Key (mode API)", classes="field-label")
                yield Input(
                    placeholder="UI: Selamat datang | API: data.token",
                    id="modal-form-expected-text",
                )
                yield Checkbox(
                    "Tampilkan Browser (Headed + Slow-Mo, khusus mode UI)",
                    value=True,
                    id="modal-form-headed",
                )
                yield Checkbox(
                    "Simpan Sesi Login otomatis jika berhasil (khusus mode UI)",
                    value=("/login" in (self._selected_url or initial_path).lower()),
                    id="modal-form-save-session",
                )
            with Horizontal(id="modal-actions"):
                yield Button("Jalankan Automation", id="btn-form-run", classes="btn-accent")
                yield Button("Batal", id="btn-form-cancel")

    async def on_mount(self) -> None:
        if self._selected_url and self._selected_url in self._page_map:
            _, fields = self._page_map[self._selected_url]
            await self._render_fields(
                self._selected_url,
                fields,
                mode="ui",
                status_text=f"Memuat {len(fields)} field dari hasil Recon untuk {urlparse(self._selected_url).path or '/'}.",
            )
        else:
            self.query_one("#modal-form-path-input", Input).focus()

    async def _render_fields(
        self,
        url: str,
        fields: list[dict[str, Any]],
        mode: Literal["ui", "api"] = "ui",
        method: str = "POST",
        status_text: str = "",
    ) -> None:
        self._selected_url = url
        self._active_mode = mode
        self._active_method = method if method in ("GET", "POST", "PUT", "PATCH", "DELETE") else "POST"
        self._active_fields = list(fields)

        status_widget = self.query_one("#form-inspect-status", Static)
        if status_text:
            status_widget.update(status_text)

        method_sel = self.query_one("#modal-form-api-method", Select)
        method_sel.value = self._active_method

        container = self.query_one("#dynamic-form-fields", Vertical)
        await container.remove_children()
        for idx, meta in enumerate(self._active_fields):
            req_mark = " *" if meta.get("required") else ""
            hint_key = meta.get("name") or meta.get("id") or meta.get("type") or meta.get("tag") or "var"
            display = meta.get("display_name") or hint_key
            loc_tag = f" ({meta['location']})" if meta.get("location") else ""
            label_text = f"{display}{req_mark} [{hint_key}]{loc_tag}"
            await container.mount(Label(label_text, classes="field-label"))
            opts_hint = ""
            if meta.get("options"):
                opts_hint = f" (opsi: {', '.join(str(o) for o in meta['options'][:4])})"
            await container.mount(
                Input(
                    placeholder=(meta.get("placeholder") or f"Isi {display}") + opts_hint,
                    password=(str(meta.get("type") or "").lower() == "password"),
                    id=f"dyn-field-{idx}",
                )
            )
        save_cb = self.query_one("#modal-form-save-session", Checkbox)
        save_cb.value = (mode == "ui") and ("/login" in url.lower())
        if self._active_fields:
            self.query_one("#dyn-field-0", Input).focus()

    @work(exclusive=True)
    async def _run_live_inspect(self) -> None:
        raw_path = self.query_one("#modal-form-path-input", Input).value.strip()
        if not raw_path:
            self.query_one("#form-inspect-status", Static).update("Masukkan path atau URL terlebih dahulu.")
            return
        mode_val = str(self.query_one("#modal-form-mode", Select).value or "auto")
        method_val = str(self.query_one("#modal-form-api-method", Select).value or "")
        status_widget = self.query_one("#form-inspect-status", Static)
        inspect_btn = self.query_one("#btn-form-inspect", Button)
        inspect_btn.disabled = True
        status_widget.update(f"Menginspeksi {raw_path} ({mode_val})...")

        cmd = [
            sys.executable,
            "-m",
            "src.workers.path_inspector",
            "--path",
            raw_path,
            "--mode",
            mode_val,
        ]
        if self._base_url:
            cmd.extend(["--base-url", self._base_url])
        if mode_val == "api" and method_val:
            cmd.extend(["--method", method_val])

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=35)
            out_str = stdout_b.decode("utf-8", errors="replace").strip()
            if proc.returncode != 0 or not out_str:
                err_str = stderr_b.decode("utf-8", errors="replace").strip().splitlines()
                err_tail = err_str[-1] if err_str else "Inspect gagal."
                status_widget.update(f"Gagal inspect: {err_tail[:180]}")
                return
            data = json.loads(out_str.splitlines()[-1])
            detected_mode: Literal["ui", "api"] = "api" if data.get("mode") == "api" else "ui"
            detected_url = str(data.get("url") or raw_path)
            detected_method = str(data.get("method") or "POST").upper()
            detected_fields = data.get("fields") or []
            note = str(data.get("note") or f"Terdeteksi {len(detected_fields)} variabel.")
            await self._render_fields(
                detected_url,
                detected_fields,
                mode=detected_mode,
                method=detected_method,
                status_text=f"[{detected_mode.upper()}] {note}",
            )
        except asyncio.TimeoutError:
            status_widget.update("Inspect timeout (>35s). Pastikan server target aktif.")
        except Exception as exc:
            status_widget.update(f"Error inspect: {exc}")
        finally:
            inspect_btn.disabled = False

    async def _add_manual_variable(self) -> None:
        var_input = self.query_one("#modal-form-add-var", Input)
        var_name = var_input.value.strip()
        if not var_name:
            return
        var_input.value = ""
        is_pw = "password" in var_name.lower()
        new_field = {
            "id": var_name,
            "name": var_name,
            "tag": "input",
            "type": "password" if is_pw else "text",
            "label": var_name,
            "placeholder": f"Isi {var_name}",
            "required": True,
            "display_name": var_name,
            "location": "body" if self._active_mode == "api" else "",
        }
        updated = [*self._active_fields, new_field]
        target = self._selected_url or self.query_one("#modal-form-path-input", Input).value.strip()
        await self._render_fields(
            target,
            updated,
            mode=self._active_mode,
            method=self._active_method,
            status_text=f"Variabel '{var_name}' ditambahkan ({len(updated)} total).",
        )

    async def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "modal-form-path" and isinstance(event.value, str):
            entry = self._page_map.get(event.value)
            if entry:
                _, fields = entry
                self.query_one("#modal-form-path-input", Input).value = urlparse(event.value).path or "/"
                await self._render_fields(
                    event.value,
                    fields,
                    mode="ui",
                    status_text=f"Memuat {len(fields)} field dari Recon untuk {urlparse(event.value).path or '/'}.",
                )

    def action_cancel(self) -> None:
        self.dismiss(None)

    def _submit(self) -> None:
        raw_path = self.query_one("#modal-form-path-input", Input).value.strip()
        target_url = self._selected_url
        if not target_url and raw_path:
            if raw_path.startswith(("http://", "https://")):
                target_url = raw_path
            elif self._base_url:
                parsed = urlparse(self._base_url)
                if raw_path.startswith("/"):
                    target_url = f"{parsed.scheme}://{parsed.netloc}{raw_path}"
                else:
                    target_url = f"{self._base_url.rstrip('/')}/{raw_path}"
        if not target_url:
            self.dismiss(None)
            return

        filled_entries: list[dict[str, Any]] = []
        payload_dict: dict[str, Any] = {}
        for idx, meta in enumerate(self._active_fields):
            val = self.query_one(f"#dyn-field-{idx}", Input).value
            filled_entries.append({**meta, "value": val})
            key_name = str(meta.get("name") or meta.get("id") or meta.get("display_name") or f"field_{idx}")
            if val != "":
                payload_dict[key_name] = val

        exp_first = self.query_one("#modal-form-expected-url", Input).value.strip()
        exp_second = self.query_one("#modal-form-expected-text", Input).value.strip()
        mode_override = str(self.query_one("#modal-form-mode", Select).value or "auto")
        effective_mode: Literal["ui", "api"] = (
            "api" if (mode_override == "api" or (mode_override == "auto" and self._active_mode == "api")) else "ui"
        )
        method_val = str(self.query_one("#modal-form-api-method", Select).value or self._active_method or "POST")

        self.dismiss(
            {
                "mode": effective_mode,
                "url": target_url,
                "method": method_val,
                "fields": filled_entries,
                "payload": payload_dict,
                "expected_url_contains": exp_first if effective_mode == "ui" else "",
                "expected_status": exp_first if (effective_mode == "api" and exp_first.isdigit()) else "200",
                "expected_text": exp_second if effective_mode == "ui" else "",
                "expected_json_key": exp_second if effective_mode == "api" else "",
                "headed": self.query_one("#modal-form-headed", Checkbox).value,
                "save_session": self.query_one("#modal-form-save-session", Checkbox).value,
            }
        )

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        if event.input.id == "modal-form-path-input":
            self._run_live_inspect()
        elif event.input.id == "modal-form-add-var":
            self.call_later(self._add_manual_variable)
        else:
            self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "btn-form-inspect":
            self._run_live_inspect()
        elif event.button.id == "btn-form-add-var":
            self.call_later(self._add_manual_variable)
        elif event.button.id == "btn-form-run":
            self._submit()
        else:
            self.dismiss(None)
