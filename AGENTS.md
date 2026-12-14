# AGENTS.md — QA TUI Orchestrator v1.1 Rules
- Stack: Python 3.11+, Playwright (async), OpenPyXL, Textual, Google GenAI SDK (`google-genai`), Pydantic v2.
- Code Style: Clean, modular, self-documenting code without redundant inline comments.
- Non-Blocking Workers: Never use terminal `input()` inside Playwright workers; wait for browser page/context close events so TUI subprocesses do not deadlock.
- Data Integrity: Preserve `guest` vs `authenticated` findings and `Manual` vs `AI Draft` test cases via non-destructive merge in `output/raw_findings.json`.
- TUI Standard: Use a cohesive dark slate monochrome palette with a single sky-cyan accent (`#38bdf8`), top KPI status strip, tabbed views for Findings vs Logs, and responsive layout handling via `on_resize`.
