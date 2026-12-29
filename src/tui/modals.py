import os
from pathlib import Path
import subprocess
import sys
from typing import Literal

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
    ProjectMetadata,
    ReconReport,
    SIT_ROLES,
)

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
        default_role: str = "ADMIN",
        default_platform: str = "LMS",
        default_finding_at: str = "Internal QA",
    ) -> None:
        super().__init__()
        self._default_module = default_module
        self._default_title = default_title
        self._default_status = default_status if default_status in ("Pass", "Fail", "Blocked") else "Pass"
        self._default_role = default_role if default_role in SIT_ROLES else "ADMIN"
        self._default_platform = default_platform if default_platform in BUG_PLATFORMS else "LMS"
        self._default_finding_at = default_finding_at if default_finding_at in BUG_FINDING_AT else "Internal QA"

    def compose(self) -> ComposeResult:
        with Vertical(id="modal-dialog"):
            yield Label("Record Manual Flow (Standar SIT/UAT & Bugs)", id="modal-title")
            with VerticalScroll(id="modal-body"):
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
                yield Input(placeholder="As Expected atau jelaskan defect aktual...", id="modal-record-actual")
                yield Label("Status Eksekusi", classes="field-label")
                yield Select(
                    RECORD_STATUS_OPTIONS,
                    value=self._default_status,
                    allow_blank=False,
                    id="modal-record-status",
                )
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
        status = str(status_val) if status_val in ("Pass", "Fail", "Blocked") else "Pass"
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
