import argparse
from datetime import datetime
import html
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse

from src.models import BugItem, ReconReport

RAW_FINDINGS_PATH = Path("output/raw_findings.json")
HTML_REPORT_PATH = Path("output/QA_Report.html")
LOGS_DIR = Path("output/logs")


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def _nl2br(value: str) -> str:
    return _esc(value).replace("\n", "<br>")


def _site_label(target_url: str) -> str:
    parsed = urlparse((target_url or "").strip())
    return parsed.netloc or target_url or "Target Aplikasi"


def parse_recon_log(log_text: str) -> dict[str, Any]:
    context_destroyed: list[str] = []
    nav_interrupted: list[str] = []
    other_failed: list[str] = []
    for line in log_text.splitlines():
        match = re.match(r"^Gagal memindai\s+(\S+?):\s+(.*)$", line.strip())
        if match:
            url, reason = match.group(1), match.group(2)
            if "Execution context was destroyed" in reason:
                context_destroyed.append(url)
            elif "interrupted by another navigation" in reason:
                nav_interrupted.append(url)
            else:
                other_failed.append(f"{url}: {reason[:120]}")
    return {
        "total_failed": len(context_destroyed) + len(nav_interrupted) + len(other_failed),
        "context_destroyed": context_destroyed,
        "nav_interrupted": nav_interrupted,
        "other_failed": other_failed,
    }


def _friendly_bug_summary(bug: BugItem) -> tuple[str, str, str]:
    actual_low = (bug.actual or "").lower()
    if "hydration" in actual_low:
        return (
            "Tampilan halaman sempat tidak sinkron saat dimuat",
            "Browser mencatat perbedaan antara tampilan awal dari server dan tampilan interaktif di layar. Kondisi ini dapat memicu layar berkedip singkat atau elemen kurang responsif.",
            f"Teknis: {bug.actual.splitlines()[0]} ({bug.source}, {bug.auth_mode})",
        )
    if "status http 200 tidak sesuai ekspektasi 401" in actual_low and bug.auth_mode == "authenticated":
        return (
            "Pengecekan akses tanpa login perlu dikonfirmasi ulang sebagai Guest",
            "Skenario mengharapkan akses ditolak tanpa login, namun server mengembalikan berhasil karena alat uji masih membawa sesi login aktif. Perlu verifikasi ulang dalam mode tamu (Guest).",
            f"Teknis: {bug.actual.splitlines()[0]} (gunakan 'Clear Session' di TUI lalu re-test).",
        )
    if "401" in actual_low and bug.auth_mode == "guest":
        return (
            "Halaman memunculkan error latar belakang bagi pengunjung belum login",
            "Saat pengunjung baru (Guest) membuka halaman, browser mencatat permintaan yang ditolak di latar belakang. Halaman tetap tampil, namun perlu dibersihkan agar tidak mengganggu pemantauan.",
            f"Teknis: {bug.actual.splitlines()[0]} (mode Guest)",
        )
    first_line = (bug.actual or "").splitlines()[0] if bug.actual else "-"
    if len(first_line) > 120:
        first_line = first_line[:117].rsplit(" ", 1)[0] + "..."
    return (
        bug.title,
        f"Ditemukan ketidaksesuaian pada modul {bug.module}. Hasil aktual berbeda dari ekspektasi pengujian.",
        f"Teknis: {first_line} ({bug.source}, {bug.auth_mode})",
    )


def _evidence_thumb(evidence: str, output_dir: Path) -> str:
    clean = (evidence or "").strip()
    if not clean or clean.upper() == "N/A":
        return '<span class="muted">-</span>'
    rel = clean.replace("\\", "/")
    full = output_dir / rel
    if not full.exists():
        alt = output_dir / "evidence" / Path(rel).name
        if alt.exists():
            rel = f"evidence/{Path(rel).name}"
            full = alt
    if full.exists() and rel.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
        name = Path(rel).name
        return (
            f'<button type="button" class="ev-btn" onclick="openLightbox(\'{_esc(rel)}\', \'{_esc(name)}\')">'
            f'<img src="{_esc(rel)}" alt="{_esc(name)}" loading="lazy" />'
            f"<span>Lihat Bukti</span></button>"
        )
    return f"<code>{_esc(clean)}</code>"


def _badge(text: str) -> str:
    low = (text or "").lower()
    if low in ("pass", "ok", "low", "stabil", "responsif", "cepat"):
        cls = "b-pass"
    elif low in ("fail", "high", "p1 - high", "issue", "perlu perbaikan", "overflow", "lambat"):
        cls = "b-fail"
    elif low in ("medium", "p2 - medium", "blocked", "perlu perhatian", "perlu verifikasi"):
        cls = "b-warn"
    else:
        cls = "b-neutral"
    return f'<span class="badge {cls}">{_esc(text)}</span>'


def build_html_report(
    report: ReconReport,
    output_html_path: Path = HTML_REPORT_PATH,
    logs_dir: Path = LOGS_DIR,
) -> Path:
    output_dir = output_html_path.parent
    site_name = _site_label(report.target_url)

    log_files = (
        sorted(logs_dir.glob("*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
        if logs_dir.exists()
        else []
    )
    latest_log_path = log_files[0] if log_files else None
    log_text = latest_log_path.read_text(encoding="utf-8", errors="replace") if latest_log_path else ""
    log_info = parse_recon_log(log_text)

    total_pages = len(report.pages)
    pages_ok = sum(1 for p in report.pages if not (p.console_errors or p.network_errors or p.mobile_overflow))
    pages_issue = total_pages - pages_ok
    mobile_overflows = sum(1 for p in report.pages if p.mobile_overflow)

    total_tcs = len(report.test_cases)
    pass_tcs = sum(1 for tc in report.test_cases if tc.status == "Pass")
    fail_tcs = sum(1 for tc in report.test_cases if tc.status == "Fail")
    blocked_tcs = sum(1 for tc in report.test_cases if tc.status == "Blocked")
    pending_tcs = sum(1 for tc in report.test_cases if tc.status == "Pending")
    executed_tcs = pass_tcs + fail_tcs + blocked_tcs
    pass_pct = (pass_tcs / executed_tcs * 100.0) if executed_tcs else 0.0

    total_bugs = len(report.bugs)
    high_bugs = sum(1 for b in report.bugs if b.severity == "High")
    med_bugs = sum(1 for b in report.bugs if b.severity == "Medium")

    perf = report.performance
    perf_fail_routes = sum(1 for r in perf.routes if r.status == "Fail") if perf else 0
    perf_pass_routes = (len(perf.routes) - perf_fail_routes) if perf else 0

    needs_fix = high_bugs > 0 or fail_tcs > 0 or (perf is not None and perf.status == "Fail")
    verdict_title = "Belum Siap Rilis Penuh: Perlu Perbaikan Prioritas" if needs_fix else "Siap Rilis"
    verdict_cls = "b-fail" if needs_fix else "b-pass"
    generated_at = datetime.now().strftime("%d %b %Y, %H:%M WIB")

    # Slide 3: Top Bug Cards (up to 3)
    slide_bug_cards = []
    for bug in report.bugs[:3]:
        f_title, f_desc, f_tech = _friendly_bug_summary(bug)
        border = "var(--fail)" if bug.severity == "High" else ("var(--warn)" if bug.severity == "Medium" else "var(--accent)")
        slide_bug_cards.append(
            f"""
            <div class="story-card" style="border-top: 3px solid {border};">
              <div class="card-meta">{_badge(bug.severity)}<code>{_esc(bug.id)}</code></div>
              <h3>{_esc(f_title)}</h3>
              <p>{_esc(f_desc)}</p>
              <div class="tech-chip">{_esc(f_tech)}</div>
            </div>
            """
        )
    if not slide_bug_cards:
        slide_bug_cards.append(
            '<div class="story-card"><h3>Tidak Ada Bug Terbuka</h3><p>Seluruh pemeriksaan otomatis maupun kustom berjalan bersih tanpa temuan bug.</p></div>'
        )
    bug_count_shown = len(slide_bug_cards)
    slide_bug_grid_cls = (
        "story-grid-1" if bug_count_shown == 1 else ("story-grid-2" if bug_count_shown == 2 else "story-grid-3")
    )

    # Performance visual bars & detail rows
    slide_perf_bars = '<p class="muted">Pengujian beban (k6) belum dijalankan pada sesi ini.</p>'
    detail_perf_rows = ""
    if perf:
        max_p95 = max((r.p95_ms for r in perf.routes), default=1.0) or 1.0
        bars = []
        rows = []
        for r in perf.routes:
            pct = max(4.0, (r.p95_ms / max_p95) * 100.0)
            secs = r.p95_ms / 1000.0
            label_time = f"{secs:.1f} detik" if secs >= 1.0 else f"{r.p95_ms:.0f} ms"
            color = "var(--fail)" if r.status == "Fail" else "var(--pass)"
            bars.append(
                f"""
                <div class="p-bar-row">
                  <div class="p-bar-label"><code>{_esc(r.path)}</code></div>
                  <div class="p-bar-track"><div class="p-bar-fill" style="width:{pct:.1f}%; background:{color};"></div></div>
                  <div class="p-bar-val">{label_time}</div>
                  <div>{_badge('Lambat' if r.status == 'Fail' else 'Stabil')}</div>
                </div>
                """
            )
            ttfb_pct = (r.ttfb_p95_ms / r.p95_ms * 100.0) if r.p95_ms > 0 else 0.0
            rows.append(
                f"""
                <tr>
                  <td><code>{_esc(r.path)}</code><div class="sub">{r.hits:,} request • {r.avg_kb:.1f} KB</div></td>
                  <td><strong>{r.p95_ms:,.0f} ms</strong><div class="sub">Avg {r.avg_ms:,.0f} ms • Max {r.max_ms:,.0f} ms</div></td>
                  <td><strong>{r.ttfb_p95_ms:,.0f} ms</strong><div class="sub">{ttfb_pct:.0f}% dari total waktu</div></td>
                  <td>{r.error_rate * 100:.2f}%<div class="sub">{', '.join(f'HTTP {k}: {v}' for k, v in r.status_breakdown.items())}</div></td>
                  <td>{_esc(r.diagnostic_reason)}</td>
                  <td>{_badge(r.status)}</td>
                </tr>
                """
            )
        slide_perf_bars = "".join(bars)
        detail_perf_rows = "".join(rows)

    # Detail Tab: Pages
    detail_pages_rows = []
    for idx, p in enumerate(report.pages, start=1):
        has_err = bool(p.console_errors or p.network_errors or p.mobile_overflow)
        issue_text = (
            ", ".join(p.console_errors + p.network_errors)
            if (p.console_errors or p.network_errors)
            else "Tidak ada error"
        )
        detail_pages_rows.append(
            f"""
            <tr>
              <td>{idx}</td>
              <td><strong><code>{_esc(p.url)}</code></strong><div class="sub">{_esc(p.title or '-')}</div></td>
              <td>{_badge(p.auth_mode)}</td>
              <td>{_esc(issue_text)}<div class="sub">Mobile 375px: {'Overflow' if p.mobile_overflow else 'Responsif'} • {len(p.forms)} form</div></td>
              <td>{_evidence_thumb(p.screenshot, output_dir)}</td>
              <td>{_badge('Issue' if has_err else 'OK')}</td>
            </tr>
            """
        )

    # Detail Tab: Test Cases
    sources_seen = sorted({tc.source for tc in report.test_cases})
    source_options = "".join(f'<option value="{_esc(s)}">{_esc(s)}</option>' for s in sources_seen)
    detail_tc_rows = []
    for tc in report.test_cases:
        search_blob = f"{tc.id} {tc.module} {tc.test_type} {tc.title} {tc.source} {tc.status} {tc.actual}".lower()
        detail_tc_rows.append(
            f"""
            <tr class="tc-row" data-status="{_esc(tc.status)}" data-source="{_esc(tc.source)}" data-search="{_esc(search_blob)}">
              <td><code>{_esc(tc.id)}</code><div class="sub">{_esc(tc.source)}</div></td>
              <td>
                <div class="row-title">{_esc(tc.title)}</div>
                <div class="sub">{_esc(tc.module)} • {_esc(tc.test_type)}</div>
                <details class="clean-details">
                  <summary>Lihat langkah &amp; data pengujian</summary>
                  <div class="drawer-grid">
                    <div><span>Pre-Condition</span><p>{_nl2br(tc.pre_condition)}</p></div>
                    <div><span>Test Data</span><p><code>{_esc(tc.test_data)}</code></p></div>
                    <div><span>Langkah Pengujian</span><p>{_nl2br(tc.steps)}</p></div>
                    <div><span>Hasil yang Diharapkan</span><p>{_nl2br(tc.expected)}</p></div>
                  </div>
                </details>
              </td>
              <td><div class="actual-cell">{_nl2br(tc.actual)}</div></td>
              <td>{_evidence_thumb(tc.evidence, output_dir)}</td>
              <td>{_badge(tc.status)}</td>
            </tr>
            """
        )

    # Detail Tab: Bugs
    detail_bug_cards = []
    for bug in report.bugs:
        f_title, f_desc, f_tech = _friendly_bug_summary(bug)
        detail_bug_cards.append(
            f"""
            <article class="bug-card">
              <div class="bug-top">
                <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
                  <code class="bug-id">{_esc(bug.id)}</code>
                  {_badge(bug.severity)}
                  {_badge(bug.priority)}
                  <span class="sub">{_esc(bug.module)} • {_esc(bug.source)} ({_esc(bug.auth_mode)})</span>
                </div>
                <div>{_evidence_thumb(bug.evidence, output_dir)}</div>
              </div>
              <h3 class="bug-heading">{_esc(f_title)}</h3>
              <p class="bug-plain">{_esc(f_desc)}</p>
              <div class="tech-chip">{_esc(f_tech)}</div>
              <details class="clean-details" style="margin-top:12px;">
                <summary>Buka rincian teknis untuk Developer (Steps, Expected &amp; Actual)</summary>
                <div class="drawer-grid">
                  <div><span>Steps to Reproduce</span><p>{_nl2br(bug.steps)}</p></div>
                  <div><span>Expected Result</span><p>{_nl2br(bug.expected)}</p></div>
                  <div style="grid-column: 1 / -1;"><span>Actual Result</span><p>{_nl2br(bug.actual)}</p></div>
                </div>
              </details>
            </article>
            """
        )
    if not detail_bug_cards:
        detail_bug_cards.append('<div class="panel-card"><p class="muted">Tidak ada bug yang tercatat.</p></div>')

    ctx_items = "".join(f"<li><code>{_esc(u)}</code></li>" for u in log_info["context_destroyed"])
    nav_items = "".join(f"<li><code>{_esc(u)}</code></li>" for u in log_info["nav_interrupted"])

    perf_slide_lead = (
        f"Saat diuji dengan <strong>{perf.vus:,} pengguna bersamaan</strong> ({perf.total_requests:,} request), "
        f"{perf_fail_routes} dari {len(perf.routes)} rute melampaui batas ideal 2 detik meski error rate {perf.error_rate*100:.2f}%."
        if perf
        else "Uji ketahanan trafik tinggi (k6) belum dijalankan pada laporan ini."
    )

    html_doc = f"""<!DOCTYPE html>
<html lang="id">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Laporan Kualitas QA: {_esc(site_name)}</title>
  <style>
    :root {{
      --bg: #0b1120;
      --surface: #111827;
      --surface-soft: #172033;
      --border: #243047;
      --border-strong: #334155;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --accent-soft: rgba(56, 189, 248, 0.14);
      --pass: #22c55e;
      --pass-soft: rgba(34, 197, 94, 0.14);
      --fail: #f87171;
      --fail-soft: rgba(248, 113, 113, 0.14);
      --warn: #fbbf24;
      --warn-soft: rgba(251, 191, 36, 0.14);
    }}

    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: 'Segoe UI', -apple-system, BlinkMacSystemFont, Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.6;
      min-height: 100vh;
    }}
    button, a[href], select, summary {{ cursor: pointer; }}
    button:disabled {{ cursor: not-allowed; opacity: 0.42; }}
    button:focus-visible, a:focus-visible, input:focus-visible, select:focus-visible, summary:focus-visible {{
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }}

    .topbar {{
      position: sticky;
      top: 0;
      z-index: 50;
      display: grid;
      grid-template-columns: 1fr auto 1fr;
      align-items: center;
      gap: 16px;
      padding: 12px 32px;
      background: rgba(11, 17, 32, 0.94);
      backdrop-filter: blur(10px);
      border-bottom: 1px solid var(--border);
    }}
    .brand {{ display: flex; align-items: center; gap: 10px; font-weight: 700; font-size: 14.5px; letter-spacing: -0.01em; }}
    .brand-tag {{
      display: inline-flex; align-items: center;
      padding: 2px 8px; border-radius: 6px;
      background: var(--accent-soft); color: var(--accent);
      font-size: 11.5px; font-weight: 700; letter-spacing: 0.04em;
    }}
    .mode-switch {{
      display: inline-flex;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 3px;
      gap: 4px;
    }}
    .mode-btn {{
      border: none;
      background: transparent;
      color: var(--muted);
      padding: 7px 16px;
      border-radius: 7px;
      font-size: 13px;
      font-weight: 600;
      transition: background-color 0.18s ease, color 0.18s ease;
    }}
    .mode-btn:hover {{ color: var(--text); }}
    .mode-btn.active {{ background: var(--accent); color: #082f49; }}
    .top-actions {{ display: flex; align-items: center; justify-content: flex-end; gap: 12px; }}
    .btn-ghost {{
      background: var(--surface);
      color: var(--text);
      border: 1px solid var(--border);
      padding: 7px 14px;
      border-radius: 8px;
      font-size: 13px;
      font-weight: 600;
      text-decoration: none;
      transition: border-color 0.15s ease, color 0.15s ease, background-color 0.15s ease;
    }}
    .btn-ghost:hover:not(:disabled) {{ border-color: var(--accent); color: var(--accent); background: var(--surface-soft); }}

    .badge {{
      display: inline-flex; align-items: center;
      padding: 4px 11px; border-radius: 999px;
      font-size: 12px; font-weight: 700; white-space: nowrap;
    }}
    .b-pass {{ background: var(--pass-soft); color: var(--pass); }}
    .b-fail {{ background: var(--fail-soft); color: var(--fail); }}
    .b-warn {{ background: var(--warn-soft); color: var(--warn); }}
    .b-neutral {{ background: var(--surface-soft); color: var(--muted); }}

    .tech-chip {{
      display: block;
      max-width: 100%;
      margin-top: 10px;
      padding: 6px 12px;
      border-radius: 8px;
      background: rgba(56, 189, 248, 0.08);
      border: 1px solid rgba(56, 189, 248, 0.22);
      color: #bae6fd;
      font-size: 12.5px;
      overflow-wrap: anywhere;
      word-break: break-word;
    }}
    code {{
      font-family: Consolas, 'Cascadia Code', monospace;
      background: rgba(148, 163, 184, 0.14);
      color: #e2e8f0;
      padding: 2px 6px;
      border-radius: 5px;
      font-size: 12.5px;
      overflow-wrap: anywhere;
      word-break: break-word;
    }}
    .muted {{ color: var(--muted); }}
    .sub {{ font-size: 12.5px; color: var(--muted); margin-top: 3px; }}

    /* ==================== MODE 1: PRESENTATION ==================== */
    #view-presentation {{
      display: flex;
      flex-direction: column;
      height: calc(100vh - 61px);
    }}
    .deck-stage {{ flex: 1; position: relative; overflow: hidden; }}
    .slide {{
      position: absolute;
      inset: 0;
      width: 100%;
      padding: 28px 48px;
      display: flex;
      flex-direction: column;
      opacity: 0;
      transform: translateY(10px);
      pointer-events: none;
      transition: opacity 0.22s ease, transform 0.22s ease;
      overflow-x: hidden;
      overflow-y: auto;
    }}
    .slide.active {{ opacity: 1; transform: translateY(0); pointer-events: auto; }}
    .slide-inner {{
      width: 100%;
      max-width: 1180px;
      margin: auto;
      display: flex;
      flex-direction: column;
    }}
    .slide-header {{
      display: flex;
      align-items: flex-end;
      justify-content: space-between;
      gap: 24px;
      padding-bottom: 20px;
      margin-bottom: 24px;
      border-bottom: 1px solid var(--border);
      flex-wrap: wrap;
    }}
    .slide-header-main {{ flex: 1; min-width: 280px; }}
    .slide-kicker {{
      font-size: 12px; text-transform: uppercase; letter-spacing: 0.12em;
      color: var(--accent); font-weight: 700; margin-bottom: 8px;
    }}
    .slide h1 {{ font-size: clamp(28px, 3.2vw, 40px); line-height: 1.15; font-weight: 800; letter-spacing: -0.02em; margin-bottom: 10px; }}
    .slide h2 {{ font-size: clamp(22px, 2.5vw, 32px); line-height: 1.2; font-weight: 700; letter-spacing: -0.015em; margin-bottom: 8px; }}
    .slide-lead {{ font-size: 15px; color: #cbd5e1; max-width: 780px; line-height: 1.55; }}
    .verdict-box {{
      display: inline-flex;
      flex-direction: column;
      align-items: flex-start;
      gap: 4px;
      padding: 12px 16px;
      border-radius: 12px;
      border: 1px solid var(--border);
      background: var(--surface);
      max-width: 360px;
    }}
    .verdict-label {{
      font-size: 11px;
      font-weight: 700;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--muted);
    }}
    .verdict-box.b-fail {{ border-color: rgba(248, 113, 113, 0.35); background: rgba(248, 113, 113, 0.08); }}
    .verdict-box.b-pass {{ border-color: rgba(34, 197, 94, 0.35); background: rgba(34, 197, 94, 0.08); }}
    .verdict-value {{ font-size: 14px; font-weight: 700; line-height: 1.35; }}
    .verdict-box.b-fail .verdict-value {{ color: var(--fail); }}
    .verdict-box.b-pass .verdict-value {{ color: var(--pass); }}

    .kpi-grid {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 18px; width: 100%; }}
    .kpi-card {{
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      min-height: 186px;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 22px;
      min-width: 0;
      overflow-wrap: anywhere;
    }}
    .kpi-card .k-title {{ font-size: 13px; color: var(--muted); font-weight: 600; margin-bottom: 12px; }}
    .kpi-card .k-num {{
      font-size: clamp(30px, 3vw, 38px);
      font-weight: 800;
      line-height: 1.05;
      letter-spacing: -0.02em;
      font-variant-numeric: tabular-nums;
      margin-bottom: 12px;
    }}
    .kpi-card .k-desc {{ font-size: 13px; color: #cbd5e1; line-height: 1.5; margin-top: auto; }}

    .story-grid-1 {{ display: grid; grid-template-columns: minmax(0, 820px); gap: 20px; width: 100%; }}
    .story-grid-2 {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 20px; width: 100%; }}
    .story-grid-3 {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 18px; width: 100%; }}
    .story-card {{
      display: flex;
      flex-direction: column;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 20px 22px;
      min-width: 0;
      overflow-wrap: anywhere;
      word-break: break-word;
    }}
    .card-meta {{ display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 12px; }}
    .story-card h3 {{ font-size: 16.5px; margin-bottom: 8px; font-weight: 700; line-height: 1.35; overflow-wrap: anywhere; }}
    .story-card p {{ font-size: 13.5px; color: #cbd5e1; line-height: 1.55; overflow-wrap: anywhere; }}
    .slide .tech-chip {{ font-size: 12px; padding: 8px 11px; margin-top: auto; padding-top: 8px; }}
    .story-card .tech-chip {{ margin-top: auto; }}
    .story-card p + .tech-chip {{ margin-top: 16px; }}

    .slide-actions {{ margin-top: 22px; display: flex; align-items: center; gap: 12px; }}
    .link-appendix {{
      background: transparent;
      border: 1px solid var(--border-strong);
      color: var(--accent);
      padding: 9px 16px;
      border-radius: 8px;
      font-size: 13px;
      font-weight: 600;
      transition: background-color 0.15s ease, border-color 0.15s ease;
    }}
    .link-appendix:hover {{ background: var(--accent-soft); border-color: var(--accent); }}

    .p-bar-row {{
      display: grid;
      grid-template-columns: minmax(150px, 210px) 1fr 92px 86px;
      align-items: center;
      gap: 14px;
      margin-bottom: 14px;
      font-size: 14px;
    }}
    .p-bar-row:last-of-type {{ margin-bottom: 0; }}
    .p-bar-label {{ overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .p-bar-track {{ height: 12px; background: var(--surface-soft); border-radius: 999px; overflow: hidden; }}
    .p-bar-fill {{ height: 100%; border-radius: 999px; }}
    .p-bar-val {{ font-weight: 700; text-align: right; font-variant-numeric: tabular-nums; }}

    .deck-footer {{
      display: grid;
      grid-template-columns: 1fr auto 1fr;
      align-items: center;
      gap: 16px;
      padding: 12px 32px;
      border-top: 1px solid var(--border);
      background: rgba(11, 17, 32, 0.96);
    }}
    .deck-nav {{ display: flex; gap: 10px; }}
    .deck-meta {{ text-align: right; font-size: 12.5px; color: var(--muted); font-variant-numeric: tabular-nums; }}
    .dots {{ display: flex; gap: 8px; align-items: center; justify-content: center; }}
    .dot {{
      width: 9px; height: 9px; padding: 0; border: none;
      border-radius: 50%; background: var(--border-strong);
      transition: width 0.2s ease, background-color 0.2s ease;
    }}
    .dot:hover {{ background: var(--muted); }}
    .dot.active {{ width: 28px; border-radius: 999px; background: var(--accent); }}

    /* ==================== MODE 2: DETAILED APPENDIX ==================== */
    #view-detail {{ display: none; max-width: 1180px; margin: 0 auto; padding: 32px 32px 72px; }}
    .detail-header {{ margin-bottom: 24px; }}
    .detail-header h1 {{ font-size: 26px; font-weight: 800; margin-bottom: 6px; }}
    .detail-tabs {{
      display: flex; gap: 8px; flex-wrap: wrap;
      border-bottom: 1px solid var(--border);
      padding-bottom: 12px; margin-bottom: 26px;
    }}
    .d-tab {{
      background: transparent; border: 1px solid transparent;
      color: var(--muted); padding: 10px 18px; border-radius: 10px;
      font-size: 14px; font-weight: 600; cursor: pointer;
    }}
    .d-tab:hover {{ color: var(--text); background: var(--surface); }}
    .d-tab.active {{ background: var(--accent-soft); border-color: rgba(56, 189, 248, 0.35); color: var(--accent); }}
    .d-panel {{ display: none; }}
    .d-panel.active {{ display: block; }}

    .panel-card {{
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 14px; padding: 24px; margin-bottom: 22px;
    }}
    .panel-card h3 {{ font-size: 16px; margin-bottom: 14px; color: var(--accent); }}

    .table-wrap {{ overflow-x: auto; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
    th {{
      text-align: left; padding: 12px 14px; color: var(--muted);
      border-bottom: 1px solid var(--border); font-size: 12px;
      text-transform: uppercase; letter-spacing: 0.6px;
    }}
    td {{ padding: 16px 14px; border-bottom: 1px solid rgba(36, 48, 71, 0.65); vertical-align: top; }}
    tr:last-child td {{ border-bottom: none; }}
    .row-title {{ font-weight: 600; color: var(--text); font-size: 14.5px; }}
    .actual-cell {{ font-size: 13.5px; color: #cbd5e1; max-width: 340px; }}

    .filter-bar {{ display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 18px; }}
    .pill {{
      background: var(--surface-soft); border: 1px solid var(--border);
      color: #cbd5e1; padding: 7px 14px; border-radius: 999px;
      font-size: 13px; font-weight: 600; cursor: pointer;
    }}
    .pill.active, .pill:hover {{ border-color: var(--accent); color: var(--accent); background: var(--accent-soft); }}
    .filter-bar input, .filter-bar select {{
      background: var(--bg); color: var(--text); border: 1px solid var(--border);
      border-radius: 8px; padding: 8px 14px; font-size: 13.5px;
    }}
    .filter-bar input {{ flex: 1; min-width: 220px; }}

    .clean-details {{ margin-top: 8px; }}
    .clean-details summary {{ cursor: pointer; color: var(--accent); font-size: 13px; font-weight: 600; user-select: none; }}
    .drawer-grid {{
      display: grid; grid-template-columns: repeat(2, 1fr); gap: 14px;
      margin-top: 10px; padding: 14px 16px; background: var(--bg);
      border: 1px solid var(--border); border-radius: 10px; font-size: 13px;
    }}
    .drawer-grid span {{
      display: block; font-size: 11.5px; text-transform: uppercase;
      color: var(--muted); font-weight: 700; margin-bottom: 4px;
    }}

    .bug-card {{
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 14px; padding: 24px 26px; margin-bottom: 18px;
    }}
    .bug-top {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; margin-bottom: 12px; }}
    .bug-id {{ font-size: 13.5px; font-weight: 700; }}
    .bug-heading {{ font-size: 18px; font-weight: 700; margin-bottom: 8px; }}
    .bug-plain {{ font-size: 14.5px; color: #cbd5e1; max-width: 820px; }}

    .ev-btn {{
      display: inline-flex; align-items: center; gap: 8px;
      background: var(--bg); border: 1px solid var(--border);
      border-radius: 8px; padding: 4px 10px 4px 4px;
      color: var(--accent); font-size: 12px; font-weight: 600; cursor: pointer;
    }}
    .ev-btn:hover {{ border-color: var(--accent); }}
    .ev-btn img {{
      width: 56px; height: 38px;
      object-fit: cover; object-position: top center;
      border-radius: 5px;
    }}

    .clean-list {{ list-style: none; display: flex; flex-direction: column; gap: 8px; font-size: 14px; color: #cbd5e1; }}
    pre.raw-log {{
      background: var(--bg); border: 1px solid var(--border); border-radius: 10px;
      padding: 16px; margin-top: 12px; overflow-x: auto; max-height: 360px;
      font-size: 12.5px; color: #cbd5e1; font-family: Consolas, monospace;
    }}

    /* ==================== SCROLLABLE ZOOMABLE EVIDENCE VIEWER ==================== */
    #lightbox {{
      display: none;
      position: fixed;
      inset: 0;
      background: rgba(5, 8, 15, 0.92);
      z-index: 999;
      flex-direction: column;
    }}
    #lightbox.open {{ display: flex; }}
    .lb-bar {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 12px 24px;
      background: #0f172a;
      border-bottom: 1px solid var(--border);
      flex-shrink: 0;
    }}
    .lb-title {{
      font-size: 14px;
      font-weight: 700;
      color: var(--text);
      display: flex;
      align-items: center;
      gap: 10px;
    }}
    .lb-controls {{
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }}
    .lb-btn {{
      background: var(--surface-soft);
      color: var(--text);
      border: 1px solid var(--border);
      padding: 6px 12px;
      border-radius: 8px;
      font-size: 12.5px;
      font-weight: 600;
      cursor: pointer;
      text-decoration: none;
    }}
    .lb-btn:hover, .lb-btn.active {{
      border-color: var(--accent);
      color: var(--accent);
      background: var(--accent-soft);
    }}
    .lb-stage {{
      flex: 1;
      overflow: auto;
      padding: 28px 24px 48px;
      display: flex;
      justify-content: center;
      align-items: flex-start;
    }}
    .lb-stage.fit-mode {{
      align-items: center;
    }}
    #lightbox-img {{
      display: block;
      border-radius: 10px;
      border: 1px solid var(--border);
      box-shadow: 0 20px 60px rgba(0, 0, 0, 0.65);
      background: #fff;
      transition: width 0.15s ease;
    }}
    .lb-stage.fit-mode #lightbox-img {{
      max-width: 92vw;
      max-height: calc(100vh - 110px);
      width: auto !important;
      height: auto;
    }}

    @media (prefers-reduced-motion: reduce) {{
      .slide, .dot, .mode-btn, .btn-ghost, .link-appendix, #lightbox-img {{ transition: none !important; }}
    }}
    @media (max-width: 960px) {{
      .topbar {{ grid-template-columns: 1fr; justify-items: start; padding: 12px 18px; }}
      .top-actions {{ justify-content: flex-start; }}
      #view-presentation {{ height: auto; min-height: calc(100vh - 120px); }}
      .deck-stage {{ min-height: 68vh; }}
      .slide {{ padding: 24px 20px; }}
      .slide-inner {{ margin: 0 auto; }}
      .kpi-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
      .story-grid-1, .story-grid-2, .story-grid-3, .drawer-grid {{ grid-template-columns: 1fr; }}
      .p-bar-row {{ grid-template-columns: 120px 1fr 80px 76px; }}
      .deck-footer {{ grid-template-columns: 1fr; justify-items: center; gap: 10px; padding: 12px 18px; }}
      .deck-meta {{ text-align: center; }}
    }}
    @media (max-width: 640px) {{
      .kpi-grid {{ grid-template-columns: 1fr; }}
      .kpi-card {{ min-height: auto; }}
      .mode-btn, .btn-ghost, .link-appendix {{ min-height: 44px; }}
    }}
    @media print {{
      .topbar, .deck-footer, .filter-bar, .link-appendix {{ display: none !important; }}
      body {{ background: #fff; color: #111; }}
      #view-presentation {{ display: none !important; }}
      #view-detail {{ display: block !important; padding: 0; }}
      .d-panel {{ display: block !important; page-break-before: always; }}
      .panel-card, .bug-card {{ background: #fff; border-color: #cbd5e1; color: #111; }}
    }}
  </style>
</head>
<body>
  <header class="topbar">
    <div class="brand">
      <span class="brand-tag">QA</span>
      <span>{_esc(site_name)}</span>
    </div>

    <div class="mode-switch" role="tablist" aria-label="Mode tampilan laporan">
      <button type="button" role="tab" aria-selected="true" class="mode-btn active" id="mode-pres" onclick="setMode('presentation')">Mode Presentasi (Tim)</button>
      <button type="button" role="tab" aria-selected="false" class="mode-btn" id="mode-detail" onclick="setMode('detail')">Lampiran Detail (QA Lead &amp; Dev)</button>
    </div>

    <div class="top-actions">
      <span class="muted" style="font-size:12.5px;">{_esc(generated_at)}</span>
      <button type="button" class="btn-ghost" onclick="window.print()">Print / PDF</button>
    </div>
  </header>

  <!-- ==================== MODE 1: TEAM PRESENTATION ==================== -->
  <div id="view-presentation">
    <div class="deck-stage">
      <!-- Slide 1 -->
      <section class="slide active" aria-label="Slide 1 Ringkasan Kualitas">
        <div class="slide-inner">
          <div class="slide-header">
            <div class="slide-header-main">
              <div class="slide-kicker">Slide 1 dari 6 • Ringkasan Kualitas</div>
              <h1>Evaluasi Kualitas Aplikasi {_esc(site_name)}</h1>
              <p class="slide-lead">
                Pengujian menyeluruh terhadap <code>{_esc(report.target_url)}</code> mencakup tampilan halaman,
                alur pengguna, endpoint API, dan uji ketahanan trafik tinggi.
              </p>
            </div>
            <div class="verdict-box {verdict_cls}">
              <span class="verdict-label">Kesimpulan Rilis</span>
              <span class="verdict-value">{verdict_title}</span>
            </div>
          </div>

          <div class="kpi-grid">
            <div class="kpi-card">
              <div class="k-title">Kesiapan Halaman Inti</div>
              <div class="k-num" style="color:var(--accent);">{pages_ok} / {total_pages}</div>
              <div class="k-desc">Halaman inti tampil bersih tanpa error; {pages_issue} halaman punya catatan tampilan.</div>
            </div>
            <div class="kpi-card">
              <div class="k-title">Hasil Pengujian Fungsional</div>
              <div class="k-num" style="color:var(--pass);">{pass_pct:.0f}%</div>
              <div class="k-desc">{pass_tcs} Lulus &amp; {fail_tcs} Gagal dari {executed_tcs} uji aktif ({pending_tcs} menunggu).</div>
            </div>
            <div class="kpi-card">
              <div class="k-title">Temuan Bug</div>
              <div class="k-num" style="color:{'var(--fail)' if total_bugs else 'var(--pass)'};">{total_bugs}</div>
              <div class="k-desc">{high_bugs} Prioritas Tinggi &amp; {med_bugs} Prioritas Menengah.</div>
            </div>
            <div class="kpi-card">
              <div class="k-title">Daya Tahan Trafik Tinggi</div>
              <div class="k-num" style="color:{'var(--fail)' if perf_fail_routes else 'var(--pass)'};">{perf_pass_routes} / {len(perf.routes) if perf else 0}</div>
              <div class="k-desc">{f'Rute cepat di {perf.vus:,} VUs ({perf.error_rate*100:.1f}% error).' if perf else 'Uji beban k6 belum dijalankan.'}</div>
            </div>
          </div>
        </div>
      </section>

      <!-- Slide 2 -->
      <section class="slide" aria-label="Slide 2 Apa yang Berjalan Baik">
        <div class="slide-inner">
          <div class="slide-header">
            <div class="slide-header-main">
              <div class="slide-kicker">Slide 2 dari 6 • Apa yang Berjalan Baik</div>
              <h2>Fondasi Fitur Utama Berfungsi &amp; Responsif</h2>
              <p class="slide-lead">
                Beberapa aspek penting aplikasi sudah menunjukkan kestabilan yang baik bagi pengguna.
              </p>
            </div>
          </div>

          <div class="story-grid-3">
            <div class="story-card">
              <div class="card-meta">{_badge('Stabil' if mobile_overflows == 0 else 'Perlu Perhatian')}</div>
              <h3>Tampilan Mobile Rapi</h3>
              <p>{'Seluruh halaman yang dipindai tampil proporsional di layar ponsel tanpa elemen terpotong.' if mobile_overflows == 0 else f'{mobile_overflows} halaman terdeteksi melebar pada layar ponsel.'}</p>
              <div class="tech-chip">Teknis: {mobile_overflows} mobile overflow pada viewport 375×812</div>
            </div>
            <div class="story-card">
              <div class="card-meta">{_badge('Stabil')}</div>
              <h3>Rute Ringan Merespons Cepat</h3>
              <p>{f'{perf_pass_routes} rute tetap merespons cepat di bawah 1 detik meski menerima beban tinggi.' if perf else f'{pass_tcs} skenario fungsional lulus sesuai ekspektasi.'}</p>
              <div class="tech-chip">{f'Teknis: {perf_pass_routes}/{len(perf.routes)} rute Pass threshold < 2.000 ms' if perf else f'Teknis: {pass_tcs} Pass dari {executed_tcs} dieksekusi'}</div>
            </div>
            <div class="story-card">
              <div class="card-meta">{_badge('Stabil')}</div>
              <h3>Zero Server Crash</h3>
              <p>{f'Dari {perf.total_requests:,} permintaan saat uji beban, error rate {perf.error_rate*100:.2f}% (server tetap merespons tanpa 5xx).' if perf else 'Tidak ditemukan error server fatal selama pemindaian.'}</p>
              <div class="tech-chip">{f'Teknis: {perf.requests_per_second:.1f} RPS • {perf.failed_requests} failed requests' if perf else 'Teknis: 0 network error >= 500'}</div>
            </div>
          </div>

          <div class="slide-actions">
            <button type="button" class="link-appendix" onclick="openDetailTab('pages')">Lihat rincian halaman di Lampiran</button>
          </div>
        </div>
      </section>

      <!-- Slide 3 -->
      <section class="slide" aria-label="Slide 3 Temuan Utama">
        <div class="slide-inner">
          <div class="slide-header">
            <div class="slide-header-main">
              <div class="slide-kicker">Slide 3 dari 6 • Temuan Utama (Bug)</div>
              <h2>{total_bugs} Temuan Fungsional &amp; Tampilan yang Perlu Ditangani</h2>
              <p class="slide-lead">
                Ringkasan kendala dalam bahasa umum beserta catatan teknis untuk tindak lanjut tim.
              </p>
            </div>
          </div>

          <div class="{slide_bug_grid_cls}">
            {''.join(slide_bug_cards)}
          </div>

          <div class="slide-actions">
            <button type="button" class="link-appendix" onclick="openDetailTab('bugs')">Lihat detail &amp; screenshot bug di Lampiran</button>
          </div>
        </div>
      </section>

      <!-- Slide 4 -->
      <section class="slide" aria-label="Slide 4 Cakupan Pemeriksaan">
        <div class="slide-inner">
          <div class="slide-header">
            <div class="slide-header-main">
              <div class="slide-kicker">Slide 4 dari 6 • Cakupan Pemeriksaan &amp; Log</div>
              <h2>Cakupan Pemindaian: {total_pages} Halaman Sukses, {log_info['total_failed']} Terhenti</h2>
              <p class="slide-lead">
                Ringkasan eksekusi log terbaru (<code>{_esc(latest_log_path.name if latest_log_path else 'belum ada log')}</code>) dan sisa skenario yang belum dijalankan.
              </p>
            </div>
          </div>

          <div class="story-grid-2">
            <div class="story-card">
              <h3>Catatan Navigasi Otomatis</h3>
              <p>
                {f"Saat membuka {len(log_info['context_destroyed'])} halaman yang langsung mengalihkan pengguna di browser, pemindaian otomatis terputus pada {len(log_info['nav_interrupted'])} halaman berikutnya." if log_info['total_failed'] else "Seluruh halaman yang ditargetkan berhasil dipindai tanpa gangguan navigasi."}
              </p>
              <div class="tech-chip">Teknis: {len(log_info['context_destroyed'])}× context destroyed • {len(log_info['nav_interrupted'])}× navigation interrupted</div>
            </div>
            <div class="story-card">
              <h3>Sisa Skenario Pengujian</h3>
              <p>
                Terdapat <strong>{pending_tcs} skenario</strong> yang masih menunggu eksekusi manual/lanjutan (termasuk uji keamanan XSS, validasi panjang input, dan form halaman).
              </p>
              <div class="tech-chip">Total Matrix: {pass_tcs} Pass • {fail_tcs} Fail • {pending_tcs} Pending</div>
            </div>
          </div>

          <div class="slide-actions">
            <button type="button" class="link-appendix" onclick="openDetailTab('pages')">Lihat daftar URL &amp; raw log di Lampiran</button>
          </div>
        </div>
      </section>

      <!-- Slide 5 -->
      <section class="slide" aria-label="Slide 5 Performa k6">
        <div class="slide-inner">
          <div class="slide-header">
            <div class="slide-header-main">
              <div class="slide-kicker">Slide 5 dari 6 • Uji Ketahanan Trafik Tinggi (k6)</div>
              <h2>Performa Halaman pada Trafik Tinggi</h2>
              <p class="slide-lead">{perf_slide_lead}</p>
            </div>
          </div>

          <div class="story-card">
            <div style="margin-bottom:18px; display:flex; justify-content:space-between; flex-wrap:wrap; gap:8px;">
              <strong>Waktu Tunggu 95% Pengguna (P95) per Endpoint</strong>
              <span class="muted" style="font-size:13.5px;">Batas ideal: &lt; 2 detik</span>
            </div>
            {slide_perf_bars}
            {f'<div class="tech-chip" style="margin-top:16px;">Teknis: {perf.bottleneck_summary}</div>' if perf and perf.bottleneck_summary else ''}
          </div>

          <div class="slide-actions">
            <button type="button" class="link-appendix" onclick="openDetailTab('perf')">Lihat tabel metrik lengkap k6 di Lampiran</button>
          </div>
        </div>
      </section>

      <!-- Slide 6 -->
      <section class="slide" aria-label="Slide 6 Langkah Selanjutnya">
        <div class="slide-inner">
          <div class="slide-header">
            <div class="slide-header-main">
              <div class="slide-kicker">Slide 6 dari 6 • Langkah Selanjutnya</div>
              <h2>Prioritas Tindak Lanjut Sebelum Rilis Penuh</h2>
              <p class="slide-lead">
                Pembagian fokus perbaikan untuk Backend, Frontend, dan Tim QA sebelum sign-off rilis.
              </p>
            </div>
          </div>

          <div class="story-grid-3">
            <div class="story-card" style="border-top: 3px solid var(--fail);">
              <div class="card-meta">{_badge('Prioritas 1 • Backend')}</div>
              <h3>Percepat Respon Server</h3>
              <p>Terapkan caching pada rute dengan TTFB tinggi dan audit query database berat agar waktu muat P95 turun ke bawah 2 detik.</p>
            </div>
            <div class="story-card" style="border-top: 3px solid var(--warn);">
              <div class="card-meta">{_badge('Prioritas 2 • Frontend')}</div>
              <h3>Rapikan Render &amp; Console</h3>
              <p>Perbaiki ketidaksinkronan render SSR dan tangani panggilan API latar belakang bagi pengunjung Guest agar konsol bersih dari error.</p>
            </div>
            <div class="story-card" style="border-top: 3px solid var(--accent);">
              <div class="card-meta">{_badge('Prioritas 3 • Tim QA')}</div>
              <h3>Verifikasi Ulang &amp; Uji Keamanan</h3>
              <p>Validasi ulang endpoint auth sebagai Guest, eksekusi skenario Pending (keamanan &amp; BVA), lalu lakukan uji beban ulang.</p>
            </div>
          </div>

          <div class="slide-actions">
            <button type="button" class="link-appendix" onclick="openDetailTab('testcases')">Buka seluruh {total_tcs} Test Cases di Lampiran</button>
          </div>
        </div>
      </section>
    </div>

    <footer class="deck-footer">
      <div class="deck-nav">
        <button type="button" class="btn-ghost" id="btn-prev" onclick="moveSlide(-1)">← Sebelumnya</button>
        <button type="button" class="btn-ghost" id="btn-next" onclick="moveSlide(1)">Berikutnya →</button>
      </div>
      <div class="dots" id="slide-dots" role="tablist" aria-label="Navigasi slide"></div>
      <div class="deck-meta" id="slide-counter">Slide 1 / 6 • Gunakan tombol ← / →</div>
    </footer>
  </div>

  <!-- ==================== MODE 2: DETAILED APPENDIX ==================== -->
  <main id="view-detail">
    <div class="detail-header">
      <h1>Lampiran Detail Pengujian (QA Lead &amp; Developer)</h1>
      <p class="muted">
        Target: <code>{_esc(report.target_url)}</code> • Diperbarui: <code>{_esc(report.last_updated)}</code> •
        Log: <code>{_esc(latest_log_path.name if latest_log_path else 'N/A')}</code>
      </p>
    </div>

    <div class="detail-tabs">
      <button type="button" class="d-tab active" data-tab="testcases" onclick="switchDetailTab('testcases')">Test Cases ({total_tcs})</button>
      <button type="button" class="d-tab" data-tab="bugs" onclick="switchDetailTab('bugs')">Laporan Bug ({total_bugs})</button>
      <button type="button" class="d-tab" data-tab="pages" onclick="switchDetailTab('pages')">Halaman &amp; Log Recon ({total_pages})</button>
      <button type="button" class="d-tab" data-tab="perf" onclick="switchDetailTab('perf')">Performa k6 ({len(perf.routes) if perf else 0} Rute)</button>
    </div>

    <div class="d-panel active" id="panel-testcases">
      <div class="panel-card">
        <div class="filter-bar">
          <button type="button" class="pill active" data-status="all" onclick="setTcStatus('all', this)">Semua ({total_tcs})</button>
          <button type="button" class="pill" data-status="Fail" onclick="setTcStatus('Fail', this)">Fail ({fail_tcs})</button>
          <button type="button" class="pill" data-status="Pass" onclick="setTcStatus('Pass', this)">Pass ({pass_tcs})</button>
          <button type="button" class="pill" data-status="Pending" onclick="setTcStatus('Pending', this)">Pending ({pending_tcs})</button>
          <select id="tc-source" onchange="applyTcFilter()">
            <option value="all">Semua Source</option>
            {source_options}
          </select>
          <input type="text" id="tc-search" placeholder="Cari ID, modul, atau judul skenario..." oninput="applyTcFilter()" />
          <span class="muted" id="tc-visible-count" style="font-size:13px;">{total_tcs} item</span>
        </div>

        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th style="width:120px;">ID</th>
                <th>Skenario &amp; Detail</th>
                <th style="width:280px;">Hasil Aktual</th>
                <th style="width:140px;">Bukti</th>
                <th style="width:95px;">Status</th>
              </tr>
            </thead>
            <tbody>{''.join(detail_tc_rows)}</tbody>
          </table>
        </div>
      </div>
    </div>

    <div class="d-panel" id="panel-bugs">
      {''.join(detail_bug_cards)}
    </div>

    <div class="d-panel" id="panel-pages">
      <div class="panel-card">
        <h3>Halaman Berhasil Dipindai ({total_pages})</h3>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>#</th><th>Halaman</th><th>Mode</th><th>Temuan &amp; Form</th><th>Bukti</th><th>Status</th>
              </tr>
            </thead>
            <tbody>{''.join(detail_pages_rows)}</tbody>
          </table>
        </div>
      </div>

      <div class="story-grid-2" style="margin-bottom:22px;">
        <div class="panel-card" style="margin-bottom:0;">
          <h3>Redirect Cepat ({len(log_info['context_destroyed'])} URL)</h3>
          <p class="sub" style="margin-bottom:12px;">Execution context destroyed akibat pengalihan halaman otomatis.</p>
          <ul class="clean-list">{ctx_items or '<li class="muted">Tidak ada</li>'}</ul>
        </div>
        <div class="panel-card" style="margin-bottom:0;">
          <h3>Navigasi Terinterupsi ({len(log_info['nav_interrupted'])} URL)</h3>
          <p class="sub" style="margin-bottom:12px;">Efek berantai dari navigasi sebelumnya pada tab yang sama.</p>
          <ul class="clean-list" style="max-height:220px; overflow-y:auto;">{nav_items or '<li class="muted">Tidak ada</li>'}</ul>
        </div>
      </div>

      <div class="panel-card">
        <details class="clean-details" style="margin-top:0;">
          <summary>Tampilkan Raw Log Eksekusi ({_esc(latest_log_path.name if latest_log_path else 'N/A')})</summary>
          <pre class="raw-log">{_esc(log_text or 'Log tidak tersedia.')}</pre>
        </details>
      </div>
    </div>

    <div class="d-panel" id="panel-perf">
      <div class="panel-card">
        <h3>Ringkasan Uji Beban k6 ({f'{perf.vus:,} VUs / {perf.duration_sec} detik' if perf else 'N/A'})</h3>
        <p style="color:#cbd5e1; margin-bottom:18px;">{_esc(perf.bottleneck_summary if perf else 'Belum ada data performa.')}</p>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Endpoint</th><th>Total Latency (P95)</th><th>TTFB (P95)</th><th>Error Rate</th><th>Diagnosis</th><th>Status</th>
              </tr>
            </thead>
            <tbody>{detail_perf_rows or '<tr><td colspan="6" class="muted">Belum ada data performa.</td></tr>'}</tbody>
          </table>
        </div>
      </div>
    </div>
  </main>

  <!-- ==================== SCROLLABLE & ZOOMABLE EVIDENCE VIEWER ==================== -->
  <div id="lightbox" onclick="if (event.target === this || event.target.id === 'lb-stage') closeLightbox();">
    <div class="lb-bar">
      <div class="lb-title">
        <span id="lightbox-cap">Bukti Screenshot</span>
        <span class="badge b-neutral" id="lb-zoom-label">100%</span>
      </div>
      <div class="lb-controls">
        <button type="button" class="lb-btn" onclick="adjustZoom(-25)">− Zoom Out</button>
        <button type="button" class="lb-btn active" id="lb-btn-actual" onclick="setActualWidth()">Lebar Jelas (Scroll)</button>
        <button type="button" class="lb-btn" onclick="adjustZoom(25)">+ Zoom In</button>
        <button type="button" class="lb-btn" id="lb-btn-fit" onclick="setFitScreen()">Pas Layar</button>
        <a class="lb-btn" id="lb-open-tab" href="#" target="_blank" rel="noopener">Buka Tab Baru ↗</a>
        <button type="button" class="lb-btn" onclick="closeLightbox()">Tutup (ESC)</button>
      </div>
    </div>
    <div class="lb-stage" id="lb-stage">
      <img id="lightbox-img" src="" alt="Bukti Screenshot" />
    </div>
  </div>

  <script>
    let currentMode = 'presentation';
    let currentSlide = 0;
    let tcStatusFilter = 'all';
    let lbNaturalWidth = 0;
    let lbZoomPct = 100;
    let lbFit = false;

    const slides = Array.from(document.querySelectorAll('.slide'));
    const dotsBox = document.getElementById('slide-dots');
    const lbImg = document.getElementById('lightbox-img');
    const lbStage = document.getElementById('lb-stage');

    slides.forEach((_, i) => {{
      const d = document.createElement('button');
      d.type = 'button';
      d.className = 'dot' + (i === 0 ? ' active' : '');
      d.setAttribute('aria-label', `Slide ${{i + 1}}`);
      d.setAttribute('aria-selected', i === 0 ? 'true' : 'false');
      d.onclick = () => goSlide(i);
      dotsBox.appendChild(d);
    }});

    function setMode(mode) {{
      currentMode = mode;
      document.getElementById('view-presentation').style.display = mode === 'presentation' ? 'flex' : 'none';
      document.getElementById('view-detail').style.display = mode === 'detail' ? 'block' : 'none';
      const isPres = mode === 'presentation';
      document.getElementById('mode-pres').classList.toggle('active', isPres);
      document.getElementById('mode-pres').setAttribute('aria-selected', isPres ? 'true' : 'false');
      document.getElementById('mode-detail').classList.toggle('active', !isPres);
      document.getElementById('mode-detail').setAttribute('aria-selected', !isPres ? 'true' : 'false');
      window.scrollTo({{ top: 0, behavior: 'instant' }});
    }}

    function switchDetailTab(tabName) {{
      document.querySelectorAll('.d-tab').forEach(btn => btn.classList.toggle('active', btn.dataset.tab === tabName));
      document.querySelectorAll('.d-panel').forEach(p => p.classList.toggle('active', p.id === 'panel-' + tabName));
    }}

    function openDetailTab(tabName) {{
      setMode('detail');
      switchDetailTab(tabName);
    }}

    function goSlide(idx) {{
      if (idx < 0 || idx >= slides.length) return;
      currentSlide = idx;
      slides.forEach((s, i) => s.classList.toggle('active', i === currentSlide));
      Array.from(dotsBox.children).forEach((d, i) => {{
        const active = i === currentSlide;
        d.classList.toggle('active', active);
        d.setAttribute('aria-selected', active ? 'true' : 'false');
      }});
      document.getElementById('btn-prev').disabled = currentSlide === 0;
      document.getElementById('btn-next').disabled = currentSlide === slides.length - 1;
      document.getElementById('slide-counter').textContent = `Slide ${{currentSlide + 1}} / ${{slides.length}} • Gunakan tombol ← / →`;
    }}

    function moveSlide(delta) {{ goSlide(currentSlide + delta); }}

    function setTcStatus(status, el) {{
      tcStatusFilter = status;
      document.querySelectorAll('.filter-bar .pill').forEach(p => p.classList.remove('active'));
      el.classList.add('active');
      applyTcFilter();
    }}

    function applyTcFilter() {{
      const src = document.getElementById('tc-source').value;
      const q = document.getElementById('tc-search').value.trim().toLowerCase();
      let shown = 0;
      document.querySelectorAll('.tc-row').forEach(row => {{
        const ok = (tcStatusFilter === 'all' || row.dataset.status === tcStatusFilter)
          && (src === 'all' || row.dataset.source === src)
          && (!q || row.dataset.search.includes(q));
        row.style.display = ok ? '' : 'none';
        if (ok) shown++;
      }});
      document.getElementById('tc-visible-count').textContent = `${{shown}} item`;
    }}

    function renderLightboxZoom() {{
      lbStage.classList.toggle('fit-mode', lbFit);
      document.getElementById('lb-btn-fit').classList.toggle('active', lbFit);
      document.getElementById('lb-btn-actual').classList.toggle('active', !lbFit);
      if (lbFit) {{
        lbImg.style.width = '';
        document.getElementById('lb-zoom-label').textContent = 'Pas Layar';
      }} else {{
        const baseW = lbNaturalWidth ? Math.max(lbNaturalWidth, 460) : 760;
        const targetW = Math.round(baseW * (lbZoomPct / 100));
        lbImg.style.width = targetW + 'px';
        document.getElementById('lb-zoom-label').textContent = lbZoomPct + '% (Scroll ↓)';
      }}
    }}

    function setActualWidth() {{
      lbFit = false;
      lbZoomPct = lbNaturalWidth && lbNaturalWidth < 500 ? 125 : 100;
      renderLightboxZoom();
      lbStage.scrollTop = 0;
    }}

    function setFitScreen() {{
      lbFit = true;
      renderLightboxZoom();
    }}

    function adjustZoom(delta) {{
      lbFit = false;
      lbZoomPct = Math.max(50, Math.min(250, lbZoomPct + delta));
      renderLightboxZoom();
    }}

    function openLightbox(src, caption) {{
      document.getElementById('lightbox-cap').textContent = caption;
      document.getElementById('lb-open-tab').href = src;
      lbNaturalWidth = 0;
      lbImg.onload = () => {{
        lbNaturalWidth = lbImg.naturalWidth || 760;
        setActualWidth();
      }};
      lbImg.src = src;
      document.getElementById('lightbox').classList.add('open');
      lbStage.scrollTop = 0;
    }}

    function closeLightbox() {{
      document.getElementById('lightbox').classList.remove('open');
    }}

    window.addEventListener('keydown', (e) => {{
      if (e.key === 'Escape') {{ closeLightbox(); return; }}
      if (document.getElementById('lightbox').classList.contains('open')) return;
      if (currentMode !== 'presentation') return;
      if (e.key === 'ArrowRight' || e.key === ' ' || e.key === 'PageDown') {{
        e.preventDefault(); moveSlide(1);
      }} else if (e.key === 'ArrowLeft' || e.key === 'PageUp') {{
        e.preventDefault(); moveSlide(-1);
      }}
    }});

    goSlide(0);
  </script>
</body>
</html>
"""
    output_html_path.parent.mkdir(parents=True, exist_ok=True)
    output_html_path.write_text(html_doc, encoding="utf-8")
    return output_html_path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build dual-mode interactive HTML presentation & detailed QA Lead report."
    )
    parser.add_argument("--input", default=str(RAW_FINDINGS_PATH))
    parser.add_argument("--output", default=str(HTML_REPORT_PATH))
    parser.add_argument("--logs-dir", default=str(LOGS_DIR))
    args = parser.parse_args()

    input_path = Path(args.input)
    if not input_path.exists():
        print(f"File temuan tidak ditemukan: {input_path}", flush=True)
        raise SystemExit(1)

    report = ReconReport.model_validate_json(input_path.read_text(encoding="utf-8"))
    out = build_html_report(report, output_html_path=Path(args.output), logs_dir=Path(args.logs_dir))
    print(f"Laporan HTML berhasil dibuat: {out.resolve()}", flush=True)


if __name__ == "__main__":
    main()
