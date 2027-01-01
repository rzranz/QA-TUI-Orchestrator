import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urljoin, urlparse

from playwright.sync_api import Browser, TimeoutError as PlaywrightTimeoutError, sync_playwright
from pydantic import BaseModel, Field

from src.models import AuthMode, BugItem, ReconReport, TestCaseItem
from src.reporting.report_builder import build_qa_report
from src.workers.recon_worker import (
    build_session_storage_init_script,
    load_session_storage,
)

OUTPUT_DIR = Path("output")
EVIDENCE_DIR = OUTPUT_DIR / "evidence"
RAW_FINDINGS_PATH = OUTPUT_DIR / "raw_findings.json"
EXCEL_REPORT_PATH = OUTPUT_DIR / "Manual_Testing_Report.xlsx"
SESSION_PATH = OUTPUT_DIR / "session.json"
SESSION_STORAGE_PATH = OUTPUT_DIR / "session_storage.json"
SCENARIOS_PATH = Path("tests/data/ui_scenarios.json")


class UiFieldAction(BaseModel):
    selector: str
    value: str


class UiScenario(BaseModel):
    id: str
    name: str
    module: str
    url: str
    use_saved_session: bool = False
    fields: list[UiFieldAction] = Field(default_factory=list)
    submit_selector: str | None = None
    expected_text: str = ""
    expected_url_contains: str | None = None


def load_ui_scenarios(scenarios_path: Path = SCENARIOS_PATH) -> list[UiScenario]:
    raw_items = json.loads(scenarios_path.read_text(encoding="utf-8"))
    if not isinstance(raw_items, list):
        raise ValueError(f"Konfigurasi skenario UI harus berupa array JSON: {scenarios_path}")
    return [UiScenario.model_validate(item) for item in raw_items]


def resolve_scenario_url(url: str, base_url: str = "") -> str:
    clean = url.strip()
    if clean.startswith(("http://", "https://")):
        return clean
    clean_base = base_url.strip()
    if not clean_base:
        raise ValueError(
            "Base URL wajib diisi untuk path relatif (--url atau target_url di output/raw_findings.json)."
        )
    origin = clean_base if clean_base.endswith("/") else f"{clean_base}/"
    return urljoin(origin, clean)


def infer_base_url(scenarios: list[UiScenario]) -> str:
    for scenario in scenarios:
        parsed = urlparse(scenario.url.strip())
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    return ""


def _safe_filename(raw_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", raw_id).strip("_") or "ui_case"


def execute_ui_scenario(
    browser: Browser,
    scenario: UiScenario,
    base_url: str = "",
    session_path: Path = SESSION_PATH,
    session_storage_path: Path = SESSION_STORAGE_PATH,
    evidence_dir: Path = EVIDENCE_DIR,
) -> dict[str, Any]:
    target_url = resolve_scenario_url(scenario.url, base_url)
    session_storage_data = (
        load_session_storage(session_storage_path) if scenario.use_saved_session else {}
    )
    has_storage_state = scenario.use_saved_session and session_path.exists()
    use_session = has_storage_state or bool(session_storage_data)
    auth_mode: AuthMode = "authenticated" if use_session else "guest"
    context_kwargs: dict[str, Any] = {}
    if has_storage_state:
        context_kwargs["storage_state"] = str(session_path)

    failures: list[str] = []
    final_url = target_url
    evidence = "N/A"
    context = browser.new_context(**context_kwargs)
    if session_storage_data:
        context.add_init_script(
            build_session_storage_init_script(session_storage_data)
        )

    try:
        page = context.new_page()
        console_errors: list[str] = []
        page_errors: list[str] = []
        page.on(
            "console",
            lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
        )
        page.on("pageerror", lambda exc: page_errors.append(str(exc)))
        try:
            response = page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
            try:
                page.wait_for_load_state("networkidle", timeout=10000)
            except PlaywrightTimeoutError:
                pass

            for field in scenario.fields:
                locator = page.locator(field.selector).first
                locator.wait_for(state="visible", timeout=15000)
                locator.fill(field.value)

            if scenario.submit_selector:
                submit_locator = page.locator(scenario.submit_selector).first
                submit_locator.wait_for(state="visible", timeout=15000)
                submit_locator.click()
                try:
                    page.wait_for_load_state("networkidle", timeout=10000)
                except PlaywrightTimeoutError:
                    pass

            final_url = page.url
            body_text = page.inner_text("body")

            if scenario.expected_text.strip():
                if scenario.expected_text.lower() not in body_text.lower():
                    failures.append(
                        f"Teks '{scenario.expected_text}' tidak ditemukan pada halaman ({final_url})"
                    )
            else:
                if response is not None and response.status >= 400:
                    failures.append(
                        f"Halaman gagal dimuat normal: HTTP {response.status} pada {final_url}"
                    )
                if console_errors:
                    failures.append(
                        f"Halaman gagal dimuat normal: {len(console_errors)} error konsol -> {console_errors[0][:150]}"
                    )
                if page_errors:
                    failures.append(
                        f"Halaman gagal dimuat normal: {len(page_errors)} page error -> {page_errors[0][:150]}"
                    )

            if scenario.expected_url_contains:
                if scenario.expected_url_contains.lower() not in final_url.lower():
                    failures.append(
                        f"URL akhir '{final_url}' tidak memuat '{scenario.expected_url_contains}'"
                    )
        except Exception as exc:
            final_url = page.url or target_url
            failures.append(f"Eksekusi UI pada {target_url} gagal: {exc}")

        if failures:
            try:
                evidence_dir.mkdir(parents=True, exist_ok=True)
                screenshot_name = f"{_safe_filename(scenario.id)}_fail.png"
                screenshot_path = evidence_dir / screenshot_name
                page.screenshot(path=str(screenshot_path), full_page=True)
                evidence = f"evidence/{screenshot_name}"
            except Exception:
                evidence = "N/A"
    finally:
        context.close()

    if failures:
        actual = "; ".join(failures)
        status = "Fail"
    else:
        url_note = (
            f" dan URL memuat '{scenario.expected_url_contains}'"
            if scenario.expected_url_contains
            else ""
        )
        if scenario.expected_text.strip():
            actual = f"Teks '{scenario.expected_text}' ditemukan di {final_url}{url_note}."
        else:
            actual = f"Halaman {final_url} termuat normal tanpa error{url_note}."
        status = "Pass"

    return {
        "scenario": scenario,
        "url": target_url,
        "final_url": final_url,
        "status": status,
        "actual": actual,
        "evidence": evidence,
        "failures": failures,
        "auth_mode": auth_mode,
    }


def _next_bug_number(bugs: list[BugItem]) -> int:
    max_num = 0
    for bug in bugs:
        match = re.search(r"(\d+)$", bug.id)
        if match:
            max_num = max(max_num, int(match.group(1)))
    return max_num + 1


def _next_adhoc_ui_id(report: ReconReport | None) -> str:
    max_num = 0
    if report is not None:
        for tc in report.test_cases:
            match = re.fullmatch(r"UI-ADHOC-(\d+)", tc.id)
            if match:
                max_num = max(max_num, int(match.group(1)))
    return f"UI-ADHOC-{max_num + 1:03d}"


def _next_saved_ui_id(scenarios: list[UiScenario]) -> str:
    max_num = 0
    for scenario in scenarios:
        match = re.fullmatch(r"UI-(\d+)", scenario.id)
        if match:
            max_num = max(max_num, int(match.group(1)))
    return f"UI-{max_num + 1:03d}"


def append_ui_scenario(scenario: UiScenario, scenarios_path: Path = SCENARIOS_PATH) -> UiScenario:
    existing = load_ui_scenarios(scenarios_path) if scenarios_path.exists() else []
    saved = scenario.model_copy(update={"id": _next_saved_ui_id(existing)})
    existing.append(saved)
    scenarios_path.parent.mkdir(parents=True, exist_ok=True)
    scenarios_path.write_text(
        json.dumps([item.model_dump() for item in existing], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return saved


def _format_test_data(scenario: UiScenario, url: str) -> str:
    parts = [f"URL: {url}", f"Saved Session: {scenario.use_saved_session}"]
    if scenario.fields:
        serialized = [
            {"selector": field.selector, "value": field.value}
            for field in scenario.fields
        ]
        parts.append(f"Fields: {json.dumps(serialized, ensure_ascii=False)}")
    if scenario.submit_selector:
        parts.append(f"Submit: {scenario.submit_selector}")
    return " | ".join(parts)


def _build_test_case_item(result: dict[str, Any]) -> TestCaseItem:
    scenario: UiScenario = result["scenario"]
    url: str = result["url"]
    auth_mode: AuthMode = result["auth_mode"]
    pre_condition = (
        "Session cookies dimuat dari output/session.json."
        if auth_mode == "authenticated"
        else "Halaman dibuka dalam mode guest tanpa session.json."
    )

    steps_lines = [f"1. Buka halaman {url}"]
    step_no = 2
    for field in scenario.fields:
        steps_lines.append(f"{step_no}. Isi field '{field.selector}' dengan nilai '{field.value}'")
        step_no += 1
    if scenario.submit_selector:
        steps_lines.append(f"{step_no}. Klik tombol submit '{scenario.submit_selector}'")
        step_no += 1
    if scenario.expected_text.strip():
        steps_lines.append(f"{step_no}. Verifikasi teks '{scenario.expected_text}' tampil pada halaman")
        expected_parts = [f"Halaman menampilkan teks '{scenario.expected_text}'"]
    else:
        steps_lines.append(f"{step_no}. Verifikasi halaman termuat normal tanpa error")
        expected_parts = ["Halaman termuat normal tanpa error"]
    if scenario.expected_url_contains:
        step_no += 1
        steps_lines.append(
            f"{step_no}. Verifikasi URL akhir memuat '{scenario.expected_url_contains}'"
        )
        expected_parts.append(f"URL akhir memuat '{scenario.expected_url_contains}'")

    return TestCaseItem(
        id=scenario.id,
        module=scenario.module,
        test_type="UI",
        title=scenario.name,
        pre_condition=pre_condition,
        steps="\n".join(steps_lines),
        test_data=_format_test_data(scenario, url),
        expected=" dan ".join(expected_parts) + ".",
        actual=result["actual"],
        evidence=result["evidence"],
        status=result["status"],
        source="Custom UI",
    )


def _sync_ui_bug(
    report: ReconReport,
    tc: TestCaseItem,
    result: dict[str, Any],
) -> None:
    scenario: UiScenario = result["scenario"]
    auth_mode: AuthMode = result["auth_mode"]
    ref_marker = f"Ref Test Case: {tc.id}"
    title = f"UI {scenario.name} gagal ({tc.id})"
    actual = f"{result['actual']}\n{ref_marker}"

    for existing in report.bugs:
        if ref_marker in existing.actual:
            existing.module = tc.module
            existing.title = title
            existing.severity = "High"
            existing.priority = "P1 - High"
            existing.steps = tc.steps
            existing.expected = tc.expected
            existing.actual = actual
            existing.evidence = tc.evidence
            existing.source = "Custom UI"
            existing.auth_mode = auth_mode
            return

    next_idx = _next_bug_number(report.bugs)
    report.bugs.append(
        BugItem(
            id=f"BUG-{next_idx:03d}",
            module=tc.module,
            title=title,
            severity="High",
            priority="P1 - High",
            steps=tc.steps,
            expected=tc.expected,
            actual=actual,
            evidence=tc.evidence,
            source="Custom UI",
            auth_mode=auth_mode,
        )
    )


def merge_ui_results(
    report: ReconReport,
    results: list[dict[str, Any]],
) -> tuple[int, int]:
    passed = 0
    failed = 0
    existing_index = {tc.id: idx for idx, tc in enumerate(report.test_cases)}

    for result in results:
        tc = _build_test_case_item(result)
        if tc.id in existing_index:
            report.test_cases[existing_index[tc.id]] = tc
        else:
            existing_index[tc.id] = len(report.test_cases)
            report.test_cases.append(tc)

        ref_marker = f"Ref Test Case: {tc.id}"
        if tc.status == "Pass":
            passed += 1
            report.bugs = [bug for bug in report.bugs if ref_marker not in bug.actual]
        else:
            failed += 1
            _sync_ui_bug(report, tc, result)

    if results:
        report.last_updated = datetime.now(timezone.utc).isoformat(timespec="seconds")

    return passed, failed


def run_custom_ui_suite(
    scenarios_path: Path = SCENARIOS_PATH,
    raw_findings_path: Path = RAW_FINDINGS_PATH,
    excel_path: Path = EXCEL_REPORT_PATH,
    session_path: Path = SESSION_PATH,
    session_storage_path: Path = SESSION_STORAGE_PATH,
    evidence_dir: Path = EVIDENCE_DIR,
    base_url: str = "",
    path: str = "",
    expected_text: str = "",
    save_scenario: bool = False,
    headed: bool = False,
    slow_mo: int = 300,
) -> int:
    clean_url = base_url.strip()
    clean_path = path.strip()
    clean_expected_text = expected_text.strip()

    existing_report: ReconReport | None = None
    if raw_findings_path.exists():
        existing_report = ReconReport.model_validate_json(
            raw_findings_path.read_text(encoding="utf-8")
        )

    if clean_path:
        adhoc_scenario = UiScenario(
            id=_next_adhoc_ui_id(existing_report),
            name=f"Ad-hoc UI {clean_path}",
            module="Custom UI",
            url=clean_path,
            use_saved_session=session_path.exists() or session_storage_path.exists(),
            fields=[],
            submit_selector=None,
            expected_text=clean_expected_text,
            expected_url_contains=None,
        )
        if save_scenario:
            saved = append_ui_scenario(adhoc_scenario, scenarios_path=scenarios_path)
            adhoc_scenario = saved
            print(f"Skenario UI disimpan ke {scenarios_path} sebagai {saved.id}", flush=True)
        scenarios = [adhoc_scenario]
    else:
        if not scenarios_path.exists():
            print(f"File skenario UI tidak ditemukan: {scenarios_path}", flush=True)
            return 1

        scenarios = load_ui_scenarios(scenarios_path)
        if not scenarios:
            print(f"Tidak ada skenario UI di dalam {scenarios_path}", flush=True)
            return 0

    effective_base_url = (
        clean_url
        or (existing_report.target_url.strip() if existing_report else "")
        or infer_base_url(scenarios)
    )
    needs_base_url = any(
        not scenario.url.strip().startswith(("http://", "https://"))
        for scenario in scenarios
    )
    if needs_base_url and not effective_base_url:
        print(
            "Base URL tidak ditemukan. Berikan --url atau pastikan target_url tersedia di output/raw_findings.json.",
            flush=True,
        )
        return 1

    if existing_report is not None:
        report = existing_report
        if not report.target_url and effective_base_url:
            report.target_url = effective_base_url
    else:
        report = ReconReport(target_url=effective_base_url)

    results: list[dict[str, Any]] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=not headed,
            slow_mo=slow_mo if headed else 0,
        )
        try:
            for scenario in scenarios:
                result = execute_ui_scenario(
                    browser,
                    scenario,
                    base_url=effective_base_url,
                    session_path=session_path,
                    session_storage_path=session_storage_path,
                    evidence_dir=evidence_dir,
                )
                results.append(result)
                print(
                    f"[{result['status']}] {scenario.id} {result['url']} -> {result['actual']}",
                    flush=True,
                )
        finally:
            browser.close()

    passed, failed = merge_ui_results(report, results)
    raw_findings_path.parent.mkdir(parents=True, exist_ok=True)
    raw_findings_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    build_qa_report(report, excel_path)

    print(
        f"Custom UI selesai: {len(results)} skenario ({passed} Pass, {failed} Fail).",
        flush=True,
    )
    print(f"Laporan Excel diperbarui: {excel_path.resolve()}", flush=True)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run data-driven Custom UI scenarios and merge results into QA findings."
    )
    parser.add_argument("--scenarios", default=str(SCENARIOS_PATH))
    parser.add_argument("--input", default=str(RAW_FINDINGS_PATH))
    parser.add_argument("--output-excel", default=str(EXCEL_REPORT_PATH))
    parser.add_argument("--session", default=str(SESSION_PATH))
    parser.add_argument("--session-storage", default=str(SESSION_STORAGE_PATH))
    parser.add_argument("--evidence-dir", default=str(EVIDENCE_DIR))
    parser.add_argument("--url", default="")
    parser.add_argument("--path", default="")
    parser.add_argument("--expected-text", default="")
    parser.add_argument("--save-scenario", action="store_true")
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--slow-mo", type=int, default=300)
    args = parser.parse_args()

    exit_code = run_custom_ui_suite(
        scenarios_path=Path(args.scenarios),
        raw_findings_path=Path(args.input),
        excel_path=Path(args.output_excel),
        session_path=Path(args.session),
        session_storage_path=Path(args.session_storage),
        evidence_dir=Path(args.evidence_dir),
        base_url=args.url,
        path=args.path,
        expected_text=args.expected_text,
        save_scenario=args.save_scenario,
        headed=args.headed,
        slow_mo=args.slow_mo,
    )
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
