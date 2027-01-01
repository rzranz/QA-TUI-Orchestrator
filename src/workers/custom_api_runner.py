import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Literal
from urllib.parse import urljoin, urlparse

from playwright.sync_api import APIRequestContext, sync_playwright
from pydantic import BaseModel, Field

from src.models import AuthMode, BugItem, ReconReport, TestCaseItem
from src.reporting.report_builder import build_qa_report
from src.workers.record_worker import extract_response_snippet

HttpMethod = Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
VALID_HTTP_METHODS: tuple[str, ...] = ("GET", "POST", "PUT", "PATCH", "DELETE")

OUTPUT_DIR = Path("output")
RAW_FINDINGS_PATH = OUTPUT_DIR / "raw_findings.json"
EXCEL_REPORT_PATH = OUTPUT_DIR / "Manual_Testing_Report.xlsx"
SESSION_PATH = OUTPUT_DIR / "session.json"
SCENARIOS_PATH = Path("tests/data/api_scenarios.json")


class ApiScenario(BaseModel):
    id: str
    name: str
    module: str
    method: HttpMethod
    endpoint: str
    headers: dict[str, str] = Field(default_factory=dict)
    payload: dict[str, Any] | None = None
    expected_status: int
    expected_json_key: str | None = None


def load_api_scenarios(scenarios_path: Path = SCENARIOS_PATH) -> list[ApiScenario]:
    raw_items = json.loads(scenarios_path.read_text(encoding="utf-8"))
    if not isinstance(raw_items, list):
        raise ValueError(f"Konfigurasi skenario API harus berupa array JSON: {scenarios_path}")
    return [ApiScenario.model_validate(item) for item in raw_items]


def resolve_endpoint_url(endpoint: str, base_url: str = "") -> str:
    clean = endpoint.strip()
    if clean.startswith(("http://", "https://")):
        return clean
    clean_base = base_url.strip()
    if not clean_base:
        raise ValueError(
            "Base URL wajib diisi untuk endpoint relatif (--url atau target_url di output/raw_findings.json)."
        )
    origin = clean_base if clean_base.endswith("/") else f"{clean_base}/"
    return urljoin(origin, clean)


def infer_base_url(scenarios: list[ApiScenario]) -> str:
    for scenario in scenarios:
        parsed = urlparse(scenario.endpoint.strip())
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    return ""


def has_json_key(data: Any, key_path: str) -> bool:
    if not isinstance(data, dict):
        return False
    if key_path in data:
        return True
    current: Any = data
    for segment in key_path.split("."):
        if isinstance(current, dict) and segment in current:
            current = current[segment]
        else:
            return False
    return True


def execute_api_scenario(
    request_context: APIRequestContext,
    scenario: ApiScenario,
    base_url: str = "",
) -> dict[str, Any]:
    url = resolve_endpoint_url(scenario.endpoint, base_url)
    headers = scenario.headers or None
    failures: list[str] = []
    status_code = 0

    try:
        if scenario.method == "GET":
            response = request_context.get(url, headers=headers, timeout=30000)
        else:
            response = request_context.fetch(
                url,
                method=scenario.method,
                headers=headers,
                data=scenario.payload,
                timeout=30000,
            )

        status_code = response.status
        body_snippet = ""
        try:
            body_snippet = extract_response_snippet(response.text(), max_len=240)
        except Exception:
            body_snippet = ""

        if status_code != scenario.expected_status:
            msg = f"Status HTTP {status_code} tidak sesuai ekspektasi {scenario.expected_status}"
            if body_snippet:
                msg = f"{msg} | Response: {body_snippet}"
            failures.append(msg)

        if scenario.expected_json_key:
            try:
                body = response.json()
            except Exception:
                failures.append(
                    f"Response bukan JSON valid sehingga key '{scenario.expected_json_key}' tidak ditemukan"
                )
            else:
                if not has_json_key(body, scenario.expected_json_key):
                    failures.append(
                        f"Key JSON '{scenario.expected_json_key}' tidak ditemukan pada response"
                    )
    except Exception as exc:
        failures.append(f"Request {scenario.method} {url} gagal dieksekusi: {exc}")

    if failures:
        actual = "; ".join(failures)
        status = "Fail"
    else:
        key_note = (
            f" dan key JSON '{scenario.expected_json_key}' ditemukan"
            if scenario.expected_json_key
            else ""
        )
        actual = f"HTTP {status_code} sesuai ekspektasi ({scenario.expected_status}){key_note}."
        status = "Pass"

    return {
        "scenario": scenario,
        "url": url,
        "status": status,
        "status_code": status_code,
        "actual": actual,
        "failures": failures,
    }


def _next_bug_number(bugs: list[BugItem]) -> int:
    max_num = 0
    for bug in bugs:
        match = re.search(r"(\d+)$", bug.id)
        if match:
            max_num = max(max_num, int(match.group(1)))
    return max_num + 1


def _next_adhoc_api_id(report: ReconReport | None) -> str:
    max_num = 0
    if report is not None:
        for tc in report.test_cases:
            match = re.fullmatch(r"API-ADHOC-(\d+)", tc.id)
            if match:
                max_num = max(max_num, int(match.group(1)))
    return f"API-ADHOC-{max_num + 1:03d}"


def _next_saved_api_id(scenarios: list[ApiScenario]) -> str:
    max_num = 0
    for scenario in scenarios:
        match = re.fullmatch(r"API-(\d+)", scenario.id)
        if match:
            max_num = max(max_num, int(match.group(1)))
    return f"API-{max_num + 1:03d}"


def append_api_scenario(scenario: ApiScenario, scenarios_path: Path = SCENARIOS_PATH) -> ApiScenario:
    existing = load_api_scenarios(scenarios_path) if scenarios_path.exists() else []
    saved = scenario.model_copy(update={"id": _next_saved_api_id(existing)})
    existing.append(saved)
    scenarios_path.parent.mkdir(parents=True, exist_ok=True)
    scenarios_path.write_text(
        json.dumps([item.model_dump() for item in existing], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return saved


def _format_test_data(scenario: ApiScenario, url: str) -> str:
    parts = [f"Endpoint: {scenario.method} {url}"]
    if scenario.headers:
        parts.append(f"Headers: {json.dumps(scenario.headers, ensure_ascii=False)}")
    if scenario.payload is not None:
        parts.append(f"Payload: {json.dumps(scenario.payload, ensure_ascii=False)}")
    return " | ".join(parts)


def _build_test_case_item(
    result: dict[str, Any],
    auth_mode: AuthMode,
) -> TestCaseItem:
    scenario: ApiScenario = result["scenario"]
    url: str = result["url"]
    pre_condition = (
        "Session cookies dimuat dari output/session.json."
        if auth_mode == "authenticated"
        else "Request dijalankan dalam mode guest tanpa session.json."
    )
    steps_lines = [
        f"1. Kirim request {scenario.method} ke {url}",
        f"2. Verifikasi status HTTP == {scenario.expected_status}",
    ]
    expected_parts = [f"Status HTTP {scenario.expected_status}"]
    if scenario.expected_json_key:
        steps_lines.append(
            f"3. Verifikasi response JSON memuat key '{scenario.expected_json_key}'"
        )
        expected_parts.append(f"response JSON memiliki key '{scenario.expected_json_key}'")

    return TestCaseItem(
        id=scenario.id,
        module=scenario.module,
        test_type="API",
        title=scenario.name,
        pre_condition=pre_condition,
        steps="\n".join(steps_lines),
        test_data=_format_test_data(scenario, url),
        expected=" dan ".join(expected_parts) + ".",
        actual=result["actual"],
        evidence="N/A",
        status=result["status"],
        source="Custom API",
    )


def _sync_api_bug(
    report: ReconReport,
    tc: TestCaseItem,
    result: dict[str, Any],
    auth_mode: AuthMode,
) -> None:
    scenario: ApiScenario = result["scenario"]
    status_code = int(result["status_code"])
    ref_marker = f"Ref Test Case: {tc.id}"
    is_status_error = status_code == 0 or status_code != scenario.expected_status
    severity = "High" if is_status_error else "Medium"
    priority = "P1 - High" if is_status_error else "P2 - Medium"
    title = f"API {scenario.method} {scenario.name} gagal ({tc.id})"
    actual = f"{result['actual']}\n{ref_marker}"

    for existing in report.bugs:
        if ref_marker in existing.actual:
            existing.module = tc.module
            existing.title = title
            existing.severity = severity
            existing.priority = priority
            existing.steps = tc.steps
            existing.expected = tc.expected
            existing.actual = actual
            existing.source = "Custom API"
            existing.auth_mode = auth_mode
            return

    next_idx = _next_bug_number(report.bugs)
    report.bugs.append(
        BugItem(
            id=f"BUG-{next_idx:03d}",
            module=tc.module,
            title=title,
            severity=severity,
            priority=priority,
            steps=tc.steps,
            expected=tc.expected,
            actual=actual,
            evidence="N/A",
            source="Custom API",
            auth_mode=auth_mode,
        )
    )


def merge_api_results(
    report: ReconReport,
    results: list[dict[str, Any]],
    auth_mode: AuthMode,
) -> tuple[int, int]:
    passed = 0
    failed = 0
    existing_index = {tc.id: idx for idx, tc in enumerate(report.test_cases)}

    for result in results:
        tc = _build_test_case_item(result, auth_mode)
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
            _sync_api_bug(report, tc, result, auth_mode)

    if results:
        report.last_updated = datetime.now(timezone.utc).isoformat(timespec="seconds")

    return passed, failed


def run_custom_api_suite(
    scenarios_path: Path = SCENARIOS_PATH,
    raw_findings_path: Path = RAW_FINDINGS_PATH,
    excel_path: Path = EXCEL_REPORT_PATH,
    session_path: Path = SESSION_PATH,
    base_url: str = "",
    endpoint: str = "",
    method: HttpMethod = "GET",
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    expected_status: int = 200,
    expected_json_key: str | None = None,
    save_scenario: bool = False,
) -> int:
    clean_url = base_url.strip()
    clean_endpoint = endpoint.strip()
    upper_method = str(method).upper()
    clean_method: HttpMethod = (
        upper_method if upper_method in VALID_HTTP_METHODS else "GET"  # type: ignore[assignment]
    )
    clean_json_key = (expected_json_key or "").strip() or None

    existing_report: ReconReport | None = None
    if raw_findings_path.exists():
        existing_report = ReconReport.model_validate_json(
            raw_findings_path.read_text(encoding="utf-8")
        )

    if clean_endpoint:
        adhoc_scenario = ApiScenario(
            id=_next_adhoc_api_id(existing_report),
            name=f"Ad-hoc {clean_method} {clean_endpoint}",
            module="Custom API",
            method=clean_method,
            endpoint=clean_endpoint,
            headers=headers or {},
            payload=payload,
            expected_status=expected_status,
            expected_json_key=clean_json_key,
        )
        if save_scenario:
            saved = append_api_scenario(adhoc_scenario, scenarios_path=scenarios_path)
            adhoc_scenario = saved
            print(f"Skenario API disimpan ke {scenarios_path} sebagai {saved.id}", flush=True)
        scenarios = [adhoc_scenario]
    else:
        if not scenarios_path.exists():
            print(f"File skenario API tidak ditemukan: {scenarios_path}", flush=True)
            return 1

        scenarios = load_api_scenarios(scenarios_path)
        if not scenarios:
            print(f"Tidak ada skenario API di dalam {scenarios_path}", flush=True)
            return 0

    effective_base_url = (
        clean_url
        or (existing_report.target_url.strip() if existing_report else "")
        or infer_base_url(scenarios)
    )
    needs_base_url = any(
        not scenario.endpoint.strip().startswith(("http://", "https://"))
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

    auth_mode: AuthMode = "authenticated" if session_path.exists() else "guest"
    context_kwargs: dict[str, Any] = {}
    if session_path.exists():
        context_kwargs["storage_state"] = str(session_path)

    results: list[dict[str, Any]] = []
    with sync_playwright() as pw:
        request_context = pw.request.new_context(**context_kwargs)
        try:
            for scenario in scenarios:
                result = execute_api_scenario(
                    request_context,
                    scenario,
                    base_url=effective_base_url,
                )
                results.append(result)
                print(
                    f"[{result['status']}] {scenario.id} {scenario.method} {result['url']} -> {result['actual']}",
                    flush=True,
                )
        finally:
            request_context.dispose()

    passed, failed = merge_api_results(report, results, auth_mode=auth_mode)
    raw_findings_path.parent.mkdir(parents=True, exist_ok=True)
    raw_findings_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    build_qa_report(report, excel_path)

    print(
        f"Custom API selesai: {len(results)} skenario ({passed} Pass, {failed} Fail, mode={auth_mode}).",
        flush=True,
    )
    print(f"Laporan Excel diperbarui: {excel_path.resolve()}", flush=True)
    return 0


def _parse_json_object(raw: str, flag_name: str) -> dict[str, Any] | None:
    clean = raw.strip()
    if not clean:
        return None
    try:
        parsed = json.loads(clean)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{flag_name} harus berupa JSON object valid: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"{flag_name} harus berupa JSON object (dict).")
    return parsed


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run data-driven Custom API scenarios and merge results into QA findings."
    )
    parser.add_argument("--scenarios", default=str(SCENARIOS_PATH))
    parser.add_argument("--input", default=str(RAW_FINDINGS_PATH))
    parser.add_argument("--output-excel", default=str(EXCEL_REPORT_PATH))
    parser.add_argument("--session", default=str(SESSION_PATH))
    parser.add_argument("--url", default="")
    parser.add_argument("--endpoint", default="")
    parser.add_argument("--method", choices=list(VALID_HTTP_METHODS), default="GET")
    parser.add_argument("--headers", default="")
    parser.add_argument("--payload", default="")
    parser.add_argument("--expected-status", type=int, default=200)
    parser.add_argument("--expected-json-key", default="")
    parser.add_argument("--save-scenario", action="store_true")
    args = parser.parse_args()

    try:
        parsed_headers = _parse_json_object(args.headers, "--headers")
        parsed_payload = _parse_json_object(args.payload, "--payload")
    except ValueError as exc:
        print(str(exc), flush=True)
        raise SystemExit(1) from exc

    str_headers = (
        {str(k): str(v) for k, v in parsed_headers.items()}
        if parsed_headers is not None
        else None
    )

    exit_code = run_custom_api_suite(
        scenarios_path=Path(args.scenarios),
        raw_findings_path=Path(args.input),
        excel_path=Path(args.output_excel),
        session_path=Path(args.session),
        base_url=args.url,
        endpoint=args.endpoint,
        method=args.method,
        headers=str_headers,
        payload=parsed_payload,
        expected_status=args.expected_status,
        expected_json_key=args.expected_json_key,
        save_scenario=args.save_scenario,
    )
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
