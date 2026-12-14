import argparse
import math
from pathlib import Path
import re
import textwrap
from openpyxl import Workbook
from openpyxl.chart import BarChart, PieChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from src.models import BugItem, ReconReport, TestCaseItem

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
    direct = (tc.evidence or "").strip()
    if direct and direct.upper() != "N/A":
        return direct
    for pattern in (EVIDENCE_REF_PATTERN, EVIDENCE_PATH_PATTERN):
        match = pattern.search(tc.actual or "")
        if match:
            return match.group(1).rstrip(".,;)")
    return "N/A"


def format_evidence_cell(evidence: str) -> str:
    clean = (evidence or "").strip()
    if clean and clean.upper() != "N/A":
        return f'=HYPERLINK("{clean}", "Buka Screenshot")'
    return "N/A"


def summarize_actual_result(tc: TestCaseItem) -> str:
    text = (tc.actual or "").strip()
    if not text:
        return "Belum ada catatan hasil pengujian."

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

    if cleaned and not cleaned.endswith((".", "!", "?")):
        return cleaned
    return cleaned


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


def format_status_breakdown(breakdown: dict[str, int] | str | None) -> str:
    if not breakdown:
        return "-"
    if isinstance(breakdown, str):
        return breakdown.strip() or "-"
    parts = [f"{code}:{count}" for code, count in breakdown.items() if count]
    return ", ".join(parts) if parts else "-"


def calculate_row_height(row_values: list[object], col_widths: list[int]) -> float:
    max_lines = max(
        (estimate_wrapped_lines(val, width) for val, width in zip(row_values, col_widths)),
        default=1,
    )
    computed = math.ceil(max_lines * LINE_HEIGHT_PT + ROW_PADDING_PT)
    return max(MIN_ROW_HEIGHT_PT, min(computed, MAX_EXCEL_ROW_HEIGHT_PT))


def build_qa_report(report: ReconReport, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws_summary = wb.active
    ws_summary.title = "Summary"
    ws_tc = wb.create_sheet("Test Cases")
    ws_bug = wb.create_sheet("Bug Reports")
    ws_perf = wb.create_sheet("Performance")

    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    body_font = Font(name="Calibri", size=10, color="0F172A")
    link_font = Font(name="Calibri", size=10, color="0369A1", underline="single")
    thin_side = Side(border_style="thin", color="CBD5E1")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    badge_styles = {
        "Pass": ("DCFCE7", "166534"),
        "Fail": ("FEE2E2", "991B1B"),
        "Blocked": ("FEF3C7", "92400E"),
        "Pending": ("E2E8F0", "334155"),
        "High": ("FEE2E2", "991B1B"),
        "Medium": ("FEF3C7", "92400E"),
        "Low": ("DBEAFE", "1E40AF"),
    }

    def render_table(
        ws,
        headers: list[str],
        rows: list[list],
        col_widths: list[int],
        badge_col: int,
    ) -> None:
        ws.append(headers)
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            cell.border = cell_border
        ws.row_dimensions[1].height = 28

        for r_idx, row_data in enumerate(rows, start=2):
            ws.append(row_data)
            for c_idx, val in enumerate(row_data, start=1):
                cell = ws.cell(row=r_idx, column=c_idx)
                cell.font = body_font
                cell.border = cell_border
                cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
                if r_idx % 2 == 1:
                    cell.fill = zebra_fill

                text_val = str(val or "")
                if HYPERLINK_LABEL_PATTERN.match(text_val.strip()):
                    cell.font = link_font
                    cell.alignment = Alignment(horizontal="center", vertical="top", wrap_text=True)
                elif c_idx == badge_col and text_val in badge_styles:
                    bg_hex, fg_hex = badge_styles[text_val]
                    cell.fill = PatternFill(start_color=bg_hex, end_color=bg_hex, fill_type="solid")
                    cell.font = Font(name="Calibri", size=10, bold=True, color=fg_hex)
                    cell.alignment = Alignment(horizontal="center", vertical="top", wrap_text=True)

            ws.row_dimensions[r_idx].height = calculate_row_height(row_data, col_widths)

        for idx, width in enumerate(col_widths, start=1):
            ws.column_dimensions[get_column_letter(idx)].width = width

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(len(rows) + 1, 1)}"

    tc_headers = [
        "TC_ID", "Module", "Test_Type", "Test_Title",
        "Pre_Condition", "Test_Steps", "Test_Data",
        "Expected_Result", "Actual_Result", "Evidence", "Status", "Source",
    ]
    tc_status_col = 11
    tc_rows = [
        [
            tc.id, tc.module, tc.test_type, tc.title,
            tc.pre_condition, tc.steps, tc.test_data,
            tc.expected, summarize_actual_result(tc),
            format_evidence_cell(extract_test_case_evidence(tc)),
            tc.status, tc.source,
        ]
        for tc in report.test_cases
    ]
    render_table(
        ws_tc,
        tc_headers,
        tc_rows,
        [10, 20, 12, 30, 28, 44, 28, 32, 36, 18, 12, 13],
        badge_col=tc_status_col,
    )

    bug_headers = [
        "Bug_ID", "Module", "Bug_Title", "Severity", "Priority",
        "Steps_to_Reproduce", "Expected_Result", "Actual_Result", "Evidence",
        "Source", "Auth_Mode",
    ]
    bug_severity_col = 4
    bug_rows = [
        [
            bug.id, bug.module, bug.title, bug.severity, bug.priority,
            bug.steps, bug.expected, bug.actual, format_evidence_cell(bug.evidence),
            bug.source, bug.auth_mode,
        ]
        for bug in report.bugs
    ]
    render_table(
        ws_bug,
        bug_headers,
        bug_rows,
        [10, 20, 34, 12, 14, 44, 32, 42, 18, 13, 15],
        badge_col=bug_severity_col,
    )

    ws_summary["A1"] = f"QA EXECUTION SUMMARY — {report.target_url}"
    ws_summary["A1"].font = Font(name="Calibri", size=14, bold=True, color="0F172A")
    ws_summary.row_dimensions[1].height = 26

    tc_end_row = max(len(tc_rows) + 1, 2)
    tc_status_letter = get_column_letter(tc_status_col)
    statuses = ["Pass", "Fail", "Blocked", "Pending"]
    for col_ref, label in (("A3", "Test Status"), ("B3", "Count"), ("C3", "Percentage")):
        ws_summary[col_ref] = label
        ws_summary[col_ref].fill = header_fill
        ws_summary[col_ref].font = header_font
        ws_summary[col_ref].alignment = Alignment(horizontal="left", vertical="center")
        ws_summary[col_ref].border = cell_border
    ws_summary.row_dimensions[3].height = 24

    for idx, status in enumerate(statuses, start=4):
        ws_summary[f"A{idx}"] = status
        ws_summary[f"B{idx}"] = f'=COUNTIF(\'Test Cases\'!{tc_status_letter}2:{tc_status_letter}{tc_end_row}, "{status}")'
        ws_summary[f"C{idx}"] = f"=IF($B$8=0, 0, B{idx}/$B$8)"
        ws_summary[f"C{idx}"].number_format = "0.0%"
        for col_letter in ("A", "B", "C"):
            cell = ws_summary[f"{col_letter}{idx}"]
            cell.font = body_font
            cell.border = cell_border
            cell.alignment = Alignment(
                horizontal="right" if col_letter in ("B", "C") else "left",
                vertical="center",
            )
        ws_summary.row_dimensions[idx].height = 22

    ws_summary["A8"] = "Total Test Cases"
    ws_summary["B8"] = "=SUM(B4:B7)"
    ws_summary["C8"] = "=IF(B8=0, 0, SUM(C4:C7))"
    ws_summary["C8"].number_format = "0.0%"
    for col_letter in ("A", "B", "C"):
        cell = ws_summary[f"{col_letter}8"]
        cell.font = Font(name="Calibri", size=10, bold=True, color="0F172A")
        cell.border = cell_border
        cell.alignment = Alignment(
            horizontal="right" if col_letter in ("B", "C") else "left",
            vertical="center",
        )
    ws_summary.row_dimensions[8].height = 22

    ws_summary["A9"] = "Pass Rate"
    ws_summary["B9"] = "=IF(B8=0, 0, B4/B8)"
    ws_summary["B9"].number_format = "0.0%"
    ws_summary["C9"] = ""
    for col_letter in ("A", "B", "C"):
        cell = ws_summary[f"{col_letter}9"]
        cell.font = Font(name="Calibri", size=10, bold=True, color="0F172A")
        cell.border = cell_border
        cell.alignment = Alignment(
            horizontal="right" if col_letter in ("B", "C") else "left",
            vertical="center",
        )
    ws_summary.row_dimensions[9].height = 22

    pie = PieChart()
    pie.title = "Distribusi Status Test Case"
    pie.add_data(Reference(ws_summary, min_col=2, min_row=3, max_row=7), titles_from_data=True)
    pie.set_categories(Reference(ws_summary, min_col=1, min_row=4, max_row=7))
    pie.dataLabels = DataLabelList()
    pie.dataLabels.showVal = True
    pie.dataLabels.showPercent = True
    pie.dataLabels.showCatName = False
    pie.dataLabels.showSerName = False
    pie.dataLabels.showLegendKey = False
    pie.dataLabels.showLeaderLines = True
    pie.width = 16
    pie.height = 9
    ws_summary.add_chart(pie, "E3")

    bug_end_row = max(len(bug_rows) + 1, 2)
    bug_severity_letter = get_column_letter(bug_severity_col)
    severities = ["High", "Medium", "Low"]
    for col_ref, label in (("A18", "Bug Severity"), ("B18", "Total"), ("C18", "Percentage")):
        ws_summary[col_ref] = label
        ws_summary[col_ref].fill = header_fill
        ws_summary[col_ref].font = header_font
        ws_summary[col_ref].alignment = Alignment(horizontal="left", vertical="center")
        ws_summary[col_ref].border = cell_border
    ws_summary.row_dimensions[18].height = 24

    for idx, sev in enumerate(severities, start=19):
        ws_summary[f"A{idx}"] = sev
        ws_summary[f"B{idx}"] = f'=COUNTIF(\'Bug Reports\'!{bug_severity_letter}2:{bug_severity_letter}{bug_end_row}, "{sev}")'
        ws_summary[f"C{idx}"] = f"=IF($B$22=0, 0, B{idx}/$B$22)"
        ws_summary[f"C{idx}"].number_format = "0.0%"
        for col_letter in ("A", "B", "C"):
            cell = ws_summary[f"{col_letter}{idx}"]
            cell.font = body_font
            cell.border = cell_border
            cell.alignment = Alignment(
                horizontal="right" if col_letter in ("B", "C") else "left",
                vertical="center",
            )
        ws_summary.row_dimensions[idx].height = 22

    ws_summary["A22"] = "Total Bugs"
    ws_summary["B22"] = "=SUM(B19:B21)"
    ws_summary["C22"] = "=IF(B22=0, 0, SUM(C19:C21))"
    ws_summary["C22"].number_format = "0.0%"
    for col_letter in ("A", "B", "C"):
        cell = ws_summary[f"{col_letter}22"]
        cell.font = Font(name="Calibri", size=10, bold=True, color="0F172A")
        cell.border = cell_border
        cell.alignment = Alignment(
            horizontal="right" if col_letter in ("B", "C") else "left",
            vertical="center",
        )
    ws_summary.row_dimensions[22].height = 22

    bar = BarChart()
    bar.type = "col"
    bar.grouping = "clustered"
    bar.title = "Distribusi Bug Berdasarkan Severity"
    bar.x_axis.title = "Tingkat Severity"
    bar.x_axis.delete = False
    bar.x_axis.tickLblPos = "low"
    bar.y_axis.title = "Jumlah Bug"
    bar.y_axis.delete = False
    bar.y_axis.tickLblPos = "nextTo"
    bar.y_axis.scaling.min = 0
    bar.y_axis.majorUnit = 1
    if len(report.bugs) == 0:
        bar.y_axis.scaling.max = 5
    bar.y_axis.number_format = "0"
    bar.add_data(Reference(ws_summary, min_col=2, min_row=18, max_row=21), titles_from_data=True)
    bar.set_categories(Reference(ws_summary, min_col=1, min_row=19, max_row=21))
    bar.dataLabels = DataLabelList()
    bar.dataLabels.showVal = True
    bar.dataLabels.showPercent = True
    bar.dataLabels.showCatName = False
    bar.dataLabels.showSerName = False
    bar.dataLabels.showLegendKey = False
    bar.legend = None
    bar.width = 16
    bar.height = 9
    ws_summary.add_chart(bar, "E21")

    tc_source_col = 12
    tc_source_letter = get_column_letter(tc_source_col)
    source_labels = ["Recon", "Manual", "AI Draft", "Custom API", "Custom UI"]
    for tc in report.test_cases:
        if tc.source not in source_labels:
            source_labels.append(tc.source)

    source_header_row = 25
    for col_ref, label in (
        (f"A{source_header_row}", "Test Source"),
        (f"B{source_header_row}", "Count"),
        (f"C{source_header_row}", "Percentage"),
    ):
        ws_summary[col_ref] = label
        ws_summary[col_ref].fill = header_fill
        ws_summary[col_ref].font = header_font
        ws_summary[col_ref].alignment = Alignment(horizontal="left", vertical="center")
        ws_summary[col_ref].border = cell_border
    ws_summary.row_dimensions[source_header_row].height = 24

    source_start_row = source_header_row + 1
    source_end_row = source_start_row + len(source_labels) - 1
    source_total_row = source_end_row + 1
    for idx, src_label in enumerate(source_labels, start=source_start_row):
        ws_summary[f"A{idx}"] = src_label
        ws_summary[f"B{idx}"] = (
            f'=COUNTIF(\'Test Cases\'!{tc_source_letter}2:{tc_source_letter}{tc_end_row}, "{src_label}")'
        )
        ws_summary[f"C{idx}"] = f"=IF($B${source_total_row}=0, 0, B{idx}/$B${source_total_row})"
        ws_summary[f"C{idx}"].number_format = "0.0%"
        for col_letter in ("A", "B", "C"):
            cell = ws_summary[f"{col_letter}{idx}"]
            cell.font = body_font
            cell.border = cell_border
            cell.alignment = Alignment(
                horizontal="right" if col_letter in ("B", "C") else "left",
                vertical="center",
            )
        ws_summary.row_dimensions[idx].height = 22

    ws_summary[f"A{source_total_row}"] = "Total Test Cases"
    ws_summary[f"B{source_total_row}"] = f"=SUM(B{source_start_row}:B{source_end_row})"
    ws_summary[f"C{source_total_row}"] = (
        f"=IF(B{source_total_row}=0, 0, SUM(C{source_start_row}:C{source_end_row}))"
    )
    ws_summary[f"C{source_total_row}"].number_format = "0.0%"
    for col_letter in ("A", "B", "C"):
        cell = ws_summary[f"{col_letter}{source_total_row}"]
        cell.font = Font(name="Calibri", size=10, bold=True, color="0F172A")
        cell.border = cell_border
        cell.alignment = Alignment(
            horizontal="right" if col_letter in ("B", "C") else "left",
            vertical="center",
        )
    ws_summary.row_dimensions[source_total_row].height = 22

    ws_summary.column_dimensions["A"].width = 22
    ws_summary.column_dimensions["B"].width = 12
    ws_summary.column_dimensions["C"].width = 14

    section_fill = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
    section_font = Font(name="Calibri", size=11, bold=True, color="0F172A")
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

    def style_badge(cell, label: str) -> None:
        if label in badge_styles:
            bg_hex, fg_hex = badge_styles[label]
            cell.fill = PatternFill(start_color=bg_hex, end_color=bg_hex, fill_type="solid")
            cell.font = Font(name="Calibri", size=10, bold=True, color=fg_hex)
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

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
        cell = ws_perf.cell(row=cursor_row, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.border = cell_border
        cell.alignment = Alignment(horizontal="left", vertical="center")
    ws_perf.cell(row=cursor_row, column=1, value="Parameter")
    ws_perf.cell(row=cursor_row, column=2, value="Ringkasan Hasil")
    ws_perf.row_dimensions[cursor_row].height = 24
    cursor_row += 1

    if perf is not None:
        load_pattern = "Ramping (20%/60%/20%)" if perf.vus > 50 else "Konstan"
        load_config = f"{perf.vus} VUs | {perf.duration_sec} detik | Pola {load_pattern}"
        bottleneck_text = perf.bottleneck_summary or (
            "Seluruh endpoint merespons stabil dalam ambang batas."
            if perf.status == "Pass"
            else "Pengujian melebihi ambang batas performa."
        )
        exec_summary_rows = [
            ("Status Akhir", perf.status, True),
            ("Konfigurasi Beban", load_config, False),
            ("Waktu Eksekusi (UTC)", perf.executed_at or "-", False),
            ("Ringkasan Diagnostik Penyebab Utama", bottleneck_text, False),
        ]
    else:
        exec_summary_rows = [
            ("Status Akhir", "Pending", True),
            ("Konfigurasi Beban", "Belum dijalankan (Batas maks 1000 VUs, 120 detik)", False),
            ("Waktu Eksekusi (UTC)", "-", False),
            ("Ringkasan Diagnostik Penyebab Utama", "Guarded Performance Test (k6) belum dijalankan.", False),
        ]

    merged_value_width = sum(perf_col_widths[1:])
    for label, val, is_badge in exec_summary_rows:
        ws_perf.merge_cells(start_row=cursor_row, start_column=2, end_row=cursor_row, end_column=total_perf_cols)
        for col_idx in range(1, total_perf_cols + 1):
            c = ws_perf.cell(row=cursor_row, column=col_idx)
            c.font = body_font
            c.border = cell_border
            if cursor_row % 2 == 1:
                c.fill = zebra_fill

        label_cell = ws_perf.cell(row=cursor_row, column=1, value=label)
        label_cell.font = Font(name="Calibri", size=10, bold=True, color="0F172A")
        label_cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

        val_cell = ws_perf.cell(row=cursor_row, column=2, value=val)
        val_cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        if is_badge:
            style_badge(val_cell, str(val))

        ws_perf.row_dimensions[cursor_row].height = calculate_row_height(
            [label, val], [perf_col_widths[0], merged_value_width]
        )
        cursor_row += 1

    cursor_row += 2
    write_section_banner(ws_perf, cursor_row, "BLOK 2 — DISTRIBUSI PERSENTIL GLOBAL", total_perf_cols)
    cursor_row += 1

    global_headers = [
        (1, 1, "Metrik Global"),
        (2, 3, "Nilai"),
        (4, 7, "Satuan / Threshold"),
        (8, 9, "Status"),
    ]
    for start_c, end_c, title in global_headers:
        if end_c > start_c:
            ws_perf.merge_cells(start_row=cursor_row, start_column=start_c, end_row=cursor_row, end_column=end_c)
        for col_idx in range(start_c, end_c + 1):
            c = ws_perf.cell(row=cursor_row, column=col_idx)
            c.fill = header_fill
            c.font = header_font
            c.border = cell_border
            c.alignment = Alignment(horizontal="left", vertical="center")
        ws_perf.cell(row=cursor_row, column=start_c, value=title)
    ws_perf.row_dimensions[cursor_row].height = 24
    cursor_row += 1

    if perf is not None:
        global_rows = [
            ("Min Latency", perf.min_ms, "ms", "Pass" if perf.total_requests > 0 else "Pending", "0.00"),
            ("Avg Latency", perf.avg_latency_ms, "ms", "Pass" if perf.avg_latency_ms < 2000 else "Fail", "0.00"),
            ("Median / P50 Latency", perf.med_ms, "ms", "Pass" if perf.med_ms < 2000 else "Fail", "0.00"),
            ("P90 Latency", perf.p90_ms, "ms", "Pass" if perf.p90_ms < 2000 else "Fail", "0.00"),
            ("P95 Latency", perf.p95_latency_ms, "ms (Threshold < 2000 ms)", "Pass" if perf.p95_latency_ms < 2000 else "Fail", "0.00"),
            ("Max Latency", perf.max_ms, "ms", "Pass" if perf.total_requests > 0 else "Pending", "0.00"),
            ("Total Requests", perf.total_requests, "requests", perf.status, "#,##0"),
            ("Requests per Second (RPS)", perf.requests_per_second, "req/s", "Pass" if perf.requests_per_second > 0 else "Fail", "0.00"),
            ("Failed Requests", perf.failed_requests, "requests", "Pass" if perf.failed_requests == 0 else "Fail", "#,##0"),
            ("Error Rate", perf.error_rate, "% (Threshold < 10%)", "Pass" if perf.error_rate < 0.10 else "Fail", "0.00%"),
        ]
    else:
        global_rows = [
            ("Min Latency", "N/A", "ms", "Pending", None),
            ("Avg Latency", "N/A", "ms", "Pending", None),
            ("Median / P50 Latency", "N/A", "ms", "Pending", None),
            ("P90 Latency", "N/A", "ms", "Pending", None),
            ("P95 Latency", "N/A", "ms (Threshold < 2000 ms)", "Pending", None),
            ("Max Latency", "N/A", "ms", "Pending", None),
            ("Total Requests", "N/A", "requests", "Pending", None),
            ("Requests per Second (RPS)", "N/A", "req/s", "Pending", None),
            ("Failed Requests", "N/A", "requests", "Pending", None),
            ("Error Rate", "N/A", "% (Threshold < 10%)", "Pending", None),
        ]

    for metric_name, metric_val, unit_label, status_label, num_fmt in global_rows:
        ws_perf.merge_cells(start_row=cursor_row, start_column=2, end_row=cursor_row, end_column=3)
        ws_perf.merge_cells(start_row=cursor_row, start_column=4, end_row=cursor_row, end_column=7)
        ws_perf.merge_cells(start_row=cursor_row, start_column=8, end_row=cursor_row, end_column=9)
        for col_idx in range(1, total_perf_cols + 1):
            c = ws_perf.cell(row=cursor_row, column=col_idx)
            c.font = body_font
            c.border = cell_border
            if cursor_row % 2 == 1:
                c.fill = zebra_fill

        c_name = ws_perf.cell(row=cursor_row, column=1, value=metric_name)
        c_name.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

        c_val = ws_perf.cell(row=cursor_row, column=2, value=metric_val)
        if num_fmt and isinstance(metric_val, (int, float)):
            c_val.number_format = num_fmt
            c_val.alignment = Alignment(horizontal="right", vertical="center")
        else:
            c_val.alignment = Alignment(horizontal="left", vertical="center")

        c_unit = ws_perf.cell(row=cursor_row, column=4, value=unit_label)
        c_unit.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

        c_status = ws_perf.cell(row=cursor_row, column=8, value=status_label)
        style_badge(c_status, status_label)

        ws_perf.row_dimensions[cursor_row].height = 23
        cursor_row += 1

    cursor_row += 2
    write_section_banner(ws_perf, cursor_row, "BLOK 3 — BREAKDOWN DETAIL PER ENDPOINT & PENYEBAB", total_perf_cols)
    cursor_row += 1

    route_headers = [
        "Path",
        "Hits",
        "TTFB P95 (ms)",
        "Total P95 (ms)",
        "Avg Size (KB)",
        "HTTP Statuses",
        "Error (%)",
        "Status",
        "Indikasi Penyebab",
    ]
    route_header_row = cursor_row
    for col_idx, header in enumerate(route_headers, start=1):
        cell = ws_perf.cell(row=route_header_row, column=col_idx, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        cell.border = cell_border
    ws_perf.row_dimensions[route_header_row].height = 26
    cursor_row += 1

    routes = perf.routes if perf is not None else []
    if routes:
        for route in routes:
            row_vals = [
                route.path,
                route.hits,
                route.ttfb_p95_ms,
                route.p95_ms,
                route.avg_kb,
                format_status_breakdown(route.status_breakdown),
                route.error_rate,
                route.status,
                route.diagnostic_reason or "-",
            ]
            col_formats = {
                2: "#,##0",
                3: "0.00",
                4: "0.00",
                5: "0.00",
                7: "0.00%",
            }
            for col_idx, val in enumerate(row_vals, start=1):
                cell = ws_perf.cell(row=cursor_row, column=col_idx, value=val)
                cell.font = body_font
                cell.border = cell_border
                if cursor_row % 2 == 1:
                    cell.fill = zebra_fill
                if col_idx in col_formats and isinstance(val, (int, float)):
                    cell.number_format = col_formats[col_idx]
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                elif col_idx == 8:
                    style_badge(cell, str(val))
                else:
                    cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            ws_perf.row_dimensions[cursor_row].height = calculate_row_height(row_vals, perf_col_widths)
            cursor_row += 1
        route_end_row = cursor_row - 1
    else:
        ws_perf.merge_cells(start_row=cursor_row, start_column=1, end_row=cursor_row, end_column=total_perf_cols)
        for col_idx in range(1, total_perf_cols + 1):
            c = ws_perf.cell(row=cursor_row, column=col_idx)
            c.border = cell_border
            c.font = body_font
        note = (
            "Belum ada data breakdown per endpoint (jalankan ulang Guarded Performance Test)."
            if perf is not None
            else "Guarded Performance Test (k6) belum dijalankan."
        )
        note_cell = ws_perf.cell(row=cursor_row, column=1, value=note)
        note_cell.alignment = Alignment(horizontal="left", vertical="center")
        ws_perf.row_dimensions[cursor_row].height = 24
        route_end_row = cursor_row
        cursor_row += 1

    if routes:
        chart_anchor_row = route_end_row + 2
        perf_bar = BarChart()
        perf_bar.type = "bar"
        perf_bar.grouping = "clustered"
        perf_bar.title = "Perbandingan Total P95 (ms) per Endpoint"
        perf_bar.x_axis.title = "Endpoint"
        perf_bar.x_axis.delete = False
        perf_bar.x_axis.tickLblPos = "low"
        perf_bar.y_axis.title = "Total P95 (ms)"
        perf_bar.y_axis.delete = False
        perf_bar.y_axis.tickLblPos = "nextTo"
        perf_bar.y_axis.scaling.min = 0
        perf_bar.add_data(
            Reference(ws_perf, min_col=4, min_row=route_header_row, max_row=route_end_row),
            titles_from_data=True,
        )
        perf_bar.set_categories(
            Reference(ws_perf, min_col=1, min_row=route_header_row + 1, max_row=route_end_row)
        )
        perf_bar.dataLabels = DataLabelList()
        perf_bar.dataLabels.showVal = True
        perf_bar.dataLabels.showCatName = False
        perf_bar.dataLabels.showSerName = False
        perf_bar.dataLabels.showLegendKey = False
        perf_bar.legend = None
        perf_bar.width = 24
        perf_bar.height = max(9, min(24, len(routes) * 1.15 + 4))
        ws_perf.add_chart(perf_bar, f"A{chart_anchor_row}")

    for idx, width in enumerate(perf_col_widths, start=1):
        ws_perf.column_dimensions[get_column_letter(idx)].width = width
    ws_perf.freeze_panes = "A2"

    wb.save(output_path)


def create_mock_report() -> ReconReport:
    return ReconReport(
        target_url="https://o3.openmrs.org/openmrs/",
        test_cases=[
            TestCaseItem(
                id="TC-001",
                module="Authentication",
                test_type="Positive",
                title="Login dengan kredensial valid",
                pre_condition="Halaman login terbuka dan user berada di luar sesi.",
                steps="1. Isi username\n2. Isi password\n3. Pilih lokasi\n4. Klik Log In",
                test_data="admin / Admin123 / Outpatient Clinic",
                expected="User diarahkan ke halaman dashboard utama.",
                actual="Berhasil masuk ke dashboard utama.",
                status="Pass",
                source="Manual",
            ),
            TestCaseItem(
                id="TC-002",
                module="Capture Vitals",
                test_type="Negative",
                title="Validasi tekanan darah diastolik lebih besar dari sistolik",
                pre_condition="User sudah login dan pasien berstatus Active Visit.",
                steps="1. Buka form Vitals\n2. Isi Systolic 50 dan Diastolic 120\n3. Klik Save",
                test_data="Systolic: 50, Diastolic: 120",
                expected="Sistem menolak input dan menampilkan pesan validasi medis.",
                actual="Sistem menyimpan nilai 50/120 mmHg tanpa peringatan.",
                status="Fail",
                source="Manual",
            ),
            TestCaseItem(
                id="TC-003",
                module="UI Responsiveness",
                test_type="UI",
                title="Tampilan form registrasi pasien pada layar mobile 375x812",
                pre_condition="DevTools Device Toolbar diatur ke 375x812.",
                steps="1. Buka halaman Patient Registration\n2. Periksa lebar field input",
                test_data="Viewport: 375x812",
                expected="Seluruh field input menyesuaikan lebar layar tanpa terpotong.",
                actual="Sidebar kiri tetap fixed sehingga field kanan terpotong.",
                status="Fail",
                source="Recon",
            ),
            TestCaseItem(
                id="TC-004",
                module="Edit Patient Address",
                test_type="Positive",
                title="Perbarui alamat domisili pasien terdaftar",
                pre_condition="User login dan halaman profil pasien terbuka.",
                steps="1. Klik Edit pada kartu Address\n2. Ubah nama jalan\n3. Klik Save",
                test_data="Jalan Soekarno Hatta No. 10",
                expected="Alamat baru tersimpan di profil pasien.",
                actual="Terhalang karena pencarian pasien mengalami timeout lingkungan.",
                status="Blocked",
                source="AI Draft",
            ),
            TestCaseItem(
                id="TC-005",
                module="System Admin",
                test_type="Negative",
                title="Ubah konfigurasi global server",
                pre_condition="Akun memiliki hak akses Super Admin konfigurasi.",
                steps="1. Masuk menu Administration\n2. Ubah parameter sistem",
                test_data="N/A",
                expected="Perubahan tersimpan dengan konfirmasi.",
                actual="Belum dieksekusi karena hak akses dikunci pada akun demo.",
                status="Pending",
                source="AI Draft",
            ),
        ],
        bugs=[
            BugItem(
                id="BUG-001",
                module="Capture Vitals",
                title="Tekanan darah tidak masuk akal tersimpan (50/120 mmHg)",
                severity="High",
                priority="P1 - High",
                steps="1. Login sebagai admin\n2. Buka Active Visit pasien\n3. Input Systolic 50 & Diastolic 120 lalu Save",
                expected="Validasi menolak Diastolic >= Systolic.",
                actual="Data tersimpan dengan HTTP 201 Created.",
                evidence="evidence/BUG-001.png",
                source="Manual",
                auth_mode="authenticated",
            ),
            BugItem(
                id="BUG-002",
                module="UI Responsiveness",
                title="Input pendaftaran pasien terpotong di resolusi mobile 375x812",
                severity="Medium",
                priority="P2 - Medium",
                steps="1. Buka Patient Registration\n2. Ubah viewport ke 375x812",
                expected="Sidebar menumpuk vertikal dan input muat di layar.",
                actual="Sidebar fixed mendorong form keluar batas kanan layar.",
                evidence="evidence/BUG-002.png",
                source="Recon",
                auth_mode="guest",
            ),
            BugItem(
                id="BUG-003",
                module="Appointment Scheduling",
                title="Catatan melebihi batas label 255 karakter tetap diterima",
                severity="Low",
                priority="P3 - Low",
                steps="1. Buka form Appointment\n2. Tempel teks 276 karakter pada kolom Note",
                expected="Input dibatasi maksimal 255 karakter.",
                actual="Seluruh 276 karakter diterima tanpa pembatasan.",
                evidence="N/A",
                source="AI Draft",
                auth_mode="authenticated",
            ),
        ],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Build QA Excel report with charts from JSON findings.")
    parser.add_argument("--input", default="output/raw_findings.json")
    parser.add_argument("--output", default="output/Manual_Testing_Report.xlsx")
    parser.add_argument("--mock", action="store_true")
    args = parser.parse_args()

    input_path = Path(args.input)
    output_path = Path(args.output)

    if args.mock:
        report = create_mock_report()
        input_path.parent.mkdir(parents=True, exist_ok=True)
        input_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    else:
        report = ReconReport.model_validate_json(input_path.read_text(encoding="utf-8"))

    build_qa_report(report, output_path)
    print(f"Laporan berhasil dibuat: {output_path.resolve()}")


if __name__ == "__main__":
    main()
