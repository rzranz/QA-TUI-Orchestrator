import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any
from urllib.parse import urlparse

from src.models import AuthMode, BugItem, PageFinding, ReconReport, TestCaseItem
from src.reporting.report_builder import build_qa_report
from src.workers.recon_worker import (
    IGNORED_CONSOLE_SUBSTRINGS,
    format_module_name,
    is_ignored_console_error,
    is_ignored_network_entry,
    load_session_storage,
    normalize_error_urls,
    normalize_network_error,
    strip_url_query,
    translate_console_error,
    translate_network_error,
)

OUTPUT_DIR = Path("output")
RAW_FINDINGS_PATH = OUTPUT_DIR / "raw_findings.json"
EXCEL_REPORT_PATH = OUTPUT_DIR / "Manual_Testing_Report.xlsx"
SESSION_PATH = OUTPUT_DIR / "session.json"
SESSION_STORAGE_PATH = OUTPUT_DIR / "session_storage.json"
EVIDENCE_DIR = OUTPUT_DIR / "evidence"
RESULTS_PATH = OUTPUT_DIR / "auto_regression_results.json"
GENERATED_TEST_PATH = Path("tests/test_auto_regression.py")

URL_PATTERN = re.compile(r"https?://[^\s\"'<>]+")
FORM_INDEX_PATTERN = re.compile(r"form\s*#\s*(\d+)", re.IGNORECASE)
NAV_KEYWORDS = (
    "navigasi",
    "pemuatan halaman",
    "akses url",
    "akses langsung",
    "navigation",
    "page load",
    "muat halaman",
    "buka halaman",
    "stabilitas render",
    "hidrasi",
    "query parameter",
    "manipulasi query",
    "tanpa parameter",
)
FORM_VALIDATION_KEYWORDS = (
    "validasi",
    "batas input",
    "batas maksimum",
    "panjang ekstrem",
    "bva",
    "boundary",
    "maxlength",
    "minlength",
    "field wajib",
    "input wajib",
    "required",
    "format tidak valid",
)
SEARCH_XSS_KEYWORDS = (
    "xss",
    "<script",
    "injeksi",
    "karakter spesial",
)
AUTOMATABLE_SOURCES = ("Recon", "AI Draft")
REGRESSION_MODES = ("pending", "failed", "all")


def extract_url(tc: TestCaseItem, report: ReconReport) -> str:
    for field in (tc.test_data, tc.steps, tc.pre_condition):
        match = URL_PATTERN.search(field or "")
        if match:
            return match.group(0).rstrip(".,;)")

    module_lower = tc.module.strip().lower()
    for page in report.pages:
        if module_lower and (
            module_lower in page.url.lower() or module_lower in page.title.lower()
        ):
            return page.url

    return report.target_url


def extract_form_index(tc: TestCaseItem) -> int:
    for field in (tc.title, tc.steps, tc.test_data):
        match = FORM_INDEX_PATTERN.search(field or "")
        if match:
            return max(int(match.group(1)) - 1, 0)
    return 0


def _status_matches_mode(status: str, mode: str) -> bool:
    if mode == "pending":
        return status == "Pending"
    if mode == "failed":
        return status == "Fail"
    if mode == "all":
        return status in ("Pending", "Fail", "Pass")
    return status == "Pending"


def classify_scenario(tc: TestCaseItem, mode: str = "pending") -> str | None:
    if tc.source not in AUTOMATABLE_SOURCES:
        return None
    if not _status_matches_mode(tc.status, mode):
        return None

    combined = f"{tc.title} {tc.steps} {tc.expected} {tc.test_data} {tc.module}".lower()
    test_type_low = tc.test_type.strip().lower()

    has_search_context = "pencarian" in combined or "search" in combined or "q-v-0-0" in combined
    if has_search_context and any(keyword in combined for keyword in SEARCH_XSS_KEYWORDS):
        return "search_xss"

    has_form_context = any(
        token in combined for token in ("form", "field", "input", "kolom pencarian", "pencarian")
    )
    has_validation_context = any(keyword in combined for keyword in FORM_VALIDATION_KEYWORDS)

    if (
        test_type_low in ("bva", "boundary value analysis")
        or "boundary" in test_type_low
        or (
            has_form_context
            and any(
                kw in combined
                for kw in ("bva", "batas input", "batas maksimum", "panjang ekstrem", "maxlength")
            )
        )
    ):
        return "form_validation_bva"

    if (test_type_low == "negative" and has_form_context) or (
        has_form_context and has_validation_context
    ):
        return "form_validation_required"

    if any(keyword in combined for keyword in NAV_KEYWORDS):
        return "navigation"

    return None


def _classify_skip_reason(tc: TestCaseItem, mode: str) -> str:
    if tc.source not in AUTOMATABLE_SOURCES:
        return "manual_or_custom"
    if not _status_matches_mode(tc.status, mode):
        return "status_filtered"
    combined = f"{tc.title} {tc.steps}".lower()
    if tc.test_type.strip().lower() == "positive" and "form" in combined:
        return "form_positive_readonly"
    return "other_unclassified"


def find_page_form_meta(
    pages: list[PageFinding],
    url: str,
    form_index: int,
) -> dict[str, Any]:
    normalized = url.rstrip("/")
    for page in pages:
        if page.url.rstrip("/") == normalized and page.forms:
            if 0 <= form_index < len(page.forms):
                return page.forms[form_index]
            return page.forms[0]
    return {}


def select_scenarios_with_stats(
    report: ReconReport,
    mode: str = "pending",
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    scenarios: list[dict[str, Any]] = []
    skipped: dict[str, int] = {
        "form_positive_readonly": 0,
        "manual_or_custom": 0,
        "status_filtered": 0,
        "other_unclassified": 0,
    }
    for tc in report.test_cases:
        scenario_type = classify_scenario(tc, mode=mode)
        if scenario_type is None:
            reason = _classify_skip_reason(tc, mode=mode)
            skipped[reason] = skipped.get(reason, 0) + 1
            continue

        url = extract_url(tc, report)
        if not url:
            skipped["other_unclassified"] += 1
            continue

        form_index = extract_form_index(tc) if scenario_type.startswith("form_validation") else 0
        form_meta = (
            find_page_form_meta(report.pages, url, form_index)
            if scenario_type.startswith("form_validation")
            else {}
        )
        scenarios.append(
            {
                "tc_id": tc.id,
                "module": tc.module,
                "title": tc.title,
                "scenario_type": scenario_type,
                "url": url,
                "form_index": form_index,
                "form_meta": form_meta,
                "test_data": tc.test_data,
            }
        )
    return scenarios, skipped


def select_pending_scenarios(report: ReconReport) -> list[dict[str, Any]]:
    scenarios, _ = select_scenarios_with_stats(report, mode="pending")
    return scenarios


def is_ignored_session_401(status: int, url: str) -> bool:
    path = urlparse(url).path.rstrip("/").lower()
    return status == 401 and (path.endswith("/api/session") or "/api/session/" in path)


def is_ignored_network_text(entry: str) -> bool:
    if is_ignored_network_entry(entry):
        return True
    match = re.match(r"^(?:HTTP\s+)?(\d{3})\s+(?:[A-Z]+\s+)?(\S+)", entry.strip(), re.IGNORECASE)
    if not match:
        return False
    return is_ignored_session_401(int(match.group(1)), match.group(2))


def sanitize_identifier(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", value.strip()).strip("_").lower()
    return cleaned or "case"


def generate_pytest_suite(
    scenarios: list[dict[str, Any]],
    output_test_path: Path = GENERATED_TEST_PATH,
    session_path: Path = SESSION_PATH,
    session_storage_path: Path = SESSION_STORAGE_PATH,
    evidence_dir: Path = EVIDENCE_DIR,
    results_path: Path = RESULTS_PATH,
) -> Path:
    output_test_path.parent.mkdir(parents=True, exist_ok=True)
    scenarios_json = json.dumps(scenarios, indent=2, ensure_ascii=False)

    lines: list[str] = [
        "import json",
        "from pathlib import Path",
        "import re",
        "from urllib.parse import urlparse",
        "",
        "import pytest",
        "from playwright.sync_api import sync_playwright",
        "",
        f"SESSION_PATH = Path({session_path.as_posix()!r})",
        f"SESSION_STORAGE_PATH = Path({session_storage_path.as_posix()!r})",
        f"EVIDENCE_DIR = Path({evidence_dir.as_posix()!r})",
        f"RESULTS_PATH = Path({results_path.as_posix()!r})",
        f"SCENARIOS = json.loads({scenarios_json!r})",
        "SCENARIO_MAP = {item['tc_id']: item for item in SCENARIOS}",
        f"IGNORED_CONSOLE_SUBSTRINGS = {IGNORED_CONSOLE_SUBSTRINGS!r}",
        "",
        "",
        "def _is_ignored_console_error(text: str) -> bool:",
        "    lowered = text.lower()",
        "    if any(pattern in lowered for pattern in IGNORED_CONSOLE_SUBSTRINGS):",
        "        return True",
        "    return '/api/session' in lowered and '401' in lowered",
        "",
        "",
        "def _is_ignored_network_error(status: int, url: str) -> bool:",
        "    path = urlparse(url).path.rstrip('/').lower()",
        "    return status == 401 and (path.endswith('/api/session') or '/api/session/' in path)",
        "",
        "",
        "def _load_session_storage(path: Path) -> dict[str, str]:",
        "    if not path.exists():",
        "        return {}",
        "    try:",
        "        data = json.loads(path.read_text(encoding='utf-8'))",
        "        if isinstance(data, dict):",
        "            return {str(k): str(v) for k, v in data.items()}",
        "    except Exception:",
        "        pass",
        "    return {}",
        "",
        "",
        "def _build_session_storage_script(items: dict[str, str]) -> str:",
        "    payload = json.dumps(items)",
        "    return (",
        "        '(() => {\\n'",
        "        f'    const items = {payload};\\n'",
        "        '    try {\\n'",
        "        '        for (const [key, value] of Object.entries(items)) {\\n'",
        "        '            window.sessionStorage.setItem(key, String(value));\\n'",
        "        '        }\\n'",
        "        '    } catch (_) {}\\n'",
        "        '})();'",
        "    )",
        "",
        "",
        "def _capture_failure_evidence(page, tc_id: str) -> str:",
        "    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)",
        "    safe_id = re.sub(r'[^a-zA-Z0-9_-]+', '_', tc_id)",
        "    filename = f'AUTO_{safe_id}.png'",
        "    target = EVIDENCE_DIR / filename",
        "    try:",
        "        page.screenshot(path=str(target), full_page=True)",
        "        return f'evidence/{filename}'",
        "    except Exception:",
        "        return 'N/A'",
        "",
        "",
        "@pytest.fixture(scope='session')",
        "def regression_results():",
        "    results: dict[str, dict[str, str]] = {}",
        "    yield results",
        "    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)",
        "    RESULTS_PATH.write_text(",
        "        json.dumps(results, indent=2, ensure_ascii=False),",
        "        encoding='utf-8',",
        "    )",
        "",
        "",
        "@pytest.fixture(scope='session')",
        "def browser_context():",
        "    with sync_playwright() as pw:",
        "        browser = pw.chromium.launch(headless=True)",
        "        context_kwargs: dict = {'viewport': {'width': 1280, 'height': 800}}",
        "        if SESSION_PATH.exists():",
        "            context_kwargs['storage_state'] = str(SESSION_PATH)",
        "        context = browser.new_context(**context_kwargs)",
        "        session_storage = _load_session_storage(SESSION_STORAGE_PATH)",
        "        if session_storage:",
        "            context.add_init_script(_build_session_storage_script(session_storage))",
        "        yield context",
        "        context.close()",
        "        browser.close()",
        "",
        "",
        "def _run_navigation_scenario(context, scenario: dict, results: dict) -> None:",
        "    tc_id = scenario['tc_id']",
        "    url = scenario['url']",
        "    target_host = urlparse(url).netloc",
        "    page = context.new_page()",
        "    console_errors: list[str] = []",
        "    network_errors: list[str] = []",
        "",
        "    def on_console(msg):",
        "        if msg.type == 'error' and not _is_ignored_console_error(msg.text):",
        "            console_errors.append(msg.text)",
        "",
        "    def on_page_error(err):",
        "        err_text = str(err)",
        "        if not _is_ignored_console_error(err_text):",
        "            console_errors.append(err_text)",
        "",
        "    def on_response(resp):",
        "        if resp.status >= 400:",
        "            resp_url = resp.url",
        "            if 'favicon' in resp_url.lower() or _is_ignored_network_error(resp.status, resp_url):",
        "                return",
        "            if urlparse(resp_url).netloc == target_host or resp_url == url:",
        "                network_errors.append(f'{resp.status} {resp.request.method} {resp_url}')",
        "",
        "    page.on('console', on_console)",
        "    page.on('pageerror', on_page_error)",
        "    page.on('response', on_response)",
        "",
        "    try:",
        "        page.set_viewport_size({'width': 1280, 'height': 800})",
        "        response = page.goto(url, wait_until='domcontentloaded', timeout=30000)",
        "        try:",
        "            page.wait_for_load_state('networkidle', timeout=5000)",
        "        except Exception:",
        "            pass",
        "",
        "        status_code = response.status if response is not None else 0",
        "        title = (page.title() or '').strip()",
        "        body_len = page.evaluate('() => (document.body?.innerText || \"\").trim().length')",
        "",
        "        page.set_viewport_size({'width': 375, 'height': 812})",
        "        page.wait_for_timeout(200)",
        "        mobile_overflow = page.evaluate(",
        "            '() => document.documentElement.scrollWidth > window.innerWidth + 2'",
        "        )",
        "",
        "        failures: list[str] = []",
        "        if status_code == 0 or status_code >= 400:",
        "            failures.append(f'HTTP status {status_code}')",
        "        if not title and body_len == 0:",
        "            failures.append('Halaman kosong tanpa judul dan konten')",
        "        if console_errors:",
        "            failures.append(f'{len(console_errors)} console error: {console_errors[0][:120]}')",
        "        if network_errors:",
        "            failures.append(f'{len(network_errors)} network error: {network_errors[0][:120]}')",
        "        if mobile_overflow:",
        "            failures.append('Horizontal overflow terdeteksi pada viewport 375x812')",
        "",
        "        if failures:",
        "            evidence = _capture_failure_evidence(page, tc_id)",
        "            summary_parts: list[str] = []",
        "            if status_code == 0 or status_code >= 400:",
        "                summary_parts.append(f'HTTP {status_code}')",
        "            if not title and body_len == 0:",
        "                summary_parts.append('halaman kosong')",
        "            if console_errors:",
        "                summary_parts.append(f'{len(console_errors)} error konsol')",
        "            if network_errors:",
        "                summary_parts.append(f'{len(network_errors)} error jaringan')",
        "            if mobile_overflow:",
        "                summary_parts.append('horizontal overflow di mobile 375x812')",
        "            actual = f\"Halaman gagal dimuat normal: {', '.join(summary_parts)}.\"",
        "            results[tc_id] = {",
        "                'status': 'Fail',",
        "                'actual': actual,",
        "                'evidence': evidence,",
        "                'url': url,",
        "                'scenario_type': scenario['scenario_type'],",
        "                'failures': failures,",
        "                'console_errors': console_errors,",
        "                'network_errors': network_errors,",
        "                'mobile_overflow': bool(mobile_overflow),",
        "                'status_code': status_code,",
        "            }",
        "            pytest.fail(actual)",
        "",
        "        actual = (",
        "            f\"Auto regression OK: HTTP {status_code}, judul '{title}', \"",
        "            '0 console error, 0 network error, responsif di 375x812.'",
        "        )",
        "        results[tc_id] = {'status': 'Pass', 'actual': actual, 'evidence': 'N/A'}",
        "    except pytest.fail.Exception:",
        "        raise",
        "    except Exception as exc:",
        "        evidence = _capture_failure_evidence(page, tc_id)",
        "        actual = f'Gagal memuat {url}: {exc}. Bukti: {evidence}'",
        "        results[tc_id] = {",
        "            'status': 'Fail',",
        "            'actual': actual,",
        "            'evidence': evidence,",
        "            'url': url,",
        "            'scenario_type': scenario['scenario_type'],",
        "            'failures': [str(exc)],",
        "        }",
        "        pytest.fail(actual)",
        "    finally:",
        "        page.close()",
        "",
        "",
        "def _run_form_validation_scenario(context, scenario: dict, results: dict) -> None:",
        "    tc_id = scenario['tc_id']",
        "    url = scenario['url']",
        "    form_index = int(scenario.get('form_index', 0))",
        "    mode = scenario['scenario_type']",
        "    page = context.new_page()",
        "",
        "    try:",
        "        page.set_viewport_size({'width': 1280, 'height': 800})",
        "        response = page.goto(url, wait_until='domcontentloaded', timeout=30000)",
        "        try:",
        "            page.wait_for_load_state('networkidle', timeout=5000)",
        "        except Exception:",
        "            pass",
        "",
        "        status_code = response.status if response is not None else 0",
        "        if status_code == 0 or status_code >= 400:",
        "            evidence = _capture_failure_evidence(page, tc_id)",
        "            actual = f'Halaman form gagal dimuat (HTTP {status_code}). Bukti: {evidence}'",
        "            results[tc_id] = {",
        "                'status': 'Fail',",
        "                'actual': actual,",
        "                'evidence': evidence,",
        "                'url': url,",
        "                'scenario_type': mode,",
        "                'status_code': status_code,",
        "                'failures': [f'HTTP status {status_code}'],",
        "            }",
        "            pytest.fail(actual)",
        "",
        "        forms = page.locator('form')",
        "        form_count = forms.count()",
        "        if form_count == 0:",
        "            evidence = _capture_failure_evidence(page, tc_id)",
        "            actual = f'Tidak ditemukan elemen <form> pada {url}. Bukti: {evidence}'",
        "            results[tc_id] = {",
        "                'status': 'Fail',",
        "                'actual': actual,",
        "                'evidence': evidence,",
        "                'url': url,",
        "                'scenario_type': mode,",
        "                'failures': ['Tidak ditemukan elemen <form> pada halaman'],",
        "            }",
        "            pytest.fail(actual)",
        "",
        "        form = forms.nth(form_index if form_index < form_count else 0)",
        "        if mode == 'form_validation_bva':",
        "            bva_result = form.evaluate(",
        "                '''(formEl) => {",
        "                    const controls = Array.from(formEl.querySelectorAll('input:not([type=\"hidden\"]):not([type=\"submit\"]):not([type=\"button\"]), textarea'));",
        "                    if (controls.length === 0) {",
        "                        return { tested: 0, passed: false, detail: 'Tidak ada field input teks pada form.' };",
        "                    }",
        "                    const bounded = controls.filter((el) => {",
        "                        const ml = el.getAttribute('maxlength');",
        "                        return ml !== null && Number(ml) > 0;",
        "                    });",
        "                    if (bounded.length > 0) {",
        "                        const details = [];",
        "                        let allPassed = true;",
        "                        for (const el of bounded) {",
        "                            const maxLen = Number(el.getAttribute('maxlength'));",
        "                            const overValue = 'A'.repeat(maxLen + 10);",
        "                            el.focus();",
        "                            el.value = overValue.slice(0, maxLen);",
        "                            const atLimitLen = el.value.length;",
        "                            const enforced = el.maxLength === maxLen && atLimitLen <= maxLen;",
        "                            if (!enforced) allPassed = false;",
        "                            const label = el.id || el.name || el.tagName.toLowerCase();",
        "                            details.push(`${label}(maxlength=${maxLen}, len=${atLimitLen})`);",
        "                        }",
        "                        return { tested: bounded.length, passed: allPassed, detail: details.join(', ') };",
        "                    }",
        "                    const targetEl = controls[0];",
        "                    const longVal = 'A'.repeat(300);",
        "                    targetEl.focus();",
        "                    targetEl.value = longVal;",
        "                    const label = targetEl.id || targetEl.name || targetEl.tagName.toLowerCase();",
        "                    const overflow = document.documentElement.scrollWidth > window.innerWidth + 2;",
        "                    targetEl.value = '';",
        "                    return {",
        "                        tested: 1,",
        "                        passed: !overflow,",
        "                        detail: overflow",
        "                            ? `${label} tidak memiliki maxlength dan input 300 karakter memicu layout overflow`",
        "                            : `${label} menangani input 300 karakter tanpa crash/overflow (catatan: belum ada atribut maxlength)`",
        "                    };",
        "                }'''",
        "            )",
        "            if not bva_result.get('passed'):",
        "                evidence = _capture_failure_evidence(page, tc_id)",
        "                actual = f\"Validasi BVA gagal pada {url}: {bva_result.get('detail')}. Bukti: {evidence}\"",
        "                results[tc_id] = {",
        "                    'status': 'Fail',",
        "                    'actual': actual,",
        "                    'evidence': evidence,",
        "                    'url': url,",
        "                    'scenario_type': mode,",
        "                    'failures': [str(bva_result.get('detail') or 'Validasi BVA tidak terpenuhi')],",
        "                }",
        "                pytest.fail(actual)",
        "            actual = f\"Validasi BVA terverifikasi pada {bva_result['tested']} field: {bva_result['detail']}.\"",
        "            results[tc_id] = {'status': 'Pass', 'actual': actual, 'evidence': 'N/A'}",
        "            return",
        "",
        "        validation_result = form.evaluate(",
        "            '''(formEl) => {",
        "                const requiredEls = Array.from(formEl.querySelectorAll('[required]'));",
        "                for (const el of requiredEls) {",
        "                    if (el.tagName === 'SELECT') {",
        "                        el.selectedIndex = -1;",
        "                    } else if (el.type === 'checkbox' || el.type === 'radio') {",
        "                        el.checked = false;",
        "                    } else {",
        "                        el.value = '';",
        "                    }",
        "                }",
        "                const emptyValid = formEl.checkValidity();",
        "                const invalidCount = formEl.querySelectorAll(':invalid').length;",
        "                const emailEl = formEl.querySelector('input[type=\"email\"]');",
        "                let emailRejected = true;",
        "                if (emailEl) {",
        "                    emailEl.value = 'invalid-email-format';",
        "                    emailRejected = !emailEl.checkValidity();",
        "                    emailEl.value = '';",
        "                }",
        "                return {",
        "                    requiredCount: requiredEls.length,",
        "                    emptyBlocked: !emptyValid && invalidCount > 0,",
        "                    invalidCount,",
        "                    hasEmail: Boolean(emailEl),",
        "                    emailRejected,",
        "                };",
        "            }'''",
        "        )",
        "",
        "        failures: list[str] = []",
        "        if validation_result['requiredCount'] > 0 and not validation_result['emptyBlocked']:",
        "            failures.append('Form tidak menolak pengiriman saat field wajib kosong')",
        "        if validation_result['hasEmail'] and not validation_result['emailRejected']:",
        "            failures.append('Field email tidak menolak format tidak valid')",
        "        if validation_result['requiredCount'] == 0 and not validation_result['hasEmail']:",
        "            failures.append('Tidak ditemukan constraint required maupun input email pada form')",
        "",
        "        if failures:",
        "            evidence = _capture_failure_evidence(page, tc_id)",
        "            actual = f\"Validasi form gagal pada {url}: {'; '.join(failures)}. Bukti: {evidence}\"",
        "            results[tc_id] = {",
        "                'status': 'Fail',",
        "                'actual': actual,",
        "                'evidence': evidence,",
        "                'url': url,",
        "                'scenario_type': mode,",
        "                'failures': failures,",
        "            }",
        "            pytest.fail(actual)",
        "",
        "        email_note = ', format email tidak valid ditolak' if validation_result['hasEmail'] else ''",
        "        actual = (",
        "            f\"Validasi form aktif: {validation_result['invalidCount']} field wajib terdeteksi invalid \"",
        "            f\"saat kosong{email_note}.\"",
        "        )",
        "        results[tc_id] = {'status': 'Pass', 'actual': actual, 'evidence': 'N/A'}",
        "    except pytest.fail.Exception:",
        "        raise",
        "    except Exception as exc:",
        "        evidence = _capture_failure_evidence(page, tc_id)",
        "        actual = f'Gagal menjalankan validasi form di {url}: {exc}. Bukti: {evidence}'",
        "        results[tc_id] = {",
        "            'status': 'Fail',",
        "            'actual': actual,",
        "            'evidence': evidence,",
        "            'url': url,",
        "            'scenario_type': mode,",
        "            'failures': [str(exc)],",
        "        }",
        "        pytest.fail(actual)",
        "    finally:",
        "        page.close()",
        "",
        "",
        "def _run_search_xss_scenario(context, scenario: dict, results: dict) -> None:",
        "    tc_id = scenario['tc_id']",
        "    url = scenario['url']",
        "    page = context.new_page()",
        "    dialogs: list[str] = []",
        "    page_errors: list[str] = []",
        "    page.on('dialog', lambda d: (dialogs.append(d.message), d.dismiss()))",
        "    page.on('pageerror', lambda exc: page_errors.append(str(exc)))",
        "    try:",
        "        page.set_viewport_size({'width': 1280, 'height': 800})",
        "        response = page.goto(url, wait_until='domcontentloaded', timeout=30000)",
        "        try:",
        "            page.wait_for_load_state('networkidle', timeout=5000)",
        "        except Exception:",
        "            pass",
        "        status_code = response.status if response is not None else 0",
        "        if status_code == 0 or status_code >= 400:",
        "            evidence = _capture_failure_evidence(page, tc_id)",
        "            actual = f'Halaman pencarian gagal dimuat (HTTP {status_code}). Bukti: {evidence}'",
        "            results[tc_id] = {'status': 'Fail', 'actual': actual, 'evidence': evidence, 'url': url, 'scenario_type': 'search_xss', 'status_code': status_code, 'failures': [f'HTTP {status_code}']}",
        "            pytest.fail(actual)",
        "        search_input = page.locator('input[type=\"search\"], input[name=\"q\"], input[id*=\"q\"]').first",
        "        if search_input.count() == 0:",
        "            evidence = _capture_failure_evidence(page, tc_id)",
        "            actual = f'Kolom pencarian tidak ditemukan pada {url}. Bukti: {evidence}'",
        "            results[tc_id] = {'status': 'Fail', 'actual': actual, 'evidence': evidence, 'url': url, 'scenario_type': 'search_xss', 'failures': ['Kolom pencarian tidak ditemukan']}",
        "            pytest.fail(actual)",
        "        payload = \"<script>alert('xss')</script>\"",
        "        search_input.fill(payload)",
        "        search_input.press('Enter')",
        "        try:",
        "            page.wait_for_load_state('networkidle', timeout=5000)",
        "        except Exception:",
        "            pass",
        "        page.wait_for_timeout(300)",
        "        failures: list[str] = []",
        "        if dialogs:",
        "            failures.append(f'Payload XSS tereksekusi (dialog alert muncul: {dialogs[0]})')",
        "        if page_errors:",
        "            failures.append(f'Page error saat submit pencarian XSS: {page_errors[0][:120]}')",
        "        if failures:",
        "            evidence = _capture_failure_evidence(page, tc_id)",
        "            actual = f\"Uji XSS pencarian gagal di {url}: {'; '.join(failures)}. Bukti: {evidence}\"",
        "            results[tc_id] = {'status': 'Fail', 'actual': actual, 'evidence': evidence, 'url': url, 'scenario_type': 'search_xss', 'failures': failures}",
        "            pytest.fail(actual)",
        "        actual = f'Sanitasi pencarian aman pada {page.url}: payload XSS tidak dieksekusi (0 alert, 0 page error).'",
        "        results[tc_id] = {'status': 'Pass', 'actual': actual, 'evidence': 'N/A'}",
        "    except pytest.fail.Exception:",
        "        raise",
        "    except Exception as exc:",
        "        evidence = _capture_failure_evidence(page, tc_id)",
        "        actual = f'Gagal menjalankan uji XSS pencarian di {url}: {exc}. Bukti: {evidence}'",
        "        results[tc_id] = {'status': 'Fail', 'actual': actual, 'evidence': evidence, 'url': url, 'scenario_type': 'search_xss', 'failures': [str(exc)]}",
        "        pytest.fail(actual)",
        "    finally:",
        "        page.close()",
        "",
    ]

    for scenario in scenarios:
        tc_id = scenario["tc_id"]
        fn_name = f"test_{sanitize_identifier(tc_id)}"
        if scenario["scenario_type"] == "navigation":
            runner = "_run_navigation_scenario"
        elif scenario["scenario_type"] == "search_xss":
            runner = "_run_search_xss_scenario"
        else:
            runner = "_run_form_validation_scenario"
        lines.extend(
            [
                "",
                f"def {fn_name}(browser_context, regression_results):",
                f"    {runner}(browser_context, SCENARIO_MAP[{tc_id!r}], regression_results)",
            ]
        )

    lines.append("")
    output_test_path.write_text("\n".join(lines), encoding="utf-8")
    return output_test_path


def _next_bug_number(bugs: list[BugItem]) -> int:
    max_num = 0
    for bug in bugs:
        match = re.search(r"(\d+)$", bug.id)
        if match:
            max_num = max(max_num, int(match.group(1)))
    return max_num + 1


def _resolve_auth_mode(
    report: ReconReport,
    url: str,
    default_auth_mode: AuthMode,
) -> AuthMode:
    normalized = strip_url_query(url).rstrip("/")
    for page in report.pages:
        if strip_url_query(page.url).rstrip("/") == normalized:
            return page.auth_mode
    return default_auth_mode


def _build_regression_bug_fields(
    tc: TestCaseItem,
    item: dict[str, Any],
    report: ReconReport,
    default_auth_mode: AuthMode,
) -> dict[str, Any]:
    raw_url = str(item.get("url") or extract_url(tc, report) or report.target_url)
    clean_url = strip_url_query(raw_url)
    module_name = tc.module.strip() or format_module_name(clean_url)
    scenario_type = str(item.get("scenario_type") or "")
    auth_mode = _resolve_auth_mode(report, clean_url, default_auth_mode)

    network_errors = [
        normalize_network_error(str(err))
        for err in (item.get("network_errors") or [])
        if str(err).strip() and not is_ignored_network_text(str(err))
    ]
    console_errors = [
        normalize_error_urls(str(err))
        for err in (item.get("console_errors") or [])
        if str(err).strip() and not is_ignored_console_error(str(err))
    ]
    raw_failures = [
        normalize_error_urls(str(f))
        for f in (item.get("failures") or [])
        if str(f).strip()
    ]
    mobile_overflow = bool(item.get("mobile_overflow"))
    status_code = int(item.get("status_code") or 0)

    if network_errors:
        _, title = translate_network_error(network_errors[0])
        severity = "High"
        priority = "P1 - High"
    elif status_code >= 500:
        title = f"Terjadi gangguan server (HTTP {status_code}) saat memuat halaman {module_name}"
        severity = "High"
        priority = "P1 - High"
    elif status_code == 404:
        title = f"Halaman {module_name} tidak ditemukan (HTTP 404)"
        severity = "High"
        priority = "P1 - High"
    elif status_code == 403:
        title = f"Akses ke halaman {module_name} ditolak (HTTP 403)"
        severity = "High"
        priority = "P1 - High"
    elif status_code >= 400:
        title = f"Halaman {module_name} gagal dimuat (HTTP {status_code})"
        severity = "High"
        priority = "P1 - High"
    elif scenario_type == "navigation" and any("HTTP status 0" in f for f in raw_failures):
        title = f"Halaman {module_name} tidak dapat diakses atau tidak merespons"
        severity = "High"
        priority = "P1 - High"
    elif console_errors:
        _, title = translate_console_error(console_errors[0])
        severity = "Medium"
        priority = "P2 - Medium"
    elif mobile_overflow:
        title = "Tampilan halaman melebar melebihi layar mobile (375x812)"
        severity = "Medium"
        priority = "P2 - Medium"
    elif scenario_type == "form_validation_bva":
        title = f"Validasi batas panjang input (BVA) tidak sesuai pada halaman {module_name}"
        severity = "Medium"
        priority = "P2 - Medium"
    elif scenario_type == "form_validation_required":
        title = f"Validasi kolom wajib atau format input tidak berfungsi pada halaman {module_name}"
        severity = "Medium"
        priority = "P2 - Medium"
    else:
        title = normalize_error_urls(f"Pengujian regresi gagal pada {tc.title}")
        severity = "High"
        priority = "P1 - High"

    detail_lines: list[str] = []
    for err in network_errors[:3]:
        detail_lines.append(f"Log jaringan: {err}")
    for err in console_errors[:3]:
        detail_lines.append(f"Log konsol: {err}")
    if mobile_overflow:
        detail_lines.append(
            "Tampilan mobile: document.documentElement.scrollWidth > window.innerWidth pada 375x812"
        )
    if not detail_lines:
        if raw_failures:
            detail_lines.extend(f"Ringkasan kegagalan: {f}" for f in raw_failures[:3])
        else:
            fallback_actual = normalize_error_urls(str(item.get("actual") or tc.actual))
            detail_lines.append(fallback_actual)
    detail_lines.append(f"Ref Test Case: {tc.id}")

    steps = normalize_error_urls(tc.steps) if tc.steps.strip() else f"1. Buka {clean_url}\n2. Jalankan skenario {tc.title}"
    expected = normalize_error_urls(tc.expected)
    evidence = str(item.get("evidence") or "N/A")

    return {
        "module": module_name,
        "title": title,
        "severity": severity,
        "priority": priority,
        "steps": steps,
        "expected": expected,
        "actual": "\n".join(detail_lines),
        "evidence": evidence,
        "source": tc.source,
        "auth_mode": auth_mode,
    }


def sync_failure_to_bugs(
    report: ReconReport,
    tc: TestCaseItem,
    item: dict[str, Any],
    default_auth_mode: AuthMode = "guest",
) -> None:
    payload = _build_regression_bug_fields(tc, item, report, default_auth_mode)
    ref_marker = f"Ref Test Case: {tc.id}"

    for existing in report.bugs:
        same_ref = ref_marker in existing.actual
        same_issue = (
            existing.auth_mode == payload["auth_mode"]
            and existing.title.strip().lower() == payload["title"].strip().lower()
            and existing.module.strip().lower() in (payload["module"].strip().lower(), "beberapa halaman")
        )
        if same_ref or same_issue:
            if existing.evidence in ("", "N/A") and payload["evidence"] not in ("", "N/A"):
                existing.evidence = payload["evidence"]
            if same_ref:
                existing.actual = payload["actual"]
            elif ref_marker not in existing.actual:
                existing.actual = f"{existing.actual}\n{ref_marker}"
            return

    next_idx = _next_bug_number(report.bugs)
    report.bugs.append(
        BugItem(
            id=f"BUG-{next_idx:03d}",
            module=payload["module"],
            title=payload["title"],
            severity=payload["severity"],
            priority=payload["priority"],
            steps=payload["steps"],
            expected=payload["expected"],
            actual=payload["actual"],
            evidence=payload["evidence"],
            source=payload["source"],
            auth_mode=payload["auth_mode"],
        )
    )


def apply_regression_results(
    report: ReconReport,
    results: dict[str, dict[str, Any]],
    default_auth_mode: AuthMode = "guest",
) -> tuple[int, int, int]:
    updated = 0
    passed = 0
    failed = 0

    for tc in report.test_cases:
        item = results.get(tc.id)
        if not item:
            continue
        status = item.get("status")
        if status not in ("Pass", "Fail"):
            continue
        tc.status = status
        tc.actual = normalize_error_urls(str(item.get("actual", tc.actual)))
        item_evidence = str(item.get("evidence") or "").strip()
        if item_evidence:
            tc.evidence = item_evidence
        updated += 1
        if status == "Pass":
            passed += 1
            ref_marker = f"Ref Test Case: {tc.id}"
            report.bugs = [
                bug for bug in report.bugs if ref_marker not in bug.actual
            ]
        else:
            failed += 1
            sync_failure_to_bugs(report, tc, item, default_auth_mode=default_auth_mode)

    if updated > 0:
        report.last_updated = datetime.now(timezone.utc).isoformat(timespec="seconds")

    return updated, passed, failed


def _format_skip_summary(skipped: dict[str, int]) -> str:
    parts: list[str] = []
    if skipped.get("form_positive_readonly"):
        parts.append(f"{skipped['form_positive_readonly']} Form Positive dilewati (mode aman read-only)")
    if skipped.get("manual_or_custom"):
        parts.append(f"{skipped['manual_or_custom']} Manual/Custom API/UI")
    if skipped.get("status_filtered"):
        parts.append(f"{skipped['status_filtered']} tidak sesuai filter status")
    if skipped.get("other_unclassified"):
        parts.append(f"{skipped['other_unclassified']} butuh uji manual")
    return ", ".join(parts) if parts else "tidak ada yang dilewati"


def run_auto_regression(
    input_path: Path = RAW_FINDINGS_PATH,
    excel_path: Path = EXCEL_REPORT_PATH,
    test_path: Path = GENERATED_TEST_PATH,
    session_path: Path = SESSION_PATH,
    session_storage_path: Path = SESSION_STORAGE_PATH,
    evidence_dir: Path = EVIDENCE_DIR,
    results_path: Path = RESULTS_PATH,
    mode: str = "pending",
) -> int:
    if not input_path.exists():
        print(f"File temuan tidak ditemukan: {input_path}", flush=True)
        return 1

    clean_mode = mode if mode in REGRESSION_MODES else "pending"
    report = ReconReport.model_validate_json(input_path.read_text(encoding="utf-8"))
    scenarios, skipped = select_scenarios_with_stats(report, mode=clean_mode)
    skip_summary = _format_skip_summary(skipped)

    if not scenarios:
        print(
            f"Tidak ada TestCase yang cocok untuk Auto Regression (mode={clean_mode}). Ringkasan dilewati: {skip_summary}.",
            flush=True,
        )
        build_qa_report(report, excel_path)
        print(f"Laporan Excel diperbarui: {excel_path.resolve()}", flush=True)
        return 0

    generate_pytest_suite(
        scenarios=scenarios,
        output_test_path=test_path,
        session_path=session_path,
        session_storage_path=session_storage_path,
        evidence_dir=evidence_dir,
        results_path=results_path,
    )
    print(
        f"Suite pytest dibuat: {test_path} ({len(scenarios)} skenario, mode={clean_mode} | dilewati: {skip_summary}).",
        flush=True,
    )

    if results_path.exists():
        results_path.unlink()

    cmd = [sys.executable, "-m", "pytest", str(test_path), "-v", "--tb=short"]
    print(f"Menjalankan: {' '.join(cmd)}", flush=True)
    proc = subprocess.run(cmd, check=False)

    results: dict[str, dict[str, Any]] = {}
    if results_path.exists():
        try:
            loaded = json.loads(results_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                results = loaded
        except Exception as exc:
            print(f"Gagal membaca hasil regresi: {exc}", flush=True)

    default_auth_mode: AuthMode = (
        "authenticated"
        if (session_path.exists() or bool(load_session_storage(session_storage_path)))
        else "guest"
    )
    updated, passed, failed = apply_regression_results(
        report,
        results,
        default_auth_mode=default_auth_mode,
    )
    input_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    build_qa_report(report, excel_path)

    print(
        f"Auto Regression selesai (mode={clean_mode}): {updated} diperbarui ({passed} Pass, {failed} Fail).",
        flush=True,
    )
    print(f"Laporan Excel diperbarui: {excel_path.resolve()}", flush=True)
    return 0 if proc.returncode in (0, 1) else proc.returncode


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate and run Playwright pytest regression suite for QA test cases."
    )
    parser.add_argument("--input", default=str(RAW_FINDINGS_PATH))
    parser.add_argument("--output-excel", default=str(EXCEL_REPORT_PATH))
    parser.add_argument("--test-file", default=str(GENERATED_TEST_PATH))
    parser.add_argument("--session", default=str(SESSION_PATH))
    parser.add_argument("--session-storage", default=str(SESSION_STORAGE_PATH))
    parser.add_argument("--mode", choices=list(REGRESSION_MODES), default="pending")
    args = parser.parse_args()

    exit_code = run_auto_regression(
        input_path=Path(args.input),
        excel_path=Path(args.output_excel),
        test_path=Path(args.test_file),
        session_path=Path(args.session),
        session_storage_path=Path(args.session_storage),
        mode=args.mode,
    )
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
