import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
from typing import Any
from urllib.parse import urlparse

from src.models import PerformanceResult, ReconReport, RoutePerfMetric, TestStatus
from src.reporting.report_builder import build_qa_report
from src.workers.recon_worker import SKIP_KEYWORDS, normalize_url

OUTPUT_DIR = Path("output")
RAW_FINDINGS_PATH = OUTPUT_DIR / "raw_findings.json"
EXCEL_REPORT_PATH = OUTPUT_DIR / "Manual_Testing_Report.xlsx"
PERF_SCRIPT_PATH = OUTPUT_DIR / "k6_guarded_perf.js"
PERF_SUMMARY_PATH = OUTPUT_DIR / "k6_summary.json"

DEFAULT_VUS = 10
DEFAULT_DURATION_SEC = 10
MAX_VUS = 1000
MAX_DURATION_SEC = 120
RAMPING_VU_THRESHOLD = 50
MAX_URLS = 15
P95_THRESHOLD_MS = 2000.0
ERROR_RATE_THRESHOLD = 0.10
PAYLOAD_LARGE_KB = 500.0
TTFB_DOMINANT_RATIO = 0.70
TRACKED_STATUS_CODES = (
    0,
    200,
    201,
    204,
    301,
    302,
    304,
    400,
    401,
    403,
    404,
    429,
    500,
    502,
    503,
    504,
)
STATUS_BUCKETS = ("2xx", "3xx", "4xx", "5xx", "other")


def clamp_guardrails(vus: int, duration_sec: int) -> tuple[int, int]:
    clamped_vus = max(1, min(int(vus), MAX_VUS))
    clamped_duration = max(1, min(int(duration_sec), MAX_DURATION_SEC))

    if clamped_vus != vus:
        print(
            f"Pagar pengaman aktif: VUs disesuaikan dari {vus} menjadi {clamped_vus} (batas keras maks {MAX_VUS} VUs).",
            flush=True,
        )
    if clamped_duration != duration_sec:
        print(
            f"Pagar pengaman aktif: durasi disesuaikan dari {duration_sec}s menjadi {clamped_duration}s (batas keras maks {MAX_DURATION_SEC}s).",
            flush=True,
        )

    return clamped_vus, clamped_duration


def is_readonly_safe_url(url: str) -> bool:
    raw = (url or "").strip()
    if not raw:
        return False
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    lowered = raw.lower()
    return not any(keyword in lowered for keyword in SKIP_KEYWORDS)


def extract_readonly_urls(report: ReconReport, max_urls: int = MAX_URLS) -> list[str]:
    candidates = [page.url for page in report.pages]
    if not candidates and report.target_url:
        candidates = [report.target_url]

    urls: list[str] = []
    seen: set[str] = set()
    for raw_url in candidates:
        if not is_readonly_safe_url(raw_url):
            continue
        normalized = normalize_url(raw_url)
        if normalized not in seen:
            seen.add(normalized)
            urls.append(normalized)
        if len(urls) >= max_urls:
            break
    return urls


def build_ramping_stages(vus: int, duration_sec: int) -> list[dict[str, Any]]:
    if duration_sec < 3:
        return [{"duration": f"{duration_sec}s", "target": vus}]
    ramp_up = max(1, round(duration_sec * 0.2))
    ramp_down = max(1, round(duration_sec * 0.2))
    peak = duration_sec - ramp_up - ramp_down
    return [
        {"duration": f"{ramp_up}s", "target": vus},
        {"duration": f"{peak}s", "target": vus},
        {"duration": f"{ramp_down}s", "target": 0},
    ]


def generate_k6_script(
    urls: list[str],
    vus: int,
    duration_sec: int,
    script_path: Path = PERF_SCRIPT_PATH,
) -> Path:
    script_path.parent.mkdir(parents=True, exist_ok=True)
    urls_json = json.dumps(urls, indent=2, ensure_ascii=False)

    if vus > RAMPING_VU_THRESHOLD:
        stages = build_ramping_stages(vus, duration_sec)
        stage_lines = [
            f"    {{ duration: '{stage['duration']}', target: {stage['target']} }},"
            for stage in stages
        ]
        load_config_lines = [
            "  stages: [",
            *stage_lines,
            "  ],",
        ]
    else:
        load_config_lines = [
            f"  vus: {vus},",
            f"  duration: '{duration_sec}s',",
        ]

    tracked_codes_json = json.dumps(list(TRACKED_STATUS_CODES))
    buckets_json = json.dumps(list(STATUS_BUCKETS))
    content = "\n".join(
        [
            "import http from 'k6/http';",
            "import { check, sleep } from 'k6';",
            "import { Counter, Rate, Trend } from 'k6/metrics';",
            "",
            f"const URLS = {urls_json};",
            f"const TRACKED_STATUSES = {tracked_codes_json};",
            f"const STATUS_BUCKETS = {buckets_json};",
            "",
            "const ROUTE_METRICS = URLS.map((_, idx) => {",
            "  const statuses = {};",
            "  for (const code of TRACKED_STATUSES) {",
            "    statuses[String(code)] = new Counter(`route_${idx}_st_${code}`);",
            "  }",
            "  for (const bucket of STATUS_BUCKETS) {",
            "    statuses[bucket] = new Counter(`route_${idx}_st_${bucket}`);",
            "  }",
            "  return {",
            "    hits: new Counter(`route_${idx}_hits`),",
            "    duration: new Trend(`route_${idx}_duration`, true),",
            "    ttfb: new Trend(`route_${idx}_ttfb`, true),",
            "    sizeKb: new Trend(`route_${idx}_size_kb`),",
            "    failed: new Rate(`route_${idx}_failed`),",
            "    statuses,",
            "  };",
            "});",
            "",
            "export const options = {",
            *load_config_lines,
            "  thresholds: {",
            f"    http_req_failed: ['rate<{ERROR_RATE_THRESHOLD}'],",
            f"    http_req_duration: ['p(95)<{int(P95_THRESHOLD_MS)}'],",
            "  },",
            "};",
            "",
            "export default function () {",
            "  for (let i = 0; i < URLS.length; i++) {",
            "    const url = URLS[i];",
            "    const m = ROUTE_METRICS[i];",
            "    const res = http.get(url, { tags: { method: 'GET', endpoint: url } });",
            "    const status = res.status || 0;",
            "    const isFailed = status < 200 || status >= 400;",
            "    const contentLength = res.headers && (res.headers['Content-Length'] || res.headers['content-length']);",
            "    const bodyBytes = res.body ? res.body.length : (contentLength ? parseInt(contentLength, 10) || 0 : 0);",
            "",
            "    m.hits.add(1);",
            "    m.duration.add((res.timings && res.timings.duration) || 0);",
            "    m.ttfb.add((res.timings && res.timings.waiting) || 0);",
            "    m.sizeKb.add(bodyBytes / 1024);",
            "    m.failed.add(isFailed);",
            "",
            "    const statusKey = String(status);",
            "    if (m.statuses[statusKey]) {",
            "      m.statuses[statusKey].add(1);",
            "    } else if (status >= 200 && status < 300) {",
            "      m.statuses['2xx'].add(1);",
            "    } else if (status >= 300 && status < 400) {",
            "      m.statuses['3xx'].add(1);",
            "    } else if (status >= 400 && status < 500) {",
            "      m.statuses['4xx'].add(1);",
            "    } else if (status >= 500 && status < 600) {",
            "      m.statuses['5xx'].add(1);",
            "    } else {",
            "      m.statuses['other'].add(1);",
            "    }",
            "",
            "    check(res, {",
            "      'status < 400': (r) => r.status >= 200 && r.status < 400,",
            "    });",
            "    sleep(0.5);",
            "  }",
            "}",
            "",
        ]
    )
    script_path.write_text(content, encoding="utf-8")
    return script_path


def _metric_values(metrics: dict[str, Any], name: str) -> dict[str, Any]:
    entry = metrics.get(name)
    if not isinstance(entry, dict):
        return {}
    values = entry.get("values")
    return values if isinstance(values, dict) else entry


def _extract_rate(metric_vals: dict[str, Any]) -> float:
    if "rate" in metric_vals:
        rate = float(metric_vals.get("rate") or 0.0)
    elif "value" in metric_vals:
        rate = float(metric_vals.get("value") or 0.0)
    else:
        passes = float(metric_vals.get("passes") or 0.0)
        fails = float(metric_vals.get("fails") or 0.0)
        total = passes + fails
        rate = (passes / total) if total > 0 else 0.0
    return round(max(0.0, min(rate, 1.0)), 4)


def _extract_route_path(url: str) -> str:
    parsed = urlparse(url)
    path = parsed.path or "/"
    if parsed.query:
        return f"{path}?{parsed.query}"
    return path


def diagnose_route_perf(
    p95_ms: float,
    ttfb_p95_ms: float,
    avg_kb: float,
    status_breakdown: dict[str, int],
    error_rate: float,
) -> str:
    count_429 = int(status_breakdown.get("429", 0))
    count_5xx_or_timeout = sum(
        int(v)
        for k, v in status_breakdown.items()
        if k == "0" or k.startswith("5")
    )
    total_errors = sum(
        int(v)
        for k, v in status_breakdown.items()
        if k == "0" or k.startswith("4") or k.startswith("5") or k == "other"
    )

    if count_429 > 0 and (
        total_errors == 0
        or count_429 >= total_errors / 2
        or count_429 >= count_5xx_or_timeout
    ):
        return "Rate limit / pembatasan request server"

    if count_5xx_or_timeout > 0:
        return "Server overload / gateway timeout"

    if p95_ms > P95_THRESHOLD_MS and ttfb_p95_ms >= p95_ms * TTFB_DOMINANT_RATIO:
        return "Pemrosesan backend/database lambat (TTFB dominan)"

    if avg_kb > PAYLOAD_LARGE_KB:
        return "Ukuran payload respons besar"

    if p95_ms > P95_THRESHOLD_MS:
        return "Latensi total melebihi ambang batas (> 2000 ms)"

    if error_rate >= ERROR_RATE_THRESHOLD:
        return "Tingkat error HTTP tinggi"

    return "Respons server & payload stabil"


def summarize_bottleneck(
    routes: list[RoutePerfMetric],
    status: TestStatus,
    p95_latency_ms: float,
    error_rate: float,
) -> str:
    normal_label = "Respons server & payload stabil"
    flagged = [
        r
        for r in routes
        if r.status == "Fail" or (r.diagnostic_reason and r.diagnostic_reason != normal_label)
    ]

    if not flagged:
        if status == "Pass":
            return "Seluruh endpoint merespons stabil dalam ambang batas (P95 < 2000 ms, Error < 10%)."
        reasons: list[str] = []
        if p95_latency_ms >= P95_THRESHOLD_MS:
            reasons.append(f"P95 global {p95_latency_ms:.2f} ms (>= {int(P95_THRESHOLD_MS)} ms)")
        if error_rate >= ERROR_RATE_THRESHOLD:
            reasons.append(f"Error rate global {error_rate * 100:.2f}% (>= {int(ERROR_RATE_THRESHOLD * 100)}%)")
        return "Bottleneck terdeteksi: " + "; ".join(reasons) + "." if reasons else "Pengujian tidak memenuhi ambang batas performa."

    ranked = sorted(
        flagged,
        key=lambda r: (r.status == "Fail", r.error_rate, r.p95_ms),
        reverse=True,
    )
    highlights = [
        f"{r.path} (P95 {r.p95_ms:.0f} ms, Err {r.error_rate * 100:.1f}% - {r.diagnostic_reason})"
        for r in ranked[:3]
    ]
    return f"Terdeteksi indikasi bottleneck pada {len(flagged)}/{len(routes)} rute: " + "; ".join(highlights) + "."


def _parse_route_metrics(
    metrics: dict[str, Any],
    urls: list[str],
) -> list[RoutePerfMetric]:
    routes: list[RoutePerfMetric] = []
    status_keys = [str(code) for code in TRACKED_STATUS_CODES] + list(STATUS_BUCKETS)

    for idx, url in enumerate(urls):
        hits_vals = _metric_values(metrics, f"route_{idx}_hits")
        dur_vals = _metric_values(metrics, f"route_{idx}_duration")
        ttfb_vals = _metric_values(metrics, f"route_{idx}_ttfb")
        size_vals = _metric_values(metrics, f"route_{idx}_size_kb")
        failed_vals = _metric_values(metrics, f"route_{idx}_failed")

        if not hits_vals and not dur_vals:
            continue

        hits = int(hits_vals.get("count") or 0)
        avg_ms = round(float(dur_vals.get("avg") or 0.0), 2)
        p95_ms = round(float(dur_vals.get("p(95)") or 0.0), 2)
        ttfb_p95_ms = round(float(ttfb_vals.get("p(95)") or 0.0), 2)
        max_ms = round(float(dur_vals.get("max") or 0.0), 2)
        avg_kb = round(float(size_vals.get("avg") or 0.0), 2)
        route_error_rate = _extract_rate(failed_vals)

        status_breakdown: dict[str, int] = {}
        for sk in status_keys:
            st_vals = _metric_values(metrics, f"route_{idx}_st_{sk}")
            count = int(st_vals.get("count") or 0)
            if count > 0:
                status_breakdown[sk] = count

        route_status: TestStatus = (
            "Pending"
            if hits == 0
            else (
                "Pass"
                if p95_ms < P95_THRESHOLD_MS and route_error_rate < ERROR_RATE_THRESHOLD
                else "Fail"
            )
        )
        reason = diagnose_route_perf(
            p95_ms=p95_ms,
            ttfb_p95_ms=ttfb_p95_ms,
            avg_kb=avg_kb,
            status_breakdown=status_breakdown,
            error_rate=route_error_rate,
        )

        routes.append(
            RoutePerfMetric(
                path=_extract_route_path(url),
                hits=hits,
                avg_ms=avg_ms,
                p95_ms=p95_ms,
                ttfb_p95_ms=ttfb_p95_ms,
                max_ms=max_ms,
                avg_kb=avg_kb,
                status_breakdown=status_breakdown,
                error_rate=route_error_rate,
                status=route_status,
                diagnostic_reason=reason,
            )
        )

    return routes


def parse_k6_summary(
    summary_data: dict[str, Any],
    vus: int,
    duration_sec: int,
    urls: list[str],
) -> PerformanceResult:
    metrics = summary_data.get("metrics") if isinstance(summary_data, dict) else {}
    if not isinstance(metrics, dict):
        metrics = {}

    duration_vals = _metric_values(metrics, "http_req_duration")
    reqs_vals = _metric_values(metrics, "http_reqs")
    failed_vals = _metric_values(metrics, "http_req_failed")

    min_ms = round(float(duration_vals.get("min") or 0.0), 2)
    avg_latency_ms = round(float(duration_vals.get("avg") or 0.0), 2)
    med_ms = round(float(duration_vals.get("med") or 0.0), 2)
    p90_ms = round(float(duration_vals.get("p(90)") or 0.0), 2)
    p95_latency_ms = round(float(duration_vals.get("p(95)") or 0.0), 2)
    max_ms = round(float(duration_vals.get("max") or 0.0), 2)
    requests_per_second = round(float(reqs_vals.get("rate") or 0.0), 2)
    total_requests = int(reqs_vals.get("count") or 0)
    error_rate = _extract_rate(failed_vals)

    if "passes" in failed_vals:
        failed_requests = int(failed_vals.get("passes") or 0)
    else:
        failed_requests = round(total_requests * error_rate)

    status: TestStatus = (
        "Pass"
        if total_requests > 0
        and p95_latency_ms < P95_THRESHOLD_MS
        and error_rate < ERROR_RATE_THRESHOLD
        else "Fail"
    )

    routes = _parse_route_metrics(metrics, urls)
    bottleneck_summary = summarize_bottleneck(routes, status, p95_latency_ms, error_rate)

    return PerformanceResult(
        executed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        vus=vus,
        duration_sec=duration_sec,
        total_requests=total_requests,
        min_ms=min_ms,
        avg_latency_ms=avg_latency_ms,
        med_ms=med_ms,
        p90_ms=p90_ms,
        p95_latency_ms=p95_latency_ms,
        max_ms=max_ms,
        requests_per_second=requests_per_second,
        failed_requests=failed_requests,
        error_rate=error_rate,
        urls_tested=urls,
        status=status,
        bottleneck_summary=bottleneck_summary,
        routes=routes,
    )


def print_missing_k6_diagnostic() -> None:
    print(
        "Binary 'k6' tidak ditemukan pada PATH sistem. Guarded Performance Test dibatalkan.",
        flush=True,
    )
    print(
        "Instal k6 terlebih dahulu lalu buka ulang terminal:",
        flush=True,
    )
    print("  - Windows (winget): winget install k6 --source winget", flush=True)
    print("  - Windows (choco) : choco install k6", flush=True)
    print("  - macOS (Homebrew): brew install k6", flush=True)
    print(
        "  - Panduan resmi   : https://grafana.com/docs/k6/latest/set-up/install-k6/",
        flush=True,
    )


def run_guarded_perf(
    input_path: Path = RAW_FINDINGS_PATH,
    excel_path: Path = EXCEL_REPORT_PATH,
    vus: int = DEFAULT_VUS,
    duration_sec: int = DEFAULT_DURATION_SEC,
    script_path: Path = PERF_SCRIPT_PATH,
    summary_path: Path = PERF_SUMMARY_PATH,
) -> int:
    if not input_path.exists():
        print(f"File temuan tidak ditemukan: {input_path}", flush=True)
        return 1

    k6_bin = shutil.which("k6")
    if not k6_bin:
        print_missing_k6_diagnostic()
        return 1

    report = ReconReport.model_validate_json(input_path.read_text(encoding="utf-8"))
    urls = extract_readonly_urls(report)
    if not urls:
        print(
            "Tidak ada URL GET read-only yang aman untuk diuji dari raw_findings.json.",
            flush=True,
        )
        return 1

    safe_vus, safe_duration = clamp_guardrails(vus, duration_sec)
    generate_k6_script(urls, safe_vus, safe_duration, script_path=script_path)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    if summary_path.exists():
        summary_path.unlink()

    cmd = [
        k6_bin,
        "run",
        "--summary-export",
        str(summary_path),
        str(script_path),
    ]
    mode_label = (
        "ramping stages 20%/60%/20%"
        if safe_vus > RAMPING_VU_THRESHOLD
        else "constant VUs"
    )
    print(
        f"Menjalankan Guarded Performance Test (k6): {safe_vus} VUs, {safe_duration}s ({mode_label}), {len(urls)} URL GET read-only.",
        flush=True,
    )
    print(f"Perintah: {' '.join(cmd)}", flush=True)
    proc = subprocess.run(cmd, check=False)

    if not summary_path.exists():
        print(
            f"Ringkasan k6 tidak dihasilkan ({summary_path}). Exit code k6: {proc.returncode}",
            flush=True,
        )
        return proc.returncode or 1

    try:
        summary_data = json.loads(summary_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"Gagal membaca ringkasan k6: {exc}", flush=True)
        return 1

    perf_result = parse_k6_summary(summary_data, safe_vus, safe_duration, urls)
    report.performance = perf_result
    report.last_updated = perf_result.executed_at
    input_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    build_qa_report(report, excel_path)

    print(
        f"Guarded Perf selesai ({perf_result.status}): "
        f"avg={perf_result.avg_latency_ms:.2f} ms, "
        f"p95={perf_result.p95_latency_ms:.2f} ms, "
        f"rps={perf_result.requests_per_second:.2f} req/s, "
        f"error_rate={perf_result.error_rate * 100:.2f}%.",
        flush=True,
    )
    print(f"Laporan Excel diperbarui: {excel_path.resolve()}", flush=True)
    return 0 if proc.returncode in (0, 99) else proc.returncode


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run guarded k6 read-only GET performance test from raw_findings.json."
    )
    parser.add_argument("--input", default=str(RAW_FINDINGS_PATH))
    parser.add_argument("--output-excel", default=str(EXCEL_REPORT_PATH))
    parser.add_argument("--vus", type=int, default=DEFAULT_VUS)
    parser.add_argument("--duration", type=int, default=DEFAULT_DURATION_SEC)
    parser.add_argument("--script-path", default=str(PERF_SCRIPT_PATH))
    parser.add_argument("--summary-path", default=str(PERF_SUMMARY_PATH))
    args = parser.parse_args()

    exit_code = run_guarded_perf(
        input_path=Path(args.input),
        excel_path=Path(args.output_excel),
        vus=args.vus,
        duration_sec=args.duration,
        script_path=Path(args.script_path),
        summary_path=Path(args.summary_path),
    )
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
