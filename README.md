<div align="center">

# QA-TUI-Orchestrator

**A keyboard-driven Quality Assurance orchestrator built with Python, Textual, Playwright, and GenAI.**

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-38bdf8?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Textual TUI](https://img.shields.io/badge/UI-Textual%20TUI-0f172a?style=flat-square)](https://textual.textualize.io/)
[![Playwright](https://img.shields.io/badge/Browser-Playwright-2ead33?style=flat-square&logo=playwright&logoColor=white)](https://playwright.dev/)
[![HTML & Excel Reports](https://img.shields.io/badge/Reports-HTML%20%2B%208--Sheet%20Excel-f59e0b?style=flat-square)](#output-artifacts--html-report)

<br />

<img src="docs/tui-preview.svg" alt="QA-TUI-Orchestrator Interface Preview" width="100%" />

</div>

---

## Overview

`QA-TUI-Orchestrator` unifies authenticated web reconnaissance, live manual browser recording, AI-driven edge-case test synthesis (Gemini or Claude), automated Playwright/pytest regression, data-driven API/UI scenario runners, guarded `k6` load testing, and **interactive HTML + 8-sheet Excel reporting** inside a single terminal workspace.

### Architecture

The system follows a **file-backed hub-and-spoke architecture** centered on `output/raw_findings.json` (validated via Pydantic v2 schemas in `src/models.py`):

```mermaid
flowchart TD
    Auth["1. Auth Capture<br/>(recon_worker --auth)"] --> State["output/session.json + session_storage.json"]
    State --> Recon["2. Web Recon<br/>(recon_worker --scan)"]
    State --> Record["3. Manual Record<br/>(record_worker --record)"]
    State --> Runners["5. Auto & Custom Runners<br/>(pytest / API / UI)"]
    Recon --> Raw["output/raw_findings.json<br/>(Single Source of Truth)"]
    Record --> Raw
    Runners --> Raw
    Raw --> AI["4. AI Synthesizer<br/>(Gemini / Claude)"] --> Raw
    Raw --> Perf["6. Guarded k6 Load Test<br/>(perf_runner)"] --> Raw
    Raw --> TUI["Live TUI Workspace<br/>(src/tui/app.py)"]
    Raw --> Excel["8-Sheet Excel Workbook<br/>(output/Manual_Testing_Report.xlsx)"]
    Raw --> HTML["Interactive HTML Report<br/>(output/QA_Report.html)"]
```

---

## Prerequisites

- **Python:** 3.11 or higher
- **Playwright Chromium:** Required for reconnaissance, manual recording, and automated UI/API runners
- **AI Provider Key (Optional):** `GEMINI_API_KEY` or `ANTHROPIC_AUTH_TOKEN` for `ai_synthesizer.py` (*core runners, TUI, Excel, and HTML reports work offline without an API key*)
- **k6 CLI (Optional):** External [`k6`](https://k6.io/) binary in `PATH`, required only for load testing via `perf_runner.py`

---

## Installation & Quick Start

1. **Clone & create a virtual environment:**
   ```bash
   git clone https://github.com/rzranz/QA-TUI-Orchestrator.git
   cd QA-TUI-Orchestrator
   python -m venv .venv
   ```
   Activate it:
   - **Windows (PowerShell):** `.\.venv\Scripts\Activate.ps1`
   - **Linux / macOS:** `source .venv/bin/activate`

2. **Install dependencies & Playwright Chromium:**
   ```bash
   pip install -r requirements.txt
   playwright install chromium
   ```

3. **Configure environment variables:**
   ```bash
   cp .env.example .env   # PowerShell: Copy-Item .env.example .env
   ```
   Edit `.env` to set either Gemini or Claude:
   ```env
   AI_PROVIDER=auto
   GEMINI_API_KEY=your_gemini_api_key_here
   # Or use Claude:
   # ANTHROPIC_BASE_URL=https://api.anthropic.com/v1
   # ANTHROPIC_AUTH_TOKEN=your_anthropic_api_key_here
   # CLAUDE_MODEL=claude-sonnet-4-20250514
   ```

4. **Launch the TUI:**
   ```bash
   python -m src.tui.app
   ```

---

## Interactive UI Tutorial (Step-by-Step)

Look at the TUI preview above — the workspace is divided into **3 visual zones**:

| Zone | Location | What It Does |
| :--- | :--- | :--- |
| **KPI Status Strip** | Top bar | Live counters for `PAGES`, `TEST CASES`, `BUGS`, `SESSION` (`Guest` / `Auth Ready`), and `WORKER` (`Idle` / `Running`). |
| **Orchestration Panel** | Left sidebar | Target URL input, project metadata setup, workflow execution buttons, and report/archive actions. |
| **Workspace Tabs** | Right main area | Switch between **Findings & Test Cases** (filterable `DataTable` + detail modal) and **Live Process Log** (`RichLog`). |

<details>
<summary><b>Step 1 — Capture Authenticated Session &amp; Configure Project Metadata</b></summary>

1. Enter your application base URL in the **Target URL** field on the left panel.
2. *(Optional)* Click **Setup Project Meta** to fill in UAT number, client/project name, QA PIC, environment (`Dev` / `Staging` / `Prod`), and reference links.
3. Click **1. Auth Capture** to launch a headed Chromium browser with a persistent profile (`output/chrome_auth_profile/`).
4. Log in manually (supports SSO, OTP, and MFA), then close the browser window. The KPI strip updates `SESSION` to **Auth Ready**.

</details>

<details>
<summary><b>Step 2 — Run Read-Only Web Reconnaissance</b></summary>

1. Click **2. Web Recon** and choose your crawl depth (`max_depth`).
2. The worker crawls pages in read-only mode, captures screenshots into `output/evidence/`, detects console/network errors and mobile overflow, and maps DOM forms.
3. Press <kbd>r</kbd> or wait for completion — discovered pages and baseline test cases appear in the **Findings & Test Cases** tab.

</details>

<details>
<summary><b>Step 3 — Record Manual Exploratory Flows &amp; Log Bugs</b></summary>

1. Click **3. Manual Record** to open the **Record Scenario Modal** (select `Role`, `Module`, `Title`, `Status`: Pass/Fail/Blocked, `Platform`, and `Finding At`).
2. Interact with the opened browser (`click`, `input`, `select`). When you close the browser, steps and screenshots are saved non-destructively into `output/raw_findings.json`.
3. To log a standalone defect or gap scope without launching a browser, use **Log Bug / Missed Req** directly from the left panel.

</details>

<details>
<summary><b>Step 4 — Synthesize AI Edge Cases &amp; Run Automated Suites</b></summary>

1. Click **4. AI Synthesize** to generate `AI Draft` test cases (Negative, Boundary Value Analysis, and Edge cases) using Gemini or Claude.
2. Run automated checks from the panel:
   - **Auto Regression (`pytest`)** — generates and executes `tests/test_auto_regression.py` for `Pending` test cases.
   - **Custom API / UI Runners** — executes JSON-defined scenarios from `tests/data/api_scenarios.json` and `tests/data/ui_scenarios.json`.
   - **Guarded k6 Perf** — runs read-only `GET` load tests with automatic safety ramping above 50 VUs.

</details>

<details>
<summary><b>Step 5 — Inspect Findings &amp; Export HTML / Excel Reports</b></summary>

1. Click any row in the **Findings & Test Cases** table (or use the category/status filter) to inspect full steps, expected vs. actual results, and evidence paths.
2. Click **Export Excel** to generate the 8-sheet workbook (`output/Manual_Testing_Report.xlsx`).
3. Click **Export HTML** (or run the HTML builder CLI) to generate a self-contained interactive dashboard (`output/QA_Report.html`).
4. When a test cycle is done, click **Archive & Reset** to snapshot everything into `output/archive/<timestamp>/`.

</details>

### Keyboard Shortcuts

- <kbd>q</kbd> — Quit the TUI application
- <kbd>r</kbd> — Refresh KPI strip and findings table from `output/raw_findings.json`
- <kbd>Esc</kbd> — Close active modal dialog

---

## Output Artifacts & HTML Report

All runtime state and deliverables are written inside `output/` (ignored by Git):

| Artifact | Generator | Description |
| :--- | :--- | :--- |
| `output/raw_findings.json` | All Workers | Single source of truth storing pages, forms, test cases (`Recon`, `Manual`, `AI Draft`, `Custom API`, `Custom UI`), bugs, formulas, audit logs, missed requirements, and `k6` metrics. |
| `output/QA_Report.html` | `html_report_builder.py` | **Self-contained Interactive HTML Report** with executive KPI cards, filterable test case & bug tables, embedded screenshot evidence links, performance breakdown, and execution log viewer — open directly in any browser with zero server required. |
| `output/Manual_Testing_Report.xlsx` | `report_builder.py` | **8-Sheet QA Excel Workbook** covering Summary & Charts, SIT/UAT Test Cases, Bug Reports, General Formula, Formula Checks, Log Activity (RBAC), Missed Requirements, and Performance (`k6`). |
| `output/evidence/` | Recon / Record / UI | PNG screenshots captured during reconnaissance, UI failures, and manual bug recording. |
| `output/archive/<timestamp>/` | TUI Archive | Timestamped snapshots created when archiving a completed test cycle. |

---

## Standalone CLI & MCP Server

Every worker can be run directly without the TUI (`python -m <module> --help`):

```bash
# 1. Capture authenticated session
python -m src.workers.recon_worker --auth https://your-target-app.com

# 2. Run headless read-only recon
python -m src.workers.recon_worker --scan https://your-target-app.com --max-depth 2

# 3. Record manual exploratory session
python -m src.workers.record_worker --record https://your-target-app.com --module "Auth" --title "Valid Login Flow" --status Pass

# 4. Synthesize AI edge-case test cases
python -m src.ai.ai_synthesizer

# 5. Run automated & custom suites
python -m src.workers.auto_runner
python -m src.workers.custom_api_runner --url https://your-target-app.com
python -m src.workers.custom_ui_runner --url https://your-target-app.com

# 6. Run guarded k6 load test
python -m src.workers.perf_runner --vus 10 --duration 10

# 7. Generate Excel & Interactive HTML Reports (use --mock to preview with sample data)
python -m src.reporting.report_builder --mock
python -m src.reporting.html_report_builder
```

### MCP Server Mode

`src/mcp_server.py` exposes a zero-dependency JSON-RPC 2.0 stdio MCP server (`qa_get_summary`, `qa_list_findings`, `qa_format_issue_report`, `qa_run_recon`, `qa_run_tests`, `qa_synthesize_ai`, `qa_export_reports`) for Claude Code, Claude Desktop, or Antigravity:

```bash
python -m src.mcp_server
```

---

## Verification & Offline Unit Tests

Run the offline smoke test suite (verifies Pydantic schemas, Excel/HTML report generation, issue formatting, and headless TUI mounting without requiring a live target URL):

```bash
python -m pytest tests/test_smoke_unit.py -v
```

Update `tests/data/api_scenarios.json` and `tests/data/ui_scenarios.json` with your application's endpoints and selectors before running the live scenario runners.
