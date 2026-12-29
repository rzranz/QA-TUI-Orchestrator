import argparse
from collections import defaultdict
from datetime import datetime
import math
from pathlib import Path
import re
import textwrap

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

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
    MISSED_REQ_STATUSES,
    SIT_ROLES,
    SIT_STATUSES,
    BugItem,
    FormulaCheckItem,
    GeneralFormulaItem,
    LogActivityItem,
    MissedRequirementItem,
    ProjectMetadata,
    ReconReport,
    TestCaseItem,
    map_test_status_to_sit,
    normalize_priority_label,
)

HYPERLINK_LABEL_PATTERN = re.compile(r'^=HYPERLINK\(".*?",\s*"(.*)"\)$', re.IGNORECASE)
EVIDENCE_REF_PATTERN = re.compile(r"(?:\.?\s*Bukti(?:\s+akhir)?\s*:\s*)(evidence/[^\s,;]+)", re.IGNORECASE)
EVIDENCE_PATH_PATTERN = re.compile(r"(evidence/[^\s,;]+\.(?:png|jpg|jpeg|webp))", re.IGNORECASE)
CONSOLE_COUNT_PATTERN = re.compile(r"(\d+)\s+console\s+error", re.IGNORECASE)
NETWORK_COUNT_PATTERN = re.compile(r"(\d+)\s+network\s+error", re.IGNORECASE)
HTTP_STATUS_FAIL_PATTERN = re.compile(r"HTTP\s+status\s+(\d+)", re.IGNORECASE)
LINE_HEIGHT_PT = 15.0
ROW_PADDING_PT = 8
MIN_ROW_HEIGHT_PT = 22
MAX_EXCEL_ROW_HEIGHT_PT = 409


def extract_display_text(value: object) -> str:
    text = str(value or "")
    match = HYPERLINK_LABEL_PATTERN.match(text.strip())
    return match.group(1) if match else text


def extract_test_case_evidence(tc: TestCaseItem) -> str:
    direct = (tc.attachment_passed or tc.evidence or "").strip()
    if direct and direct.upper() != "N/A":
        return direct
    for pattern in (EVIDENCE_REF_PATTERN, EVIDENCE_PATH_PATTERN):
        match = pattern.search(tc.actual or "")
        if match:
            return match.group(1).rstrip(".,;)")
    return ""


def format_evidence_cell(evidence: str, label: str = "Buka Evidence") -> str:
    clean = (evidence or "").strip()
    if not clean or clean.upper() == "N/A":
        return ""
    if "\n" in clean:
        return clean
    if clean.startswith(("http://", "https://", "evidence/", "./", "../")):
        return f'=HYPERLINK("{clean}", "{label}")'
    return clean


def summarize_actual_result(tc: TestCaseItem) -> str:
    text = (tc.actual or "").strip()
    if not text:
        return "As Expected" if tc.status == "Pass" else "Belum ada catatan hasil pengujian."

    cleaned = EVIDENCE_REF_PATTERN.sub("", text).strip()
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    lowered = cleaned.lower()

    if lowered.startswith("gagal navigasi") or "console error:" in lowered or "network error:" in lowered:
        reasons: list[str] = []
        http_match = HTTP_STATUS_FAIL_PATTERN.search(cleaned)
        if http_match:
            reasons.append(f"status HTTP {http_match.group(1)}")
        if "halaman kosong" in lowered:
            reasons.append("halaman kosong tanpa konten")
        console_match = CONSOLE_COUNT_PATTERN.search(cleaned)
        if console_match:
            reasons.append(f"{console_match.group(1)} error konsol")
        network_match = NETWORK_COUNT_PATTERN.search(cleaned)
        if network_match:
            reasons.append(f"{network_match.group(1)} error jaringan")
        if "horizontal overflow" in lowered:
            reasons.append("horizontal overflow di layar mobile 375x812")
        if reasons:
            return f"Halaman gagal dimuat normal: terdeteksi {', '.join(reasons)}."

    if "log jaringan:" in lowered or "log konsol:" in lowered or "failed to load resource:" in lowered:
        return "Terdeteksi gangguan konsol atau jaringan saat halaman dijalankan."

    return cleaned


def parse_excel_datetime(value: str) -> datetime | str:
    raw = (value or "").strip()
    if not raw:
        return ""
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d",
    ):
        try:
            return datetime.strptime(raw[:19], fmt)
        except ValueError:
            continue
    return raw


def format_sit_steps(tc: TestCaseItem) -> str:
    steps = (tc.steps or "").strip()
    if "Pre Conditions:" in steps and "Step Conditions:" in steps:
        return steps
    role_title = (tc.role or "ADMIN").strip().title()
    pre = (tc.pre_condition or f"Sebagai {role_title}, halaman aplikasi sudah terbuka").strip()
    body = steps or "1. Jalankan alur pengujian sesuai skenario"
    return f"Pre Conditions:\n( {pre} )\n\nStep Conditions:\n( Masuk Sebagai {role_title} )\n{body}"


def format_sit_expected(tc: TestCaseItem, ac_index: int) -> str:
    exp = (tc.expected or "").strip()
    if not exp:
        return f"{ac_index}. Fitur berjalan sesuai spesifikasi :\n     {ac_index}.i Tampilan disesuaikan dengan design figma"
    if re.match(r"^\d+\.", exp):
        return exp
    return f"{ac_index}. {exp}"


def format_user_story(tc: TestCaseItem) -> str:
    if (tc.user_story or "").strip():
        return tc.user_story.strip()
    role_title = (tc.role or "ADMIN").strip().title()
    return f"{tc.id}- As a {role_title}, I want to {tc.module}"


def format_status_breakdown(breakdown: dict[str, int] | str | None) -> str:
    if not breakdown:
        return "-"
    if isinstance(breakdown, str):
        return breakdown.strip() or "-"
    parts = [f"{code}:{count}" for code, count in breakdown.items() if count]
    return ", ".join(parts) if parts else "-"


def estimate_wrapped_lines(value: object, col_width: int) -> int:
    text = extract_display_text(value)
    if not text:
        return 1
    effective_width = max(int(col_width * 0.85) - 2, 8)
    total_lines = 0
    for paragraph in text.split("\n"):
        if not paragraph:
            total_lines += 1
            continue
        wrapped = textwrap.wrap(
            paragraph,
            width=effective_width,
            break_long_words=True,
            break_on_hyphens=True,
            drop_whitespace=True,
        )
        total_lines += max(1, len(wrapped))
    return max(1, total_lines)


def calculate_row_height(row_values: list[object], col_widths: list[int]) -> float:
    max_lines = max(
        (estimate_wrapped_lines(val, width) for val, width in zip(row_values, col_widths)),
        default=1,
    )
    computed = math.ceil(max_lines * LINE_HEIGHT_PT + ROW_PADDING_PT)
    return max(MIN_ROW_HEIGHT_PT, min(computed, MAX_EXCEL_ROW_HEIGHT_PT))


def _add_list_validation(ws, items: tuple[str, ...], sqref: str) -> None:
    dv = DataValidation(type="list", formula1='"' + ",".join(items) + '"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(sqref)


def _safe_sheet_title(role: str) -> str:
    cleaned = re.sub(r"[:\\/?*\[\]]", " ", (role or "Admin").strip()).strip()
    title = f"SIT {cleaned.title()}"
    return title[:31]


def build_qa_report(report: ReconReport, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    meta = report.metadata or ProjectMetadata()

    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    subhdr_fill = PatternFill(start_color="334155", end_color="334155", fill_type="solid")
    section_fill = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    kpi_fill = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
    mismatch_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")

    header_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    section_font = Font(name="Calibri", size=11, bold=True, color="0F172A")
    bold_font = Font(name="Calibri", size=10, bold=True, color="0F172A")
    body_font = Font(name="Calibri", size=10, color="0F172A")
    link_font = Font(name="Calibri", size=10, color="0369A1", underline="single")
    thin_side = Side(border_style="thin", color="CBD5E1")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    badge_styles: dict[str, tuple[str, str]] = {
        "Passed": ("DCFCE7", "166534"),
        "Pass": ("DCFCE7", "166534"),
        "Done": ("DCFCE7", "166534"),
        "Failed": ("FEE2E2", "991B1B"),
        "Fail": ("FEE2E2", "991B1B"),
        "Re-Open": ("FEE2E2", "991B1B"),
        "High": ("FEE2E2", "991B1B"),
        "In Testing": ("DBEAFE", "1E40AF"),
        "On Testing": ("DBEAFE", "1E40AF"),
        "Ready to test": ("DBEAFE", "1E40AF"),
        "New": ("E0F2FE", "0369A1"),
        "Medium": ("FEF3C7", "92400E"),
        "Pending": ("FEF3C7", "92400E"),
        "Blocked": ("FEF3C7", "92400E"),
        "On-Progress": ("FEF3C7", "92400E"),
        "Need Info": ("FEF3C7", "92400E"),
        "Need Confirm Client": ("FEF3C7", "92400E"),
        "Dev Done": ("F3E8FF", "6B21A8"),
        "Low": ("DBEAFE", "1E40AF"),
        "Not Yet Testing": ("E2E8F0", "334155"),
        "Not Tested in this platform": ("E2E8F0", "475569"),
        "Not Bug": ("E2E8F0", "475569"),
        "Reject": ("E2E8F0", "475569"),
    }

    def style_badge(cell, label: str) -> None:
        if label in badge_styles:
            bg_hex, fg_hex = badge_styles[label]
            cell.fill = PatternFill(start_color=bg_hex, end_color=bg_hex, fill_type="solid")
            cell.font = Font(name="Calibri", size=10, bold=True, color=fg_hex)
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    def apply_border_range(ws, r1: int, c1: int, r2: int, c2: int) -> None:
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                ws.cell(row=r, column=c).border = cell_border

    # =========================================================================
    # SHEET 1: Doc Acuan (Exact match to Docs Scenario.xlsx)
    # =========================================================================
    ws_doc = wb.active
    ws_doc.title = "Doc Acuan"
    ws_doc["A2"] = "FOR YOUR REFERENCE"
    ws_doc["A2"].fill = header_fill
    ws_doc["A2"].font = header_font
    ws_doc["B2"].fill = header_fill
    ws_doc["B2"].font = header_font
    ws_doc["B2"] = "Link / Keterangan"
    ws_doc.row_dimensions[2].height = 24

    ref_rows = [
        ("PB", meta.pb_link),
        ("figma", meta.figma_link),
        ("Launching CMS List needed", meta.launching_cms_link),
        ("Launching Mobile List needed", meta.launching_mobile_link),
        ("link staging", meta.link_staging or report.target_url),
        ("link dev", meta.link_dev),
        ("link prod", meta.link_prod),
    ]
    for idx, (label, val) in enumerate(ref_rows, start=3):
        c_lbl = ws_doc.cell(row=idx, column=1, value=label)
        c_lbl.font = bold_font
        c_lbl.border = cell_border
        c_val = ws_doc.cell(row=idx, column=2, value=format_evidence_cell(val, val) if val else "")
        c_val.font = link_font if (val and val.startswith(("http://", "https://"))) else body_font
        c_val.border = cell_border
        ws_doc.row_dimensions[idx].height = 22

    ws_doc["A11"] = "Technical Documentation"
    ws_doc["A11"].fill = header_fill
    ws_doc["A11"].font = header_font
    ws_doc["B11"].fill = header_fill
    ws_doc["B11"].font = header_font
    ws_doc["B11"] = "Link / Keterangan"
    ws_doc.row_dimensions[11].height = 24

    tech_rows = [
        ("Back-End", meta.doc_backend),
        ("Front-End", meta.doc_frontend),
        ("Mobile", meta.doc_mobile),
        ("Deployment Step", meta.doc_deployment),
        ("Operator Manual", meta.doc_operator_manual),
        ("Architecture Low Level", meta.doc_architecture),
    ]
    for idx, (label, val) in enumerate(tech_rows, start=12):
        c_lbl = ws_doc.cell(row=idx, column=1, value=label)
        c_lbl.font = bold_font
        c_lbl.border = cell_border
        c_val = ws_doc.cell(row=idx, column=2, value=format_evidence_cell(val, val) if val else "")
        c_val.font = link_font if (val and val.startswith(("http://", "https://"))) else body_font
        c_val.border = cell_border
        ws_doc.row_dimensions[idx].height = 22

    ws_doc.column_dimensions["A"].width = 32
    ws_doc.column_dimensions["B"].width = 64

    # =========================================================================
    # SHEET 2 (Placeholder created now so tab order matches: Doc Acuan -> UAT -> SIT...)
    # =========================================================================
    ws_uat = wb.create_sheet("UAT")

    # Helper to render identical Header Metadata Block for UAT and SIT sheets
    def write_scenario_header(ws, test_type: str, level: str, is_sit: bool) -> None:
        ws.merge_cells("A1:B1")
        ws["A1"] = meta.uat_number or "(Nomor UAT)"
        ws["A1"].font = section_font

        ws.merge_cells("A2:B2")
        ws["A2"] = meta.client_name or "(ISI NAME CLIENT- Platform)"
        ws["A2"].font = bold_font

        ws.merge_cells("C2:D6")
        ws["C2"] = "ISI LOGO CLIENT"
        ws["C2"].alignment = Alignment(horizontal="center", vertical="center")
        ws["C2"].font = Font(name="Calibri", size=10, italic=True, color="64748B")

        if is_sit:
            ws.merge_cells("F2:I2")
            ws["F2"] = "Environment Test"
            ws["F2"].font = bold_font
            ws["F2"].alignment = Alignment(horizontal="center", vertical="center")

        ws["A3"], ws["B3"] = "Test Type", test_type
        ws["A4"], ws["B4"] = "Level", level
        ws["A5"], ws["B5"] = "Auth", report.target_url
        ws["A6"], ws["B6"] = "Project", meta.project_name or report.target_url
        for r in range(3, 7):
            ws.cell(r, 1).font = bold_font
            ws.cell(r, 2).font = body_font

        ws["J3"], ws["K3"], ws["L3"] = "Development", "Staging", "Production"
        ws["J4"], ws["K4"], ws["L4"] = meta.env_dev, meta.env_staging, meta.env_prod
        ws["J5"], ws["K5"], ws["L5"] = (
            parse_excel_datetime(meta.env_dev_date),
            parse_excel_datetime(meta.env_staging_date),
            parse_excel_datetime(meta.env_prod_date),
        )
        for c in (10, 11, 12):
            ws.cell(3, c).fill = subhdr_fill
            ws.cell(3, c).font = header_font
            ws.cell(3, c).alignment = Alignment(horizontal="center", vertical="center")
            ws.cell(4, c).alignment = Alignment(horizontal="center", vertical="center")
            ws.cell(5, c).alignment = Alignment(horizontal="center", vertical="center")
            if isinstance(ws.cell(5, c).value, datetime):
                ws.cell(5, c).number_format = "yyyy-mm-dd"

        ws.merge_cells("E6:E7")
        ws["E6"] = "Results"
        ws["E6"].fill = header_fill
        ws["E6"].font = header_font
        ws["E6"].alignment = Alignment(horizontal="center", vertical="center")

        kpi_headers = [
            (6, "PASSED LMS", '=COUNTIF($M$10:$M$1000,"PASSED*")'),
            (7, "PASSED AND", '=COUNTIF($N$10:$N$1000,"PASSED*")'),
            (8, "PASSED IOS", '=COUNTIF($O$10:$O$1000,"PASSED*")'),
            (9, "FAILED LMS", '=COUNTIF($M$10:$M$1000,"FAILED*")'),
            (10, "FAILED AND", '=COUNTIF($N$10:$N$1000,"FAILED*")'),
            (11, "FAILED IOS", '=COUNTIF($O$10:$O$1000,"FAILED*")'),
            (12, "NOT TESTED LMS", '=COUNTIF($M$10:$M$1000,"Not Yet Testing*")'),
            (13, "NOT TESTED AND", '=COUNTIF($N$10:$N$1000,"Not Yet Testing*")'),
            (14, "NOT TESTED IOS", '=COUNTIF($O$10:$O$1000,"Not Yet Testing*")'),
        ]
        for col_idx, label, formula in kpi_headers:
            c_h = ws.cell(6, col_idx, value=label)
            c_h.fill = subhdr_fill
            c_h.font = Font(name="Calibri", size=9, bold=True, color="FFFFFF")
            c_h.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            c_v = ws.cell(7, col_idx, value=formula)
            c_v.fill = kpi_fill
            c_v.font = bold_font
            c_v.alignment = Alignment(horizontal="center", vertical="center")

        ws["P6"] = "Progress"
        ws["P6"].fill = header_fill
        ws["P6"].font = header_font
        ws["P6"].alignment = Alignment(horizontal="center", vertical="center")
        ws["P7"] = '=IF(SUM(F7:N7)=0,"0%",ROUND((SUM(F7:K7)/SUM(F7:N7))*100,0)&"%")'
        ws["P7"].fill = kpi_fill
        ws["P7"].font = Font(name="Calibri", size=11, bold=True, color="0369A1")
        ws["P7"].alignment = Alignment(horizontal="center", vertical="center")

        apply_border_range(ws, 1, 1, 7, 16)

        # Table headers (Rows 7-9 matching Docs Scenario.xlsx)
        ws.merge_cells("A7:A9")
        ws.merge_cells("B7:B9")
        ws.merge_cells("C7:C9")
        ws.merge_cells("D7:D9")
        ws.merge_cells("E8:E9")
        ws.merge_cells("F8:H9")
        ws.merge_cells("I8:L9")
        ws.merge_cells("M8:M9")
        ws.merge_cells("N8:N9")
        ws.merge_cells("O8:O9")
        ws.merge_cells("P8:P9")
        ws.merge_cells("Q8:Q9")

        base_headers = [
            (7, 1, "User Story"),
            (7, 2, "Feature"),
            (7, 3, "Role"),
            (7, 4, "Acceptance Criteria"),
            (8, 5, "Step LMS"),
            (8, 6, "Step Mobile"),
            (8, 9, "Expected Result"),
            (8, 13, "Status On LMS"),
            (8, 14, "Status On Android"),
            (8, 15, "Status On iOs"),
            (8, 16, "Notes"),
            (8, 17, "PIC Test" if is_sit else "Actual Result"),
        ]
        max_col = 17
        if is_sit:
            extra_sit = [
                (8, 18, "Attachment Passed"),
                (8, 19, "Progress Per Feature (LMS)"),
                (8, 20, "Progress Per Feature (Android)"),
                (8, 21, "Progress Per Feature (iOs)"),
                (8, 22, "Progress Per Feature"),
            ]
            for _, c_idx, _ in extra_sit:
                ws.merge_cells(start_row=8, start_column=c_idx, end_row=9, end_column=c_idx)
            base_headers.extend(extra_sit)
            max_col = 22

        for r_idx, c_idx, label in base_headers:
            cell = ws.cell(r_idx, c_idx, value=label)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

        for r in range(7, 10):
            for c in range(1, max_col + 1):
                cell = ws.cell(r, c)
                if r >= 8 or c <= 4:
                    cell.fill = header_fill
                    cell.font = header_font
                cell.border = cell_border

        ws.row_dimensions[6].height = 24
        ws.row_dimensions[7].height = 22
        ws.row_dimensions[8].height = 22
        ws.row_dimensions[9].height = 20

    # =========================================================================
    # SHEETS 3..N: SIT <Role> (Grouped per Role, matching SIT Trainer / SIT Trainee)
    # =========================================================================
    grouped_tcs: dict[str, list[TestCaseItem]] = defaultdict(list)
    for tc in report.test_cases:
        role_key = (tc.role or "ADMIN").strip().upper()
        grouped_tcs[role_key].append(tc)
    if not grouped_tcs:
        grouped_tcs["ADMIN"] = []

    uat_links: list[tuple[str, int, TestCaseItem]] = []

    for role_key, role_tcs in grouped_tcs.items():
        sheet_title = _safe_sheet_title(role_key)
        ws_sit = wb.create_sheet(sheet_title)
        write_scenario_header(ws_sit, "System Integration Test", "E2E UI Test", is_sit=True)

        # Group consecutive rows by user_story for vertical merging & per-feature progress
        row_cursor = 10
        story_spans: list[tuple[int, int]] = []
        idx = 0
        while idx < len(role_tcs):
            tc_first = role_tcs[idx]
            story_label = format_user_story(tc_first)
            span_start = row_cursor
            ac_num = 1
            while idx < len(role_tcs) and format_user_story(role_tcs[idx]) == story_label:
                tc = role_tcs[idx]
                ac_text = (tc.acceptance_criteria or tc.title or "").strip()
                if not re.match(r"^\d+\.", ac_text):
                    ac_text = f"{ac_num}. {ac_text}"
                step_lms = format_sit_steps(tc)
                step_mob = (tc.steps_mobile or "").strip() or step_lms
                exp_text = format_sit_expected(tc, ac_num)
                st_lms = map_test_status_to_sit(tc.status_lms or tc.status)
                st_and = map_test_status_to_sit(tc.status_android or "Not Tested in this platform")
                st_ios = map_test_status_to_sit(tc.status_ios or "Not Tested in this platform")
                ev = extract_test_case_evidence(tc)
                ev_cell = format_evidence_cell(ev, "Buka Evidence")

                ws_sit.merge_cells(start_row=row_cursor, start_column=6, end_row=row_cursor, end_column=8)
                ws_sit.merge_cells(start_row=row_cursor, start_column=9, end_row=row_cursor, end_column=12)

                ws_sit.cell(row_cursor, 1, value=story_label)
                ws_sit.cell(row_cursor, 2, value=tc.module)
                ws_sit.cell(row_cursor, 3, value=role_key)
                ws_sit.cell(row_cursor, 4, value=ac_text)
                ws_sit.cell(row_cursor, 5, value=step_lms)
                ws_sit.cell(row_cursor, 6, value=step_mob)
                ws_sit.cell(row_cursor, 9, value=exp_text)
                ws_sit.cell(row_cursor, 13, value=st_lms)
                ws_sit.cell(row_cursor, 14, value=st_and)
                ws_sit.cell(row_cursor, 15, value=st_ios)
                ws_sit.cell(row_cursor, 16, value=tc.notes or "")
                ws_sit.cell(row_cursor, 17, value=tc.pic_test or meta.qa_pic)
                ws_sit.cell(row_cursor, 18, value=ev_cell)

                for c_idx in range(1, 23):
                    cell = ws_sit.cell(row_cursor, c_idx)
                    cell.font = body_font
                    cell.border = cell_border
                    cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)

                for c_idx, st_val in ((13, st_lms), (14, st_and), (15, st_ios)):
                    style_badge(ws_sit.cell(row_cursor, c_idx), st_val)
                if ev_cell.startswith("=HYPERLINK"):
                    ws_sit.cell(row_cursor, 18).font = link_font

                ws_sit.row_dimensions[row_cursor].height = calculate_row_height(
                    [story_label, tc.module, ac_text, step_lms, exp_text],
                    [28, 18, 28, 40, 44],
                )
                uat_links.append((sheet_title, row_cursor, tc))
                row_cursor += 1
                ac_num += 1
                idx += 1

            span_end = row_cursor - 1
            story_spans.append((span_start, span_end))
            ws_sit.cell(
                span_start,
                19,
                value=f'=ROUND(((COUNTIF(M{span_start}:M{span_end},"PASSED*"))/COUNTA(M{span_start}:M{span_end}))*100,0)&"%"',
            )
            ws_sit.cell(
                span_start,
                20,
                value=f'=ROUND(((COUNTIF(N{span_start}:N{span_end},"PASSED*"))/COUNTA(N{span_start}:N{span_end}))*100,0)&"%"',
            )
            ws_sit.cell(
                span_start,
                21,
                value=f'=ROUND(((COUNTIF(O{span_start}:O{span_end},"PASSED*"))/COUNTA(O{span_start}:O{span_end}))*100,0)&"%"',
            )
            ws_sit.cell(
                span_start,
                22,
                value=f'=ROUND((VALUE(S{span_start})+VALUE(T{span_start})+VALUE(U{span_start}))/3*100,1)&"%"',
            )
            for c_prog in (19, 20, 21, 22):
                cell = ws_sit.cell(span_start, c_prog)
                cell.font = bold_font
                cell.alignment = Alignment(horizontal="center", vertical="center")
            if span_end > span_start:
                for col_merge in (1, 2, 3, 19, 20, 21, 22):
                    ws_sit.merge_cells(
                        start_row=span_start,
                        start_column=col_merge,
                        end_row=span_end,
                        end_column=col_merge,
                    )

        end_row_dv = max(row_cursor - 1, 10)
        _add_list_validation(ws_sit, SIT_ROLES, f"C10:C{end_row_dv}")
        _add_list_validation(ws_sit, SIT_STATUSES, f"M10:O{end_row_dv}")

        sit_widths = [30, 18, 16, 30, 42, 14, 14, 14, 12, 12, 12, 12, 18, 18, 18, 22, 16, 22, 15, 15, 15, 15]
        for c_idx, w in enumerate(sit_widths, start=1):
            ws_sit.column_dimensions[get_column_letter(c_idx)].width = w
        ws_sit.freeze_panes = "A10"

    # =========================================================================
    # POPULATE SHEET 2: UAT (Dynamically linked to SIT sheets via Excel formulas!)
    # =========================================================================
    write_scenario_header(ws_uat, "User Acceptance Test", "E2E UI Acceptance Test", is_sit=False)
    for uat_idx, (sit_sheet, sit_row, tc) in enumerate(uat_links, start=10):
        ref_sheet = f"'{sit_sheet}'"
        ws_uat.merge_cells(start_row=uat_idx, start_column=6, end_row=uat_idx, end_column=8)
        ws_uat.merge_cells(start_row=uat_idx, start_column=9, end_row=uat_idx, end_column=12)

        ws_uat.cell(uat_idx, 1, value=f"={ref_sheet}!A{sit_row}")
        ws_uat.cell(uat_idx, 2, value=f"={ref_sheet}!B{sit_row}")
        ws_uat.cell(uat_idx, 3, value=f"={ref_sheet}!C{sit_row}")
        ws_uat.cell(uat_idx, 4, value=f"={ref_sheet}!D{sit_row}")
        ws_uat.cell(uat_idx, 5, value=f"={ref_sheet}!E{sit_row}")
        ws_uat.cell(uat_idx, 6, value=f"={ref_sheet}!F{sit_row}")
        ws_uat.cell(uat_idx, 9, value=f"={ref_sheet}!I{sit_row}")

        st_lms = map_test_status_to_sit(tc.status_lms or tc.status)
        st_and = map_test_status_to_sit(tc.status_android or "Not Tested in this platform")
        st_ios = map_test_status_to_sit(tc.status_ios or "Not Tested in this platform")
        ws_uat.cell(uat_idx, 13, value=st_lms)
        ws_uat.cell(uat_idx, 14, value=st_and)
        ws_uat.cell(uat_idx, 15, value=st_ios)
        ws_uat.cell(uat_idx, 16, value=f"={ref_sheet}!P{sit_row}")
        ws_uat.cell(uat_idx, 17, value=summarize_actual_result(tc))

        for c_idx in range(1, 18):
            cell = ws_uat.cell(uat_idx, c_idx)
            cell.font = body_font
            cell.border = cell_border
            cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)

        for c_idx, st_val in ((13, st_lms), (14, st_and), (15, st_ios)):
            style_badge(ws_uat.cell(uat_idx, c_idx), st_val)

        ws_uat.row_dimensions[uat_idx].height = calculate_row_height(
            [format_user_story(tc), tc.title, format_sit_steps(tc), summarize_actual_result(tc)],
            [30, 30, 42, 30],
        )

    uat_end_dv = max(10 + len(uat_links) - 1, 10)
    _add_list_validation(ws_uat, SIT_ROLES, f"C10:C{uat_end_dv}")
    _add_list_validation(ws_uat, SIT_STATUSES, f"M10:O{uat_end_dv}")
    uat_widths = [30, 18, 16, 30, 42, 14, 14, 14, 12, 12, 12, 12, 18, 18, 18, 22, 32]
    for c_idx, w in enumerate(uat_widths, start=1):
        ws_uat.column_dimensions[get_column_letter(c_idx)].width = w
    ws_uat.freeze_panes = "A10"

    # =========================================================================
    # SHEET: Formula (General Formula Glossary + Analytics Widget Audit)
    # =========================================================================
    ws_form = wb.create_sheet("Formula")
    ws_form["C2"] = "General Formula"
    ws_form.merge_cells("E2:G2")
    ws_form["E2"] = "Description / Example formula"
    ws_form["H2"] = "Role Notes"
    for c_idx in (3, 5, 6, 7, 8):
        ws_form.cell(2, c_idx).fill = header_fill
        ws_form.cell(2, c_idx).font = header_font
        ws_form.cell(2, c_idx).border = cell_border
    ws_form.row_dimensions[2].height = 24

    gen_row = 3
    for gf in report.general_formulas:
        ws_form.merge_cells(start_row=gen_row, start_column=5, end_row=gen_row, end_column=7)
        ws_form.cell(gen_row, 3, value=gf.name).font = bold_font
        ws_form.cell(gen_row, 5, value=gf.description_example).font = body_font
        ws_form.cell(gen_row, 8, value=gf.role_note).font = body_font
        for c_idx in (3, 5, 6, 7, 8):
            ws_form.cell(gen_row, c_idx).border = cell_border
            ws_form.cell(gen_row, c_idx).alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
        ws_form.row_dimensions[gen_row].height = calculate_row_height(
            [gf.name, gf.description_example, gf.role_note], [26, 60, 30]
        )
        gen_row += 1

    table_start = max(gen_row + 1, 10)
    form_headers = [
        (2, "User"),
        (3, "Page"),
        (4, "Link"),
        (5, "Value"),
        (6, "Type"),
        (7, "Description"),
        (8, "Checking by QA"),
        (9, "Notes"),
        (10, "Formula from BE"),
        (11, "API"),
    ]
    for c_idx, label in form_headers:
        cell = ws_form.cell(table_start, c_idx, value=label)
        cell.fill = header_fill
        cell.font = header_font
        cell.border = cell_border
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws_form.row_dimensions[table_start].height = 26

    f_cursor = table_start + 1
    for fc in report.formula_checks:
        vals = [
            fc.user, fc.page, fc.link, fc.value, fc.widget_type,
            fc.description, fc.checked_by_qa, fc.notes, fc.formula_from_be, fc.api,
        ]
        for offset, val in enumerate(vals):
            cell = ws_form.cell(f_cursor, 2 + offset, value=val)
            cell.font = body_font
            cell.border = cell_border
            cell.alignment = Alignment(
                horizontal="center" if offset in (4, 6) else "left",
                vertical="top",
                wrap_text=True,
            )
            if offset == 6:
                style_badge(cell, "Passed" if val else "Failed")
        ws_form.row_dimensions[f_cursor].height = calculate_row_height(
            [fc.page, fc.value, fc.description, fc.notes, fc.api], [26, 22, 34, 24, 34]
        )
        f_cursor += 1

    f_end_dv = max(f_cursor - 1, table_start + 1)
    _add_list_validation(ws_form, FORMULA_ROLES, f"B{table_start + 1}:B{f_end_dv}")
    _add_list_validation(ws_form, FORMULA_TYPES, f"F{table_start + 1}:F{f_end_dv}")
    form_widths = [4, 14, 28, 22, 24, 14, 36, 16, 26, 28, 36]
    for c_idx, w in enumerate(form_widths, start=1):
        ws_form.column_dimensions[get_column_letter(c_idx)].width = w

    # =========================================================================
    # SHEET: Reporting Bugs (Exact 21 columns B..V + Executive KPI Panel Y..AN)
    # =========================================================================
    ws_bug = wb.create_sheet("Reporting Bugs")
    bug_headers = [
        "No", "User", "Platform", "User Story", "Feature", "Description",
        "Expected Result", "Attachment Passed", "Attachment Failed", "Assignee Dev",
        "Status", "Priority", "Up", "ENV", "Notes", "Finding at", "Created by",
        "Created at", "Estimate Finish", "Dev Done Date", "Dev Lead Time (Hour)",
    ]
    for offset, label in enumerate(bug_headers):
        cell = ws_bug.cell(3, 2 + offset, value=label)
        cell.fill = header_fill
        cell.font = header_font
        cell.border = cell_border
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws_bug.row_dimensions[3].height = 28

    for idx, bug in enumerate(report.bugs, start=1):
        r = 3 + idx
        prio = normalize_priority_label(bug.priority, bug.severity)
        created_dt = parse_excel_datetime(bug.created_at)
        done_dt = parse_excel_datetime(bug.dev_done_date)
        est_dt = parse_excel_datetime(bug.estimate_finish)

        desc_text = (bug.actual or "").strip()
        if bug.title and bug.title.lower() not in desc_text.lower():
            desc_text = f"{bug.title}\n{desc_text}".strip() if desc_text else bug.title
        if bug.steps and "Step" not in desc_text and "1." not in desc_text:
            desc_text = f"{desc_text}\n\nSteps:\n{bug.steps}"

        att_pass = format_evidence_cell(bug.attachment_passed, "Buka Bukti Passed")
        att_fail = format_evidence_cell(bug.evidence, "Buka Bukti Failed")
        lead_formula = f'=IF(AND(ISNUMBER(U{r}),ISNUMBER(S{r}),ROUND((U{r}-S{r})*24,2)>0),ROUND((U{r}-S{r})*24,2),"Not Yet")'

        row_vals = [
            idx,
            bug.user_role or ("Admin" if bug.auth_mode == "authenticated" else "All User"),
            bug.platform or "LMS",
            bug.user_story or bug.id,
            bug.module,
            desc_text,
            bug.expected,
            att_pass,
            att_fail,
            bug.assignee_dev or "",
            bug.bug_status or "New",
            prio,
            bug.up_wave or meta.release_wave,
            bug.env or meta.env,
            bug.notes or "",
            bug.finding_at or "Internal QA",
            bug.created_by or meta.qa_pic,
            created_dt,
            est_dt,
            done_dt,
            lead_formula,
        ]
        for offset, val in enumerate(row_vals):
            c_idx = 2 + offset
            cell = ws_bug.cell(r, c_idx, value=val)
            cell.font = body_font
            cell.border = cell_border
            cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
            if r % 2 == 1:
                cell.fill = zebra_fill
            if c_idx in (2, 12, 13, 14, 15, 22):
                cell.alignment = Alignment(horizontal="center", vertical="top", wrap_text=True)
            if c_idx in (9, 10) and isinstance(val, str) and val.startswith("=HYPERLINK"):
                cell.font = link_font
            if c_idx in (12, 13):
                style_badge(cell, str(val))
            if c_idx in (19, 20, 21) and isinstance(val, datetime):
                cell.number_format = "yyyy-mm-dd hh:mm:ss"

        ws_bug.row_dimensions[r].height = calculate_row_height(
            [bug.module, desc_text, bug.expected, bug.notes], [22, 42, 34, 24]
        )

    bug_end_dv = max(3 + len(report.bugs), 4)
    _add_list_validation(ws_bug, BUG_USER_ROLES, f"C4:C{bug_end_dv}")
    _add_list_validation(ws_bug, BUG_PLATFORMS, f"D4:D{bug_end_dv}")
    _add_list_validation(ws_bug, BUG_STATUSES, f"L4:L{bug_end_dv}")
    _add_list_validation(ws_bug, BUG_PRIORITIES, f"M4:M{bug_end_dv}")
    _add_list_validation(ws_bug, BUG_UP_WAVES, f"N4:N{bug_end_dv}")
    _add_list_validation(ws_bug, BUG_ENVS, f"O4:O{bug_end_dv}")
    _add_list_validation(ws_bug, BUG_FINDING_AT, f"Q4:Q{bug_end_dv}")

    # Right-side Live Executive KPI Panel (Cols Y..AN matching Docs Scenario.xlsx)
    kpi_status_cols = [
        (25, "New"),
        (26, "On-Progress"),
        (27, "Dev Done"),
        (28, "Ready to test"),
        (29, "On Testing"),
        (30, "Not Bug"),
        (31, "Done"),
        (32, "Need Confirm Client"),
        (33, "Failed"),
        (34, "Reject"),
    ]
    for col_idx, status_label in kpi_status_cols:
        col_let = get_column_letter(col_idx)
        c_h = ws_bug.cell(3, col_idx, value=status_label)
        c_h.fill = header_fill
        c_h.font = header_font
        c_h.border = cell_border
        c_h.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

        c_v = ws_bug.cell(4, col_idx, value=f'=COUNTIF($L$4:$L$2000,${col_let}3)')
        c_v.fill = kpi_fill
        c_v.font = bold_font
        c_v.border = cell_border
        c_v.alignment = Alignment(horizontal="center", vertical="center")

    ws_bug.cell(3, 35, value="TOTAL").fill = header_fill
    ws_bug.cell(3, 35).font = header_font
    ws_bug.cell(3, 35).border = cell_border
    ws_bug.cell(4, 35, value="=SUM(Y4:AH4)").font = bold_font
    ws_bug.cell(4, 35).fill = kpi_fill
    ws_bug.cell(4, 35).border = cell_border

    ws_bug.cell(3, 37, value="Avg. Dev Lead Time").fill = header_fill
    ws_bug.cell(3, 37).font = header_font
    ws_bug.cell(3, 37).border = cell_border
    ws_bug.cell(4, 37, value='=IFERROR(ROUND(AVERAGEIF(V:V,">0"),2),0)').font = bold_font
    ws_bug.cell(4, 37).fill = kpi_fill
    ws_bug.cell(4, 37).border = cell_border

    ws_bug.cell(3, 39, value="Ready to test end user").fill = header_fill
    ws_bug.cell(3, 39).font = header_font
    ws_bug.cell(3, 39).border = cell_border
    ws_bug.cell(3, 40, value="Ready to test admin").fill = header_fill
    ws_bug.cell(3, 40).font = header_font
    ws_bug.cell(3, 40).border = cell_border

    ws_bug.cell(4, 38, value="All").font = bold_font
    ws_bug.cell(4, 39, value="=AB4-AN4").font = bold_font
    ws_bug.cell(4, 40, value='=COUNTIFS($L$4:$L$2000,$AB3,$C$4:$C$2000,"Admin")').font = bold_font
    apply_border_range(ws_bug, 4, 38, 4, 40)

    for w_idx, wave in enumerate(BUG_UP_WAVES, start=5):
        ws_bug.cell(w_idx, 24, value=wave).font = bold_font
        ws_bug.cell(w_idx, 25, value=f'=COUNTIFS($L$4:$L$2000,$Y3,$N$4:$N$2000,"{wave}")').border = cell_border
        ws_bug.cell(w_idx, 27, value=wave).font = bold_font
        ws_bug.cell(w_idx, 28, value=f'=COUNTIFS($L$4:$L$2000,$AB3,$N$4:$N$2000,"{wave}")').border = cell_border
        ws_bug.cell(w_idx, 38, value=wave).font = bold_font
        ws_bug.cell(w_idx, 39, value=f"=AB{w_idx}-AN{w_idx}").border = cell_border
        ws_bug.cell(
            w_idx,
            40,
            value=f'=COUNTIFS($L$4:$L$2000,$AB3,$C$4:$C$2000,"Admin",$N$4:$N$2000,"{wave}")',
        ).border = cell_border

    bug_col_widths = {
        1: 3, 2: 6, 3: 13, 4: 15, 5: 14, 6: 24, 7: 44, 8: 36, 9: 22, 10: 22,
        11: 22, 12: 18, 13: 11, 14: 12, 15: 11, 16: 24, 17: 16, 18: 16,
        19: 20, 20: 16, 21: 20, 22: 16,
    }
    for c_idx, w in bug_col_widths.items():
        ws_bug.column_dimensions[get_column_letter(c_idx)].width = w
    for c_idx in range(24, 41):
        ws_bug.column_dimensions[get_column_letter(c_idx)].width = 14
    ws_bug.freeze_panes = "B4"

    # =========================================================================
    # SHEET: Log Activity (RBAC & Audit CRUD Matrix)
    # =========================================================================
    ws_log = wb.create_sheet("Log Activity")
    ws_log["B1"] = "LOG ACTIVITY"
    ws_log["B1"].font = section_font
    ws_log.merge_cells("B2:B3")
    ws_log.merge_cells("C2:C3")
    ws_log.merge_cells("D2:D3")
    ws_log.merge_cells("E2:H2")
    ws_log.merge_cells("J2:M2")

    ws_log["B2"], ws_log["C2"], ws_log["D2"] = "User", "Menu", "Sub Menu"
    ws_log["E2"], ws_log["J2"] = "Action", "BE & FE TESTED"
    for offset, crud in enumerate(("Read", "Create", "Delete", "Update")):
        ws_log.cell(3, 5 + offset, value=crud)
        ws_log.cell(3, 10 + offset, value=crud)

    for r in (2, 3):
        for c in list(range(2, 9)) + list(range(10, 14)):
            cell = ws_log.cell(r, c)
            cell.fill = header_fill
            cell.font = header_font
            cell.border = cell_border
            cell.alignment = Alignment(horizontal="center", vertical="center")
    ws_log.row_dimensions[2].height = 22
    ws_log.row_dimensions[3].height = 20

    for idx, item in enumerate(report.log_activities, start=4):
        ws_log.cell(idx, 2, value=item.user)
        ws_log.cell(idx, 3, value=item.menu)
        ws_log.cell(idx, 4, value=item.sub_menu)
        exp_flags = (item.exp_read, item.exp_create, item.exp_delete, item.exp_update)
        tst_flags = (item.tested_read, item.tested_create, item.tested_delete, item.tested_update)
        for offset in range(4):
            c_exp = ws_log.cell(idx, 5 + offset, value=exp_flags[offset])
            c_tst = ws_log.cell(idx, 10 + offset, value=tst_flags[offset])
            c_exp.alignment = Alignment(horizontal="center", vertical="center")
            c_tst.alignment = Alignment(horizontal="center", vertical="center")
            if exp_flags[offset] and not tst_flags[offset]:
                c_tst.fill = mismatch_fill
                c_tst.font = Font(name="Calibri", size=10, bold=True, color="991B1B")
            else:
                c_tst.font = body_font
            c_exp.font = body_font
        for c in list(range(2, 9)) + list(range(10, 14)):
            ws_log.cell(idx, c).border = cell_border
        ws_log.row_dimensions[idx].height = 22

    log_end_dv = max(3 + len(report.log_activities), 4)
    _add_list_validation(ws_log, FORMULA_ROLES, f"B4:B{log_end_dv}")
    log_widths = {2: 14, 3: 24, 4: 24, 5: 10, 6: 10, 7: 10, 8: 10, 9: 3, 10: 10, 11: 10, 12: 10, 13: 10}
    for c_idx, w in log_widths.items():
        ws_log.column_dimensions[get_column_letter(c_idx)].width = w
    ws_log.freeze_panes = "B4"

    # =========================================================================
    # SHEET: List Missed Requirement (Gap Scope + Taiga Ref)
    # =========================================================================
    ws_miss = wb.create_sheet("List Missed Requirement")
    miss_headers = [
        "No", "User", "Platform", "Feature", "Description", "Expected Result",
        "Attachment Passed", "Attachment Failed", "Assignment Dev", "Status",
        "Priority", "Notes", "Created by", "Created at", "Estimate Finish",
        "Dev Done Date", "Taiga Ref",
    ]
    for offset, label in enumerate(miss_headers):
        cell = ws_miss.cell(2, 2 + offset, value=label)
        cell.fill = header_fill
        cell.font = header_font
        cell.border = cell_border
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws_miss.row_dimensions[2].height = 26

    for idx, mr in enumerate(report.missed_requirements, start=1):
        r = 2 + idx
        row_vals = [
            idx, mr.user, mr.platform, mr.feature, mr.description, mr.expected_result,
            format_evidence_cell(mr.attachment_passed, "Buka Bukti Passed"),
            format_evidence_cell(mr.attachment_failed, "Buka Bukti Failed"),
            mr.assignment_dev, mr.status, mr.priority, mr.notes,
            mr.created_by or meta.qa_pic,
            parse_excel_datetime(mr.created_at),
            parse_excel_datetime(mr.estimate_finish),
            parse_excel_datetime(mr.dev_done_date),
            format_evidence_cell(mr.taiga_ref, mr.taiga_ref) if mr.taiga_ref else "",
        ]
        for offset, val in enumerate(row_vals):
            c_idx = 2 + offset
            cell = ws_miss.cell(r, c_idx, value=val)
            cell.font = body_font
            cell.border = cell_border
            cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
            if c_idx in (11, 12):
                style_badge(cell, str(val))
            if isinstance(val, str) and val.startswith("=HYPERLINK"):
                cell.font = link_font
            if isinstance(val, datetime):
                cell.number_format = "yyyy-mm-dd hh:mm:ss"
        ws_miss.row_dimensions[r].height = calculate_row_height(
            [mr.feature, mr.description, mr.expected_result, mr.notes], [22, 38, 34, 24]
        )

    miss_end_dv = max(2 + len(report.missed_requirements), 3)
    _add_list_validation(ws_miss, ("All User", "Admin", "MT", "Trainer", "Trainee"), f"C3:C{miss_end_dv}")
    _add_list_validation(ws_miss, BUG_PLATFORMS, f"D3:D{miss_end_dv}")
    _add_list_validation(ws_miss, MISSED_REQ_STATUSES, f"K3:K{miss_end_dv}")
    _add_list_validation(ws_miss, BUG_PRIORITIES, f"L3:L{miss_end_dv}")
    miss_widths = [3, 6, 13, 15, 24, 38, 34, 20, 20, 20, 16, 11, 24, 16, 20, 16, 20, 32]
    for c_idx, w in enumerate(miss_widths, start=1):
        ws_miss.column_dimensions[get_column_letter(c_idx)].width = w
    ws_miss.freeze_panes = "B3"

    # =========================================================================
    # SHEET: Performance (Preserved Guarded k6 Load Testing Sheet)
    # =========================================================================
    ws_perf = wb.create_sheet("Performance")
    perf_col_widths = [30, 12, 16, 16, 15, 22, 12, 12, 44]

    def write_section_banner(ws, row_idx: int, title: str, max_col: int) -> None:
        ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=max_col)
        for col_idx in range(1, max_col + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            cell.fill = section_fill
            cell.border = cell_border
        banner = ws.cell(row=row_idx, column=1, value=title)
        banner.font = section_font
        banner.alignment = Alignment(horizontal="left", vertical="center")
        ws.row_dimensions[row_idx].height = 24

    ws_perf["A1"] = f"GUARDED PERFORMANCE TEST (k6) — {report.target_url}"
    ws_perf["A1"].font = Font(name="Calibri", size=14, bold=True, color="0F172A")
    ws_perf.row_dimensions[1].height = 26

    perf = report.performance
    total_perf_cols = len(perf_col_widths)
    cursor_row = 3
    write_section_banner(ws_perf, cursor_row, "BLOK 1 — KESIMPULAN PENGUJIAN", total_perf_cols)
    cursor_row += 1

    ws_perf.merge_cells(start_row=cursor_row, start_column=2, end_row=cursor_row, end_column=total_perf_cols)
    for col_idx in range(1, total_perf_cols + 1):
        c = ws_perf.cell(row=cursor_row, column=col_idx)
        c.fill = header_fill
        c.font = header_font
        c.border = cell_border
    ws_perf.cell(row=cursor_row, column=1, value="Parameter")
    ws_perf.cell(row=cursor_row, column=2, value="Ringkasan Hasil")
    ws_perf.row_dimensions[cursor_row].height = 24
    cursor_row += 1

    if perf is not None:
        load_pattern = "Ramping (20%/60%/20%)" if perf.vus > 50 else "Konstan"
        exec_summary_rows = [
            ("Status Akhir", perf.status, True),
            ("Konfigurasi Beban", f"{perf.vus} VUs | {perf.duration_sec} detik | Pola {load_pattern}", False),
            ("Waktu Eksekusi (UTC)", perf.executed_at or "-", False),
            ("Ringkasan Diagnostik", perf.bottleneck_summary or "-", False),
        ]
    else:
        exec_summary_rows = [
            ("Status Akhir", "Pending", True),
            ("Konfigurasi Beban", "Belum dijalankan (Batas maks 1000 VUs, 120 detik)", False),
            ("Waktu Eksekusi (UTC)", "-", False),
            ("Ringkasan Diagnostik", "Guarded Performance Test (k6) belum dijalankan.", False),
        ]

    for label, val, is_badge in exec_summary_rows:
        ws_perf.merge_cells(start_row=cursor_row, start_column=2, end_row=cursor_row, end_column=total_perf_cols)
        apply_border_range(ws_perf, cursor_row, 1, cursor_row, total_perf_cols)
        ws_perf.cell(cursor_row, 1, value=label).font = bold_font
        v_cell = ws_perf.cell(cursor_row, 2, value=val)
        v_cell.font = body_font
        v_cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        if is_badge:
            style_badge(v_cell, str(val))
        ws_perf.row_dimensions[cursor_row].height = 24
        cursor_row += 1

    routes = perf.routes if perf is not None else []
    if routes:
        cursor_row += 1
        write_section_banner(ws_perf, cursor_row, "BLOK 2 — BREAKDOWN DETAIL PER ENDPOINT", total_perf_cols)
        cursor_row += 1
        route_header_row = cursor_row
        for col_idx, header in enumerate(
            ["Path", "Hits", "TTFB P95 (ms)", "Total P95 (ms)", "Avg Size (KB)", "HTTP Statuses", "Error (%)", "Status", "Indikasi Penyebab"],
            start=1,
        ):
            cell = ws_perf.cell(route_header_row, col_idx, value=header)
            cell.fill = header_fill
            cell.font = header_font
            cell.border = cell_border
        cursor_row += 1
        for route in routes:
            row_vals = [
                route.path, route.hits, route.ttfb_p95_ms, route.p95_ms, route.avg_kb,
                format_status_breakdown(route.status_breakdown), route.error_rate,
                route.status, route.diagnostic_reason or "-",
            ]
            for col_idx, val in enumerate(row_vals, start=1):
                c = ws_perf.cell(cursor_row, col_idx, value=val)
                c.font = body_font
                c.border = cell_border
                if col_idx == 8:
                    style_badge(c, str(val))
            cursor_row += 1
        route_end_row = cursor_row - 1
        perf_bar = BarChart()
        perf_bar.type = "bar"
        perf_bar.title = "Perbandingan Total P95 (ms) per Endpoint"
        perf_bar.add_data(Reference(ws_perf, min_col=4, min_row=route_header_row, max_row=route_end_row), titles_from_data=True)
        perf_bar.set_categories(Reference(ws_perf, min_col=1, min_row=route_header_row + 1, max_row=route_end_row))
        perf_bar.dataLabels = DataLabelList()
        perf_bar.dataLabels.showVal = True
        perf_bar.legend = None
        perf_bar.width = 22
        perf_bar.height = 10
        ws_perf.add_chart(perf_bar, f"A{route_end_row + 2}")

    for idx, width in enumerate(perf_col_widths, start=1):
        ws_perf.column_dimensions[get_column_letter(idx)].width = width
    ws_perf.freeze_panes = "A2"

    wb.save(output_path)


def create_mock_report() -> ReconReport:
    return ReconReport(
        target_url="https://staging.example-lms.app",
        metadata=ProjectMetadata(
            uat_number="UAT-2026-001",
            client_name="Demo Client - Web & Mobile",
            project_name="Platform Optimization",
            env="Staging",
            env_dev=True,
            env_staging=True,
            env_prod=False,
            env_dev_date="2026-12-15",
            env_staging_date="2026-12-18",
            release_wave="Up 1 W 1",
            qa_pic="QA Team",
            pb_link="https://tracker.example.com/project/demo-app/backlog",
            figma_link="https://www.figma.com/file/demo-lms-ui",
            link_staging="https://staging.example-lms.app",
            link_dev="https://dev.example-lms.app",
        ),
        test_cases=[
            TestCaseItem(
                id="CN-001",
                module="Nudging",
                test_type="Positive",
                title="See and hide count home nudging for Class",
                user_story="CN-001- As a Trainer, I want to see count and hide Home Nudging",
                role="TRAINER",
                acceptance_criteria="1. See and hide count home nudging for Class",
                pre_condition="Sebagai Trainer, saya sudah menginputkan Class ketika membuat program",
                steps="Pre Conditions:\n( Sebagai Trainer, saya sudah menginputkan Class ketika membuat program )\n\nStep Conditions:\n( Masuk Sebagai Trainer )\n1. Klik More or Hide Nudging in Home",
                test_data="Class Notification > 0",
                expected="1. Trainer dapat melihat ringkasan jumlah home nudging untuk class notification yang belum terbaca :\n     1.i Tampilan disesuaikan dengan design figma\n     1.ii Nudging yang ditampilkan paling atas adalah nudging terbaru yang belum terbaca",
                actual="As Expected",
                status="Pass",
                status_lms="Passed",
                status_android="Passed",
                status_ios="Passed",
                pic_test="QA Team",
                source="Manual",
            ),
            TestCaseItem(
                id="CN-002",
                module="Nudging",
                test_type="Positive",
                title="See and hide count home nudging for Module",
                user_story="CN-001- As a Trainer, I want to see count and hide Home Nudging",
                role="TRAINER",
                acceptance_criteria="2. See and hide count home nudging for Module",
                pre_condition="Sebagai Trainer, saya sudah menginputkan Module ketika membuat program",
                steps="Pre Conditions:\n( Sebagai Trainer, saya sudah menginputkan Module ketika membuat program )\n\nStep Conditions:\n( Masuk Sebagai Trainer )\n1. Klik More or Hide Nudging in Home",
                test_data="Module Notification > 0",
                expected="2. Trainer dapat melihat ringkasan jumlah home nudging untuk module notification :\n     2.i Tampilan disesuaikan dengan design figma",
                actual="As Expected",
                status="Pass",
                status_lms="Passed",
                status_android="In Testing",
                status_ios="Not Yet Testing",
                pic_test="QA Team",
                source="Manual",
            ),
            TestCaseItem(
                id="CN-003",
                module="Nudging",
                test_type="Positive",
                title="See and hide count home nudging for Class",
                user_story="CN-002- As a Trainee, I want to see count and hide Home Nudging",
                role="TRAINEE",
                acceptance_criteria="1. See and hide count home nudging for Class",
                pre_condition="Sebagai Trainee, saya sudah terdaftar pada program aktif",
                steps="Pre Conditions:\n( Sebagai Trainee, saya sudah terdaftar pada program aktif )\n\nStep Conditions:\n( Masuk Sebagai Trainee )\n1. Klik More or Hide Nudging in Home",
                test_data="Class Notification > 0",
                expected="1. Trainee dapat melihat ringkasan jumlah home nudging untuk class notification :\n     1.i Tampilan disesuaikan dengan design figma",
                actual="As Expected",
                status="Pass",
                status_lms="Passed",
                status_android="Passed",
                status_ios="Passed",
                pic_test="QA Team",
                source="Manual",
            ),
        ],
        bugs=[
            BugItem(
                id="BUG-001",
                module="Trainer - edit detail profile",
                title="Validation max 2mb tidak terpenuhi pada upload profile picture",
                severity="High",
                priority="High",
                steps="1. Login sebagai Trainer\n2. Buka Edit Profile\n3. Upload gambar > 2MB",
                expected="Trainer dapat merubah profile picture dengan maksimal ukuran file 2MB",
                actual="Untuk change profile picture, validation max 2mb tidak terpenuhi, masih bisa upload > 2mb.",
                evidence="https://drive.google.com/drive/folders/demo-failed",
                attachment_passed="https://drive.google.com/file/d/demo-passed",
                source="Manual",
                auth_mode="authenticated",
                user_role="Trainer",
                platform="LMS",
                user_story="SB046",
                assignee_dev="FE Syahidul Akbar",
                bug_status="Done",
                up_wave="Up 1 W 1",
                env="Staging",
                finding_at="Regresi",
                created_by="QA Team",
                created_at="2026-12-16 14:20:00",
                dev_done_date="2026-12-17 15:59:00",
            ),
        ],
        general_formulas=[
            GeneralFormulaItem(
                name="Module Open Rate & Progress Bar",
                description_example="min.readingtime per page = read_time / total_page\nmodule_open_rate = SUM(progress percentage per page)",
                role_note="trainer = avg open rate trainee enrolled; trainee = avg open rate pribadi",
            ),
        ],
        formula_checks=[
            FormulaCheckItem(
                user="Admin",
                page="Main Dashboard - Platform Live Statistic",
                value="Passing Rate",
                widget_type="Card",
                description="avg passing rate semua trainee",
                checked_by_qa=False,
                notes="combine trainer dan trainee",
                api="/v1/report/dashboard-widget?roles=admin -> passing_rate",
            ),
        ],
        log_activities=[
            LogActivityItem(
                user="Admin", menu="Conference", sub_menu="",
                exp_read=True, exp_create=True, tested_read=True, tested_create=False,
            ),
            LogActivityItem(
                user="Admin", menu="Management", sub_menu="All User",
                exp_read=True, exp_create=True, exp_delete=True, exp_update=True,
                tested_read=True, tested_create=True, tested_delete=True, tested_update=True,
            ),
        ],
        missed_requirements=[
            MissedRequirementItem(
                id="MR-001",
                user="Trainer",
                platform="LMS",
                feature="End Class Summary",
                description="class conversation belum muncul pada end of class summary",
                expected_result="Trainer bisa melihat class conversation saat live class berlangsung di end class summary",
                status="Ready to test",
                priority="Medium",
                created_by="QA Team",
                created_at="2026-12-16 18:46:00",
                dev_done_date="2026-12-17 09:21:00",
                taiga_ref="https://tracker.example.com/project/demo-app/issue/1732",
            ),
        ],
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build Docs Scenario standard QA Excel report.")
    parser.add_argument("--input", default="output/raw_findings.json", help="Path input raw_findings.json.")
    parser.add_argument("--output", default="output/Manual_Testing_Report.xlsx", help="Path output file Excel.")
    parser.add_argument("--mock", action="store_true", help="Generate mock report covering all Docs Scenario sheets.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    out_path = Path(args.output)
    if args.mock:
        report = create_mock_report()
    else:
        in_path = Path(args.input)
        if not in_path.exists():
            raise FileNotFoundError(f"File temuan tidak ditemukan: {in_path}")
        report = ReconReport.model_validate_json(in_path.read_text(encoding="utf-8"))
    build_qa_report(report, out_path)
    print(f"Laporan Excel (Docs Scenario Standard) berhasil dibuat: {out_path.resolve()}", flush=True)


if __name__ == "__main__":
    main()
