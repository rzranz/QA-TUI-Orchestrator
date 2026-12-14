# QA-TUI-Orchestrator V.1

A terminal-based Quality Assurance orchestrator built with Python and Textual. `QA-TUI-Orchestrator` unifies authenticated web reconnaissance, live manual browser recording, AI-driven edge-case test synthesis, automated Playwright/pytest regression, data-driven API/UI scenario runners, guarded `k6` load testing, and multi-sheet Excel reporting into a single keyboard-driven workspace.

---

## Architecture Overview

The system follows a **file-backed hub-and-spoke architecture** centered on `output/raw_findings.json` (validated via Pydantic v2 schemas in `src/models.py`). Workers operate independently and read/write state through this central artifact rather than coupling directly to one another:

```text
                       [Auth Capture: recon_worker --auth]
                                        │
                                        ▼
        output/session.json + output/session_storage.json + chrome_auth_profile/
                                        │
     ┌──────────────────────────────────┼──────────────────────────────────┐
     ▼                                  ▼                                  ▼
recon_worker (--scan)          record_worker (--record)           custom_api / custom_ui
auto_runner (pytest)           ai_synthesizer (Gemini)            perf_runner (k6 GET)
     └──────────────────────────────────┼──────────────────────────────────┘
                                        ▼
                            output/raw_findings.json
                           (Single Source of Truth)
                                        │
                         ┌──────────────┴──────────────┐
                         ▼                             ▼
            src/reporting/report_builder.py       src/tui/app.py
          (output/Manual_Testing_Report.xlsx)  (KPI Strip, DataTable,
                                                Live Log, Archive/Reset)
```

1. **Session Layer (`output/session.json`, `output/session_storage.json`, `output/chrome_auth_profile/`):** Captures authenticated browser state once and reuses it across crawlers and runners.
2. **Execution Workers (`src/workers/` & `src/ai/`):** Collect routes, record manual steps, synthesize Negative/BVA/Edge test cases via Gemini, run automated/custom checks, and execute guarded load tests.
3. **Reporting & TUI (`src/reporting/` & `src/tui/app.py`):** Displays live KPI metrics in the terminal and compiles structured `.xlsx` deliverables with embedded charts and screenshot evidence.

---

## Prerequisites

- **Python:** 3.11 or higher
- **Playwright Chromium:** Required for reconnaissance, manual recording, and automated UI/API runners
- **Google Gemini API Key:** Required for `ai_synthesizer.py` (test case drafting and bug step refinement). *Note: Core runners and Excel report generation continue to work with graceful fallback if the API key is omitted or quota-limited.*
- **k6 CLI (Optional):** External [`k6`](https://k6.io/) binary available in system `PATH`, required only when running load tests via `perf_runner.py`.

---

## Installation & Setup

1. **Clone the repository:**
   ```bash
   git clone https://github.com/rzranz/QA-TUI-Orchestrator.git
   cd QA-TUI-Orchestrator
   ```

2. **Create and activate a virtual environment:**
   - **Windows (PowerShell):**
     ```powershell
     python -m venv .venv
     .\.venv\Scripts\Activate.ps1
     ```
   - **Linux / macOS:**
     ```bash
     python3 -m venv .venv
     source .venv/bin/activate
     ```

3. **Install Python dependencies and Playwright browser:**
   ```bash
   pip install -r requirements.txt
   playwright install chromium
   ```

4. **Configure environment variables:**
   - **Windows (PowerShell):**
     ```powershell
     Copy-Item .env.example .env
     ```
   - **Linux / macOS:**
     ```bash
     cp .env.example .env
     ```
   Open `.env` and set your API key:
   ```env
   GEMINI_API_KEY=your_gemini_api_key_here
   # Optional: override the default Gemini model (gemini-3.5-flash-lite)
   # GEMINI_MODEL=gemini-2.5-flash
   ```

---

## Quick Start: TUI Orchestrator Mode

Launch the interactive terminal interface from the project root:

```bash
python -m src.tui.app
```

### TUI Shortcuts & Layout

- **`q`** — Quit the TUI application
- **`r`** — Refresh KPI strip (`PAGES`, `TEST CASES`, `BUGS`, `SESSION`, `WORKER`) and findings table from `output/raw_findings.json`
- **Left Panel** — Target configuration inputs (`Target URL`, `Max Depth`, `Record Module`, `Record Title`, `Record Status`, `Perf VUs`, `Perf Duration (s)`) and 12 numbered orchestration buttons
- **Right Panel** — Tabbed workspace switching between **Findings & Test Cases** (`DataTable`) and **Live Execution Log** (`RichLog`)

### Recommended End-to-End QA Workflow

To avoid missing session state or empty baselines, run the pipeline in the following order:

| Stage | Module / Action | Purpose | Primary Output |
| :--- | :--- | :--- | :--- |
| **1. Auth Capture** | `recon_worker` (`--auth`) | Opens headed Chrome with a persistent profile so you can log in manually (including SSO/MFA). | `output/session.json`, `output/session_storage.json` |
| **2. Web Recon** | `recon_worker` (`--scan`) | Runs a headless read-only BFS crawl to map routes, DOM forms, mobile overflow issues, and baseline screenshots. | `output/raw_findings.json`, `output/evidence/` |
| **3. Manual Record** | `record_worker` (`--record`) | Records live browser interactions (`click`, `input`, `select`), captures bug screenshots, and reconciles previously failed test cases when re-tested as passing. | Updated `raw_findings.json` & `output/evidence/` |
| **4. AI Synthesis** | `ai_synthesizer` | Sends discovered routes/forms and bug logs to Gemini to generate Negative, Boundary Value Analysis (BVA), and Edge-case test drafts. | `AI Draft` test cases in `raw_findings.json` + `.xlsx` |
| **5. Automated & Custom Runs** | `auto_runner`, `custom_api_runner`, `custom_ui_runner` | Generates and executes `pytest` + Playwright suites for `Pending` cases and runs JSON-defined API/UI scenarios. | `tests/test_auto_regression.py`, `auto_regression_results.json`, updated `.xlsx` |
| **6. Guarded Load Test** | `perf_runner` | Generates and runs safety-capped read-only `GET` load tests via `k6` (auto-ramping stages above 50 VUs) with per-route bottleneck diagnostics. | `output/k6_guarded_perf.js`, `output/k6_summary.json`, updated `.xlsx` |
| **7. Report Export & Archive** | `report_builder` / TUI Archive | Exports the 4-sheet Excel report or archives the current session before resetting workspace state. | `output/Manual_Testing_Report.xlsx`, `output/archive/<timestamp>/` |

---

## Standalone CLI Usage (Without TUI)

Every worker exposes a CLI interface (`python -m <module> --help`) so individual stages can be scripted or run outside the TUI:

```bash
# 1. Capture authenticated session via headed Chrome
python -m src.workers.recon_worker --auth https://your-target-app.com

# 2. Run headless read-only reconnaissance crawl
python -m src.workers.recon_worker --scan https://your-target-app.com --max-depth 2

# 3. Record manual exploratory session and capture evidence
python -m src.workers.record_worker --record https://your-target-app.com --module "Auth" --title "Valid Login Flow" --status Pass

# 4. Synthesize AI edge-case test cases and refine bug steps
python -m src.ai.ai_synthesizer

# 5. Execute automated pytest + Playwright regression for Pending test cases
python -m src.workers.auto_runner

# 6. Run data-driven API and UI scenario suites
python -m src.workers.custom_api_runner
python -m src.workers.custom_ui_runner

# 7. Run guarded k6 load test against discovered routes
python -m src.workers.perf_runner --vus 10 --duration 10

# 8. Build Excel report manually (or test report formatting with --mock)
python -m src.reporting.report_builder
python -m src.reporting.report_builder --mock
```

---

## Configuring Custom API & UI Scenarios

Before running `custom_api_runner.py` or `custom_ui_runner.py` against a new application, update the JSON scenario definitions in `tests/data/` so they target your application URLs instead of sample endpoints:

- **`tests/data/api_scenarios.json`:** Defines HTTP endpoint checks (`GET` / `POST`), expected status codes, payloads, and response assertions executed via Playwright `APIRequestContext`.
- **`tests/data/ui_scenarios.json`:** Defines step-by-step headless browser flows (navigation, selectors, input values, and visibility/text assertions) using both `session.json` and `session_storage.json`.

---

## Output Artifacts Structure

All runtime state and deliverables are written inside `output/` (ignored by Git):

- `output/raw_findings.json` — Single source of truth storing discovered pages, forms, test cases (`Recon`, `Manual`, `AI Draft`, `Custom API`, `Custom UI`), bug reports, and `k6` performance metrics.
- `output/Manual_Testing_Report.xlsx` — Stakeholder-ready Excel workbook containing four formatted sheets:
  1. **Summary:** Execution KPIs, pass/fail distribution charts, and environment metadata.
  2. **Test Cases:** Full test matrix with source tags, priority, status, and actual vs. expected results.
  3. **Bug Reports:** Severity-ranked defect log with reproduction steps and clickable hyperlinks to local screenshots.
  4. **Performance:** Per-route latency percentiles (`p95`/`p99`), error rates, and bottleneck diagnostics from `k6`.
- `output/evidence/` — PNG screenshots captured during reconnaissance, UI failures, and manual bug recording.
- `output/archive/<timestamp>/` — Timestamped snapshots created when archiving a completed test cycle from the TUI.
