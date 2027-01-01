import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright

from src.models import AuthMode, BugItem, ReconReport, TestCaseItem
from src.reporting.report_builder import build_qa_report
from src.workers.recon_worker import (
    SESSION_META_PATH,
    build_session_storage_init_script,
    format_module_name,
    is_auth_flow_url,
    load_session_storage,
    normalize_url,
)
from src.workers.record_worker import (
    extract_response_snippet,
    should_ignore_4xx_response,
    should_ignore_console_error,
)

OUTPUT_DIR = Path("output")
EVIDENCE_DIR = OUTPUT_DIR / "evidence"
RAW_FINDINGS_PATH = OUTPUT_DIR / "raw_findings.json"
EXCEL_REPORT_PATH = OUTPUT_DIR / "Manual_Testing_Report.xlsx"
SESSION_PATH = OUTPUT_DIR / "session.json"
SESSION_STORAGE_PATH = OUTPUT_DIR / "session_storage.json"


def _safe_slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_")[:48] or "form"


def _next_id(items: list[Any], prefix: str) -> str:
    max_num = 0
    for item in items:
        match = re.search(r"(\d+)$", getattr(item, "id", ""))
        if match:
            max_num = max(max_num, int(match.group(1)))
    return f"{prefix}-{max_num + 1:03d}"


def _resolve_field_locator(page, field_meta: dict[str, Any]):
    field_id = str(field_meta.get("id") or "").strip()
    field_name = str(field_meta.get("name") or "").strip()
    label = str(field_meta.get("label") or "").strip()
    placeholder = str(field_meta.get("placeholder") or "").strip()

    if field_id:
        loc = page.locator(f"#{field_id}").first
        if loc.count() > 0:
            return loc, f"#{field_id}"
    if field_name:
        loc = page.locator(f'[name="{field_name}"]').first
        if loc.count() > 0:
            return loc, f'[name="{field_name}"]'
    if label:
        loc = page.get_by_label(label, exact=False).first
        if loc.count() > 0:
            return loc, f'label="{label}"'
    if placeholder:
        loc = page.get_by_placeholder(placeholder, exact=False).first
        if loc.count() > 0:
            return loc, f'placeholder="{placeholder}"'
    return None, field_id or field_name or label or "unknown"


def _capture_sync_session_storage(page) -> dict[str, str]:
    try:
        data = page.evaluate(
            """() => {
                const items = {};
                for (let i = 0; i < window.sessionStorage.length; i++) {
                    const key = window.sessionStorage.key(i);
                    if (key !== null) {
                        items[key] = window.sessionStorage.getItem(key) ?? "";
                    }
                }
                return items;
            }"""
        )
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def run_form_automation(
    url: str,
    field_entries: list[dict[str, Any]],
    expected_url_contains: str = "",
    expected_text: str = "",
    headed: bool = True,
    slow_mo: int = 350,
    save_session: bool = False,
    raw_findings_path: Path = RAW_FINDINGS_PATH,
    excel_path: Path = EXCEL_REPORT_PATH,
    session_path: Path = SESSION_PATH,
    session_storage_path: Path = SESSION_STORAGE_PATH,
    evidence_dir: Path = EVIDENCE_DIR,
) -> int:
    target_url = url.strip()
    is_login_page = is_auth_flow_url(target_url)
    use_saved = (not is_login_page) and (session_path.exists() or session_storage_path.exists())
    auth_mode: AuthMode = "authenticated" if use_saved else "guest"

    failures: list[str] = []
    filled_summary: list[str] = []
    server_errors: list[str] = []
    client_errors: list[str] = []
    console_errors: list[str] = []
    final_url = target_url
    evidence_rel = "N/A"
    evidence_dir.mkdir(parents=True, exist_ok=True)

    print(
        f"Memulai Form Automation ({'Headed' if headed else 'Headless'}) pada: {target_url}",
        flush=True,
    )

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=not headed,
            slow_mo=slow_mo if headed else 0,
        )
        context_kwargs: dict[str, Any] = {"viewport": {"width": 1280, "height": 800}}
        if use_saved and session_path.exists():
            context_kwargs["storage_state"] = str(session_path)
            print(f"Memuat sesi dari {session_path}", flush=True)

        context = browser.new_context(**context_kwargs)
        if use_saved:
            ss_data = load_session_storage(session_storage_path)
            if ss_data:
                context.add_init_script(build_session_storage_init_script(ss_data))

        page = context.new_page()

        def _on_console(msg) -> None:
            if msg.type == "error" and not should_ignore_console_error(msg.text):
                console_errors.append(msg.text.splitlines()[0].strip()[:180])

        def _on_page_error(err) -> None:
            txt = str(err).splitlines()[0].strip()[:180]
            if not should_ignore_console_error(txt):
                console_errors.append(txt)

        def _on_response(resp) -> None:
            if resp.status >= 500:
                snippet = ""
                try:
                    snippet = extract_response_snippet(resp.text(), max_len=200)
                except Exception:
                    pass
                entry = f"{resp.status} {resp.request.method} {resp.url}"
                if snippet:
                    entry = f"{entry} | {snippet}"
                server_errors.append(entry)
            elif 400 <= resp.status < 500 and not should_ignore_4xx_response(resp.status, resp.url, auth_mode):
                snippet = ""
                try:
                    snippet = extract_response_snippet(resp.text(), max_len=200)
                except Exception:
                    pass
                entry = f"{resp.status} {resp.request.method} {resp.url}"
                if snippet:
                    entry = f"{entry} | {snippet}"
                client_errors.append(entry)

        page.on("console", _on_console)
        page.on("pageerror", _on_page_error)
        page.on("response", _on_response)

        try:
            page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
            try:
                page.wait_for_load_state("networkidle", timeout=8000)
            except PlaywrightTimeoutError:
                pass

            for entry in field_entries:
                value = str(entry.get("value") or "")
                tag = str(entry.get("tag") or "input").lower()
                ftype = str(entry.get("type") or "").lower()
                display_name = str(entry.get("display_name") or entry.get("name") or entry.get("id") or "field")

                if not value and ftype not in ("checkbox", "radio"):
                    continue

                locator, matched_sel = _resolve_field_locator(page, entry)
                if locator is None:
                    failures.append(f"Field '{display_name}' tidak ditemukan di DOM ({matched_sel})")
                    continue

                locator.scroll_into_view_if_needed()
                locator.wait_for(state="visible", timeout=10000)

                if tag == "select":
                    locator.select_option(value)
                elif ftype in ("checkbox", "radio"):
                    if value.lower() in ("true", "1", "yes", "ya", "on"):
                        locator.check()
                    elif ftype == "checkbox":
                        locator.uncheck()
                else:
                    locator.fill(value)

                masked = "***" if ftype == "password" else value
                filled_summary.append(f"{display_name}={masked}")
                print(f"  [Isi] {display_name} ({matched_sel}) = {masked}", flush=True)

            submit_btn = page.locator(
                'form button[type="submit"], form input[type="submit"], button[type="submit"]'
            ).first
            if submit_btn.count() > 0:
                print("  [Klik] Tombol submit form...", flush=True)
                submit_btn.scroll_into_view_if_needed()
                submit_btn.click()
            else:
                print("  [Info] Tombol submit eksplisit tidak ditemukan, menekan Enter...", flush=True)
                page.keyboard.press("Enter")

            try:
                page.wait_for_load_state("networkidle", timeout=10000)
            except PlaywrightTimeoutError:
                pass
            page.wait_for_timeout(1200 if headed else 400)

            final_url = page.url
            body_text = page.inner_text("body")

            if expected_url_contains.strip():
                if expected_url_contains.strip().lower() not in final_url.lower():
                    failures.append(
                        f"URL akhir '{final_url}' tidak memuat '{expected_url_contains.strip()}'"
                    )

            if expected_text.strip():
                if expected_text.strip().lower() not in body_text.lower():
                    failures.append(
                        f"Teks '{expected_text.strip()}' tidak ditemukan di halaman akhir ({final_url})"
                    )

            if server_errors:
                failures.append(f"Terjadi error server 5xx: {server_errors[0]}")
            if client_errors and not expected_text.strip():
                failures.append(f"Terjadi error response 4xx: {client_errors[0]}")
            if console_errors:
                failures.append(f"Console/Page error: {console_errors[0]}")

            shot_name = f"form_auto_{_safe_slug(urlparse(target_url).path or 'root')}.png"
            shot_path = evidence_dir / shot_name
            if failures:
                try:
                    page.evaluate(
                        """(msg) => {
                            const bar = document.createElement('div');
                            bar.id = '__qa_form_err_bar__';
                            Object.assign(bar.style, {
                                position: 'fixed', left: '12px', right: '12px', bottom: '12px',
                                zIndex: '2147483647', background: 'rgba(9,13,22,0.95)',
                                color: '#fecaca', border: '2px solid #ef4444', borderRadius: '10px',
                                padding: '10px 14px', fontFamily: 'Consolas, monospace',
                                fontSize: '12px', pointerEvents: 'none',
                            });
                            bar.textContent = '[FORM AUTO FAIL] ' + msg;
                            (document.body || document.documentElement).appendChild(bar);
                        }""",
                        "; ".join(failures)[:340],
                    )
                except Exception:
                    pass
            page.screenshot(path=str(shot_path), full_page=False)
            if failures:
                try:
                    page.evaluate("() => { const e = document.getElementById('__qa_form_err_bar__'); if (e) e.remove(); }")
                except Exception:
                    pass
            evidence_rel = f"evidence/{shot_name}"

            if save_session and not failures and not is_auth_flow_url(final_url):
                session_path.parent.mkdir(parents=True, exist_ok=True)
                context.storage_state(path=str(session_path))
                ss_out = _capture_sync_session_storage(page)
                session_storage_path.write_text(json.dumps(ss_out, indent=2), encoding="utf-8")
                meta_path = session_path.parent / SESSION_META_PATH.name
                meta_path.write_text(
                    json.dumps(
                        {
                            "post_auth_url": normalize_url(final_url),
                            "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        },
                        indent=2,
                    ),
                    encoding="utf-8",
                )
                print(f"  [Sesi] Sesi terautentikasi & post_auth_url disimpan ({final_url})", flush=True)

            if headed:
                page.wait_for_timeout(1500)
        except Exception as exc:
            failures.append(f"Exception saat menjalankan form automation: {exc}")
        finally:
            context.close()
            browser.close()

    status = "Fail" if failures else "Pass"
    actual = (
        "; ".join(failures)
        if failures
        else f"Form berhasil dikirim pada {target_url} -> URL akhir: {final_url}"
    )

    report = (
        ReconReport.model_validate_json(raw_findings_path.read_text(encoding="utf-8"))
        if raw_findings_path.exists()
        else ReconReport(target_url=target_url)
    )
    module_name = format_module_name(target_url)
    tc_id = _next_id(report.test_cases, "TC")
    expected_parts = []
    if expected_url_contains.strip():
        expected_parts.append(f"URL mengandung '{expected_url_contains.strip()}'")
    if expected_text.strip():
        expected_parts.append(f"Muncul teks '{expected_text.strip()}'")
    expected_str = "; ".join(expected_parts) or "Form tersubmit normal tanpa error server."

    report.test_cases.append(
        TestCaseItem(
            id=tc_id,
            module=module_name,
            test_type="Positive",
            title=f"Form Automation: {urlparse(target_url).path or '/'}",
            pre_condition=f"Pengguna mengakses {target_url}",
            steps=(
                f"1. Buka {target_url}\n"
                f"2. Isi field: {', '.join(filled_summary) if filled_summary else '(kosong)'}\n"
                "3. Klik tombol submit dan verifikasi halaman akhir"
            ),
            test_data=", ".join(filled_summary) if filled_summary else "Input kosong",
            expected=expected_str,
            actual=actual,
            status=status,
            source="Custom UI",
            evidence=evidence_rel,
            attachment_passed=evidence_rel if status == "Pass" else "",
        )
    )

    if status == "Fail":
        bug_id = _next_id(report.bugs, "BUG")
        report.bugs.append(
            BugItem(
                id=bug_id,
                module=module_name,
                title=f"Form Automation gagal pada {urlparse(target_url).path or '/'}",
                severity="High",
                priority="P1 - High",
                steps=(
                    f"1. Buka {target_url}\n"
                    f"2. Isi field: {', '.join(filled_summary) if filled_summary else '(kosong)'}\n"
                    "3. Klik submit"
                ),
                expected=expected_str,
                actual=actual,
                evidence=evidence_rel,
                source="Custom UI",
                auth_mode=auth_mode,
            )
        )

    report.last_updated = datetime.now(timezone.utc).isoformat(timespec="seconds")
    raw_findings_path.parent.mkdir(parents=True, exist_ok=True)
    raw_findings_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    build_qa_report(report, excel_path)

    print(f"[{status}] {tc_id} -> {actual}", flush=True)
    print(f"Evidence: {evidence_rel} | Laporan Excel diperbarui: {excel_path.resolve()}", flush=True)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run path-aware dynamic form automation with optional headed browser preview."
    )
    parser.add_argument("--url", required=True)
    parser.add_argument("--fields-json", required=True, help="JSON list of field metadata + value.")
    parser.add_argument("--expected-url-contains", default="")
    parser.add_argument("--expected-text", default="")
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--slow-mo", type=int, default=350)
    parser.add_argument("--save-session", action="store_true")
    parser.add_argument("--input", default=str(RAW_FINDINGS_PATH))
    parser.add_argument("--output-excel", default=str(EXCEL_REPORT_PATH))
    args = parser.parse_args()

    entries = json.loads(args.fields_json)
    if not isinstance(entries, list):
        raise SystemExit("--fields-json harus berupa JSON array.")

    code = run_form_automation(
        url=args.url,
        field_entries=entries,
        expected_url_contains=args.expected_url_contains,
        expected_text=args.expected_text,
        headed=args.headed,
        slow_mo=args.slow_mo,
        save_session=args.save_session,
        raw_findings_path=Path(args.input),
        excel_path=Path(args.output_excel),
    )
    raise SystemExit(code)


if __name__ == "__main__":
    main()
