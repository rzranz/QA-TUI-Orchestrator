"""Lightweight JSON-RPC 2.0 stdio MCP Server for QA-TUI Orchestrator.

Zero extra dependencies required. Exposes QA-TUI workflows (summary, findings,
issue/re-open SOP formatting, recon, test runners, AI synthesis with Gemini or
Claude/Anthropic, and Excel/HTML reporting) to Claude Code, Claude Desktop,
or Antigravity.

Run:
    python -m src.mcp_server
"""

import json
from pathlib import Path
import subprocess
import sys
from typing import Any

from src.models import ReconReport
from src.reporting.html_report_builder import build_html_report
from src.reporting.issue_formatter import format_issue_report, format_reopen_report
from src.reporting.report_builder import build_qa_report

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_FINDINGS_PATH = PROJECT_ROOT / "output" / "raw_findings.json"
EXCEL_OUTPUT_PATH = PROJECT_ROOT / "output" / "Manual_Testing_Report.xlsx"
HTML_OUTPUT_PATH = PROJECT_ROOT / "output" / "QA_Report.html"

SERVER_INFO = {
    "name": "qa-tui-orchestrator",
    "version": "1.2.0",
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "qa_get_summary",
        "description": "Read KPI summary and metadata from output/raw_findings.json.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "qa_list_findings",
        "description": "List findings from raw_findings.json by category (test_cases, bugs, pages, missed_requirements, performance).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {
                    "type": "string",
                    "enum": ["test_cases", "bugs", "pages", "missed_requirements", "performance"],
                    "default": "bugs",
                },
                "status_filter": {
                    "type": "string",
                    "description": "Optional status/severity substring filter.",
                },
                "limit": {
                    "type": "integer",
                    "default": 25,
                },
            },
        },
    },
    {
        "name": "qa_format_issue_report",
        "description": "Format a bug from raw_findings.json into a Standard Issue Report (11-field) or Re-Open template.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "bug_id": {"type": "string", "description": "Bug ID, e.g. BUG-001"},
                "mode": {
                    "type": "string",
                    "enum": ["issue", "reopen"],
                    "default": "issue",
                },
                "ticket_id": {"type": "string", "description": "Issue tracker ticket ID for reopen mode"},
                "reason": {"type": "string", "description": "Specific reason for reopen mode"},
                "jam_url": {"type": "string", "description": "Optional Jam.dev evidence URL"},
                "pm_mention": {"type": "string", "default": "@PM"},
            },
            "required": ["bug_id"],
        },
    },
    {
        "name": "qa_run_recon",
        "description": "Run read-only Playwright recon crawler against a target URL.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target_url": {"type": "string"},
                "max_depth": {"type": "integer", "default": 1},
            },
            "required": ["target_url"],
        },
    },
    {
        "name": "qa_run_tests",
        "description": "Run QA-TUI automated worker: custom_api, custom_ui, auto_regression, or perf_k6.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "runner": {
                    "type": "string",
                    "enum": ["custom_api", "custom_ui", "auto_regression", "perf_k6"],
                },
                "base_url": {"type": "string", "description": "Optional target base URL"},
                "mode": {"type": "string", "description": "For auto_regression: pending|failed|all"},
                "vus": {"type": "integer", "default": 5, "description": "For perf_k6: virtual users"},
                "duration": {"type": "integer", "default": 10, "description": "For perf_k6: duration seconds"},
            },
            "required": ["runner"],
        },
    },
    {
        "name": "qa_synthesize_ai",
        "description": "Synthesize Negative/BVA/Edge AI Draft test cases using Claude or Gemini.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider": {
                    "type": "string",
                    "enum": ["auto", "claude", "gemini"],
                    "default": "auto",
                },
                "model": {"type": "string", "description": "Optional model override (e.g. claude-sonnet-4-20250514, gemini-2.5-flash)"},
            },
        },
    },
    {
        "name": "qa_export_reports",
        "description": "Export 8-sheet QA Excel workbook and/or interactive HTML QA report from raw_findings.json.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "format": {
                    "type": "string",
                    "enum": ["both", "excel", "html"],
                    "default": "both",
                },
            },
        },
    },
]


def _load_report() -> ReconReport:
    if not RAW_FINDINGS_PATH.exists():
        raise FileNotFoundError(f"Findings file not found: {RAW_FINDINGS_PATH}")
    return ReconReport.model_validate_json(RAW_FINDINGS_PATH.read_text(encoding="utf-8"))


def _run_module(args: list[str], timeout_sec: int = 180) -> str:
    proc = subprocess.run(
        [sys.executable, "-m", *args],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=timeout_sec,
        check=False,
    )
    output = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    combined = "\n".join(part for part in (output, err) if part)
    if proc.returncode != 0:
        raise RuntimeError(f"Command failed (exit {proc.returncode}):\n{combined[-3000:]}")
    return combined[-3000:] or "Completed successfully."


def _handle_tool_call(name: str, arguments: dict[str, Any]) -> str:
    if name == "qa_get_summary":
        report = _load_report()
        tc_by_status: dict[str, int] = {}
        for tc in report.test_cases:
            tc_by_status[tc.status] = tc_by_status.get(tc.status, 0) + 1
        bug_by_sev: dict[str, int] = {}
        for bug in report.bugs:
            bug_by_sev[bug.severity] = bug_by_sev.get(bug.severity, 0) + 1
        summary = {
            "target_url": report.target_url,
            "last_updated": report.last_updated,
            "project_name": report.metadata.project_name,
            "env": report.metadata.env,
            "release_wave": report.metadata.release_wave,
            "counts": {
                "pages": len(report.pages),
                "test_cases": len(report.test_cases),
                "bugs": len(report.bugs),
                "formula_checks": len(report.formula_checks),
                "log_activities": len(report.log_activities),
                "missed_requirements": len(report.missed_requirements),
            },
            "test_cases_by_status": tc_by_status,
            "bugs_by_severity": bug_by_sev,
            "has_performance": report.performance is not None,
        }
        return json.dumps(summary, ensure_ascii=False, indent=2)

    if name == "qa_list_findings":
        report = _load_report()
        category = arguments.get("category", "bugs")
        status_filter = (arguments.get("status_filter") or "").strip().lower()
        limit = max(1, min(int(arguments.get("limit", 25)), 100))

        if category == "performance":
            return json.dumps(
                report.performance.model_dump() if report.performance else None,
                ensure_ascii=False,
                indent=2,
            )

        items = getattr(report, category, [])
        dumped = [item.model_dump() for item in items]
        if status_filter:
            dumped = [
                item
                for item in dumped
                if status_filter in json.dumps(item, ensure_ascii=False).lower()
            ]
        return json.dumps(dumped[:limit], ensure_ascii=False, indent=2)

    if name == "qa_format_issue_report":
        report = _load_report()
        bug_id = str(arguments["bug_id"]).strip().upper()
        bug = next((b for b in report.bugs if b.id.upper() == bug_id), None)
        if bug is None:
            raise ValueError(f"Bug '{bug_id}' not found in raw_findings.json")
        mode = arguments.get("mode", "issue")
        if mode == "reopen":
            return format_reopen_report(
                bug,
                ticket_id=str(arguments.get("ticket_id", "")),
                reason=str(arguments.get("reason", "")),
                jam_url=str(arguments.get("jam_url", "")),
                pm_mention=str(arguments.get("pm_mention", "@PM")),
            )
        return format_issue_report(
            bug,
            report=report,
            jam_url=str(arguments.get("jam_url", "")),
        )

    if name == "qa_run_recon":
        target_url = str(arguments["target_url"]).strip()
        max_depth = int(arguments.get("max_depth", 1))
        return _run_module(
            ["src.workers.recon_worker", "--scan", target_url, "--max-depth", str(max_depth)]
        )

    if name == "qa_run_tests":
        runner = arguments["runner"]
        base_url = str(arguments.get("base_url", "")).strip()
        if runner == "custom_api":
            cmd = ["src.workers.custom_api_runner"]
            if base_url:
                cmd += ["--base-url", base_url]
            return _run_module(cmd)
        if runner == "custom_ui":
            cmd = ["src.workers.custom_ui_runner"]
            if base_url:
                cmd += ["--base-url", base_url]
            return _run_module(cmd)
        if runner == "auto_regression":
            mode = str(arguments.get("mode", "pending")).strip()
            return _run_module(["src.workers.auto_runner", "--mode", mode])
        if runner == "perf_k6":
            vus = int(arguments.get("vus", 5))
            duration = int(arguments.get("duration", 10))
            return _run_module(
                ["src.workers.perf_runner", "--vus", str(vus), "--duration", str(duration)]
            )
        raise ValueError(f"Unknown runner: {runner}")

    if name == "qa_synthesize_ai":
        cmd = ["src.ai.ai_synthesizer", "--provider", str(arguments.get("provider", "auto"))]
        if arguments.get("model"):
            cmd += ["--model", str(arguments["model"])]
        return _run_module(cmd)

    if name == "qa_export_reports":
        report = _load_report()
        fmt = arguments.get("format", "both")
        outputs: list[str] = []
        if fmt in ("both", "excel"):
            build_qa_report(report, EXCEL_OUTPUT_PATH)
            outputs.append(f"Excel: {EXCEL_OUTPUT_PATH}")
        if fmt in ("both", "html"):
            build_html_report(report, HTML_OUTPUT_PATH)
            outputs.append(f"HTML: {HTML_OUTPUT_PATH}")
        return "\n".join(outputs)

    raise ValueError(f"Unknown tool: {name}")


def _send(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def serve_stdio() -> None:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue

        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}

        if method == "notifications/initialized":
            continue

        try:
            if method == "initialize":
                result = {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": SERVER_INFO,
                }
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                tool_name = params.get("name", "")
                tool_args = params.get("arguments") or {}
                text = _handle_tool_call(tool_name, tool_args)
                result = {"content": [{"type": "text", "text": text}]}
            else:
                if req_id is not None:
                    _send(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32601, "message": f"Method not found: {method}"},
                        }
                    )
                continue

            if req_id is not None:
                _send({"jsonrpc": "2.0", "id": req_id, "result": result})
        except Exception as exc:
            if req_id is not None:
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": f"Error: {exc}"}],
                            "isError": True,
                        },
                    }
                )


if __name__ == "__main__":
    serve_stdio()
