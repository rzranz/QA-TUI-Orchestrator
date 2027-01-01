import argparse
import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from urllib.parse import urlparse

from playwright.async_api import async_playwright

from src.models import AuthMode, BugItem, ReconReport, TestCaseItem, TestStatus
from src.workers.recon_worker import (
    SESSION_STORAGE_PATH,
    is_ignored_console_error,
    is_ignored_network_entry,
    is_ignored_network_error,
    load_session_storage,
)

OUTPUT_DIR = Path("output")
SESSION_PATH = OUTPUT_DIR / "session.json"
RAW_FINDINGS_PATH = OUTPUT_DIR / "raw_findings.json"
EVIDENCE_DIR = OUTPUT_DIR / "evidence"

EXTERNAL_PROTOCOL_HOSTS = ("wa.me", "whatsapp.com")
ALLOWED_WEB_SCHEMES = frozenset({"http", "https", "about", ""})
FORM_ELEMENT_TAGS = frozenset({"input", "textarea", "select"})
ELEMENT_DESCRIPTOR_PATTERN = re.compile(r"^([a-zA-Z0-9_-]+)\[(.*)\]$", re.DOTALL)
NOISY_4XX_EXTENSIONS = (".ico", ".map", ".woff", ".woff2", ".ttf", ".eot")


@dataclass
class CapturedError:
    kind: str
    summary: str
    detail: str
    page_url: str
    step_index: int
    step_text: str
    timestamp: str
    evidence: str = ""
    status_code: int = 0
    method: str = ""
    endpoint_url: str = ""
    response_snippet: str = ""

RECORDER_INIT_SCRIPT = """
(() => {
    if (window.__qaRecorderAttached) return;
    window.__qaRecorderAttached = true;

    function describeElement(el) {
        if (!el) return 'unknown element';
        const tag = el.tagName ? el.tagName.toLowerCase() : 'element';
        const labelEl = el.id ? document.querySelector(`label[for="${CSS.escape(el.id)}"]`) : el.closest('label');
        const labelText = labelEl ? (labelEl.textContent || '').trim().replace(/\\s+/g, ' ') : '';
        const inputType = (el.getAttribute && el.getAttribute('type') || '').toLowerCase();
        const isButtonInput = tag === 'input' && (inputType === 'submit' || inputType === 'button' || inputType === 'reset');
        const text = (tag === 'textarea' || tag === 'select' || (tag === 'input' && !isButtonInput))
            ? ''
            : (el.textContent || el.value || '').trim().replace(/\\s+/g, ' ').slice(0, 50);
        const aria = el.getAttribute && (el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('name'));
        const descriptor = labelText || aria || text || el.id || tag;
        return `${tag}[${descriptor}]`;
    }

    document.addEventListener('click', (event) => {
        const rawTarget = event.target;
        const target = rawTarget && rawTarget.closest
            ? (rawTarget.closest('button, a, input, select, textarea, [role="button"], [role="link"]') || rawTarget)
            : rawTarget;
        if (!target) return;
        if (window.__recordQaEvent) {
            window.__recordQaEvent({
                event_type: 'click',
                element: describeElement(target),
                value: '',
                url: window.location.href,
            });
        }
    }, { capture: true, passive: true });

    document.addEventListener('change', (event) => {
        const target = event.target;
        if (!target || !target.tagName) return;
        const tag = target.tagName.toLowerCase();
        const inputType = (target.getAttribute && target.getAttribute('type') || '').toLowerCase();
        let eventType = 'input';
        let rawValue = '';

        if (tag === 'select') {
            eventType = 'select';
            const selected = target.options && target.selectedIndex >= 0 ? target.options[target.selectedIndex] : null;
            rawValue = selected ? ((selected.textContent || selected.value || '').trim()) : (target.value || '');
        } else {
            rawValue = inputType === 'password' ? '********' : (target.value || '');
        }

        if (window.__recordQaEvent) {
            window.__recordQaEvent({
                event_type: eventType,
                element: describeElement(target),
                value: String(rawValue).slice(0, 120),
                url: window.location.href,
            });
        }
    }, { capture: true, passive: true });
})();
"""


def is_external_protocol_url(url: str) -> bool:
    raw = (url or "").strip()
    if not raw:
        return False
    lowered = raw.lower()
    if lowered.startswith("whatsapp:"):
        return True
    parsed = urlparse(lowered)
    if parsed.scheme and parsed.scheme not in ALLOWED_WEB_SCHEMES:
        return True
    host = parsed.hostname or ""
    return any(host == domain or host.endswith(f".{domain}") for domain in EXTERNAL_PROTOCOL_HOSTS)


def is_external_protocol_error(text: str) -> bool:
    lowered = (text or "").lower()
    return "whatsapp:" in lowered or "wa.me" in lowered or "whatsapp.com" in lowered


def should_ignore_console_error(text: str) -> bool:
    lowered = (text or "").lower()
    return is_ignored_console_error(lowered) or ("/api/session" in lowered and "401" in lowered)


def should_ignore_4xx_response(status: int, url: str, auth_mode: AuthMode = "authenticated") -> bool:
    if is_ignored_network_error(status, url):
        return True
    parsed = urlparse((url or "").strip())
    path_low = (parsed.path or "").lower()
    if status == 404 and (path_low.endswith(NOISY_4XX_EXTENSIONS) or "favicon" in path_low):
        return True
    if status == 401 and auth_mode == "guest" and "/api/session" in path_low:
        return True
    return False


def extract_response_snippet(body_text: str, max_len: int = 360) -> str:
    raw = (body_text or "").strip()
    if not raw:
        return ""
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            priority_keys = ("message", "error", "errors", "detail", "msg", "code", "status")
            picked = {k: parsed[k] for k in priority_keys if k in parsed and parsed[k] not in (None, "", [], {})}
            compact = json.dumps(picked if picked else parsed, ensure_ascii=False)
        else:
            compact = json.dumps(parsed, ensure_ascii=False)
    except Exception:
        cleaned = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.IGNORECASE | re.DOTALL)
        cleaned = re.sub(r"<[^>]+>", " ", cleaned)
        compact = re.sub(r"\s+", " ", cleaned).strip()
    if len(compact) > max_len:
        return f"{compact[:max_len - 3]}..."
    return compact


async def capture_error_evidence(
    target_page,
    screenshot_path: Path,
    err: CapturedError,
    screenshot_lock: asyncio.Lock,
) -> bool:
    try:
        await asyncio.sleep(0.25)
    except Exception:
        pass
    try:
        if target_page.is_closed() or is_external_protocol_url(target_page.url):
            return False
        async with screenshot_lock:
            if target_page.is_closed() or is_external_protocol_url(target_page.url):
                return False

            badge_map = {
                "network_5xx": (f"HTTP {err.status_code or 500}", "#ef4444"),
                "network_4xx": (f"HTTP {err.status_code or 400}", "#f59e0b"),
                "request_failed": ("NETWORK FAILED", "#ef4444"),
                "pageerror": ("PAGE CRASH", "#ef4444"),
                "console": ("CONSOLE ERROR", "#f97316"),
            }
            badge_label, accent_color = badge_map.get(err.kind, ("QA ERROR", "#ef4444"))
            overlay_payload = {
                "badge": badge_label,
                "accent": accent_color,
                "summary": err.summary[:160],
                "detail": (err.response_snippet or err.detail)[:320],
                "pageUrl": err.page_url[:140],
                "step": f"Setelah step #{err.step_index}: {err.step_text}"[:120],
                "ts": err.timestamp,
            }

            overlay_injected = False
            try:
                await target_page.evaluate(
                    """(info) => {
                        const existing = document.getElementById('__qa_evidence_overlay__');
                        if (existing) existing.remove();

                        const highlighted = [];
                        const selectors = '[role="alert"], .alert-danger, .alert-error, .toast-error, .error-message, [aria-invalid="true"]';
                        document.querySelectorAll(selectors).forEach((el) => {
                            const rect = el.getBoundingClientRect();
                            if (rect.width > 0 && rect.height > 0 && rect.top < window.innerHeight && rect.bottom > 0) {
                                el.dataset.__qaPrevOutline = el.style.outline || '';
                                el.dataset.__qaPrevOutlineOffset = el.style.outlineOffset || '';
                                el.style.outline = '2px solid #ef4444';
                                el.style.outlineOffset = '2px';
                                highlighted.push(el);
                            }
                        });
                        window.__qaHighlightedEls = highlighted;

                        const bar = document.createElement('div');
                        bar.id = '__qa_evidence_overlay__';
                        Object.assign(bar.style, {
                            position: 'fixed',
                            left: '12px',
                            right: '12px',
                            bottom: '12px',
                            zIndex: '2147483647',
                            background: 'rgba(9, 13, 22, 0.95)',
                            color: '#f8fafc',
                            border: `2px solid ${info.accent}`,
                            borderRadius: '10px',
                            padding: '10px 14px',
                            fontFamily: "Consolas, 'Segoe UI', monospace",
                            fontSize: '12px',
                            lineHeight: '1.45',
                            boxShadow: '0 10px 30px rgba(0, 0, 0, 0.55)',
                            pointerEvents: 'none',
                        });

                        const header = document.createElement('div');
                        Object.assign(header.style, {
                            display: 'flex',
                            alignItems: 'center',
                            gap: '8px',
                            flexWrap: 'wrap',
                            marginBottom: '4px',
                        });

                        const badge = document.createElement('span');
                        badge.textContent = info.badge;
                        Object.assign(badge.style, {
                            background: info.accent,
                            color: '#090d16',
                            fontWeight: '700',
                            padding: '2px 7px',
                            borderRadius: '4px',
                            fontSize: '11px',
                        });

                        const title = document.createElement('span');
                        title.textContent = info.summary;
                        title.style.fontWeight = '700';
                        title.style.color = '#f8fafc';

                        const meta = document.createElement('span');
                        meta.textContent = `[${info.ts}] ${info.step}`;
                        meta.style.color = '#94a3b8';
                        meta.style.marginLeft = 'auto';

                        header.appendChild(badge);
                        header.appendChild(title);
                        header.appendChild(meta);
                        bar.appendChild(header);

                        const urlLine = document.createElement('div');
                        urlLine.textContent = `Page: ${info.pageUrl}`;
                        urlLine.style.color = '#38bdf8';
                        urlLine.style.marginBottom = '3px';
                        urlLine.style.wordBreak = 'break-all';
                        bar.appendChild(urlLine);

                        if (info.detail && info.detail !== info.summary) {
                            const detailLine = document.createElement('div');
                            detailLine.textContent = `Detail: ${info.detail}`;
                            detailLine.style.color = '#fecaca';
                            detailLine.style.wordBreak = 'break-word';
                            bar.appendChild(detailLine);
                        }

                        (document.body || document.documentElement).appendChild(bar);
                    }""",
                    overlay_payload,
                )
                overlay_injected = True
            except Exception:
                overlay_injected = False

            try:
                await target_page.screenshot(path=str(screenshot_path), full_page=False)
                return True
            finally:
                if overlay_injected:
                    try:
                        await target_page.evaluate(
                            """() => {
                                const el = document.getElementById('__qa_evidence_overlay__');
                                if (el) el.remove();
                                if (Array.isArray(window.__qaHighlightedEls)) {
                                    window.__qaHighlightedEls.forEach((node) => {
                                        node.style.outline = node.dataset.__qaPrevOutline || '';
                                        node.style.outlineOffset = node.dataset.__qaPrevOutlineOffset || '';
                                        delete node.dataset.__qaPrevOutline;
                                        delete node.dataset.__qaPrevOutlineOffset;
                                    });
                                    window.__qaHighlightedEls = [];
                                }
                            }"""
                        )
                    except Exception:
                        pass
    except Exception:
        return False


def build_session_storage_once_script(storage_data: dict[str, str]) -> str:
    payload = json.dumps(storage_data)
    return (
        "(() => {\n"
        "    if (window !== window.top) return;\n"
        "    const protocol = window.location ? window.location.protocol : '';\n"
        "    if (protocol !== 'http:' && protocol !== 'https:') return;\n"
        "    const host = (window.location.hostname || '').toLowerCase();\n"
        "    if (host === 'wa.me' || host.endsWith('.wa.me') || host === 'whatsapp.com' || host.endsWith('.whatsapp.com')) return;\n"
        "    const guardKey = '__qa_session_storage_injected__';\n"
        "    try {\n"
        "        if (window.sessionStorage.getItem(guardKey) === '1') return;\n"
        f"        const items = {payload};\n"
        "        for (const [key, value] of Object.entries(items)) {\n"
        "            if (window.sessionStorage.getItem(key) === null) {\n"
        "                window.sessionStorage.setItem(key, String(value));\n"
        "            }\n"
        "        }\n"
        "        window.sessionStorage.setItem(guardKey, '1');\n"
        "    } catch (_) {}\n"
        "})();"
    )


def next_tc_id(existing: list[TestCaseItem]) -> str:
    max_num = 0
    for tc in existing:
        match = re.search(r"(\d+)$", tc.id)
        if match:
            max_num = max(max_num, int(match.group(1)))
    return f"TC-{max_num + 1:03d}"


def next_bug_number(existing: list[BugItem]) -> int:
    max_num = 0
    for bug in existing:
        match = re.search(r"(\d+)$", bug.id)
        if match:
            max_num = max(max_num, int(match.group(1)))
    return max_num + 1


def parse_element_descriptor(element: str) -> tuple[str, str]:
    raw = (element or "").strip()
    match = ELEMENT_DESCRIPTOR_PATTERN.match(raw)
    if match:
        tag = match.group(1).lower()
        descriptor = match.group(2)
    else:
        tag = ""
        descriptor = raw
    cleaned = re.sub(r"\s+", " ", descriptor).strip()
    cleaned = re.sub(r"\s*\*+\s*$", "", cleaned).strip()
    return tag, cleaned or raw or "elemen"


def normalize_element_key(element: str) -> str:
    tag, label = parse_element_descriptor(element)
    return f"{tag}:{label.lower()}"


def format_recorded_step(event_type: str, element: str, value: str) -> str:
    _, label = parse_element_descriptor(element)
    clean_value = re.sub(r"\s+", " ", str(value or "")).strip()
    if event_type == "click":
        return f"Klik {label}"
    if event_type == "select":
        return f"Pilih {label} dengan {clean_value}" if clean_value else f"Pilih {label}"
    return f"Isi {label} dengan {clean_value}" if clean_value else f"Kosongkan {label}"


def flush_pending_step(entries: list[dict[str, object]]) -> tuple[int, str] | None:
    if entries and not entries[-1].get("printed", True):
        entries[-1]["printed"] = True
        return len(entries), str(entries[-1]["text"])
    return None


def apply_recorded_event(
    entries: list[dict[str, object]],
    recorded_data: dict[str, str],
    info: dict,
) -> list[tuple[int, str]]:
    event_type = str(info.get("event_type") or "").strip().lower()
    if event_type not in ("click", "input", "change", "select"):
        return []

    element = str(info.get("element") or "element")
    value = re.sub(r"\s+", " ", str(info.get("value") or "")).strip()
    tag, label = parse_element_descriptor(element)
    element_key = normalize_element_key(element)
    step_text = format_recorded_step(event_type, element, value)
    ready_steps: list[tuple[int, str]] = []

    if event_type == "click":
        if (
            entries
            and tag in FORM_ELEMENT_TAGS
            and entries[-1]["event_type"] == "click"
            and entries[-1]["element_key"] == element_key
        ):
            return []
        flushed = flush_pending_step(entries)
        if flushed is not None:
            ready_steps.append(flushed)
        defer_print = tag in FORM_ELEMENT_TAGS
        entries.append(
            {
                "event_type": "click",
                "element_key": element_key,
                "text": step_text,
                "printed": not defer_print,
            }
        )
        if not defer_print:
            ready_steps.append((len(entries), step_text))
        return ready_steps

    if value:
        recorded_data[label] = value

    if (
        entries
        and entries[-1]["event_type"] == "click"
        and entries[-1]["element_key"] == element_key
    ):
        entries.pop()
    else:
        flushed = flush_pending_step(entries)
        if flushed is not None:
            ready_steps.append(flushed)

    entries.append(
        {
            "event_type": event_type,
            "element_key": element_key,
            "text": step_text,
            "printed": True,
        }
    )
    ready_steps.append((len(entries), step_text))
    return ready_steps


def load_or_init_report(path: Path, target_url: str) -> ReconReport:
    if path.exists():
        try:
            return ReconReport.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return ReconReport(target_url=target_url)


def normalize_finding_key(module: str, title: str) -> tuple[str, str]:
    return module.strip().lower(), title.strip().lower()


def reconcile_passed_recording(
    report: ReconReport,
    recorded_tc: TestCaseItem,
) -> tuple[int, int, TestCaseItem | None]:
    target_key = normalize_finding_key(recorded_tc.module, recorded_tc.title)
    updated_tcs = 0
    matched_tc: TestCaseItem | None = None

    for existing_tc in report.test_cases:
        if (
            existing_tc.status == "Fail"
            and normalize_finding_key(existing_tc.module, existing_tc.title) == target_key
        ):
            existing_tc.status = "Pass"
            existing_tc.steps = recorded_tc.steps
            existing_tc.test_data = recorded_tc.test_data
            existing_tc.actual = recorded_tc.actual
            existing_tc.evidence = recorded_tc.evidence
            updated_tcs += 1
            matched_tc = existing_tc

    original_bug_count = len(report.bugs)
    report.bugs = [
        bug
        for bug in report.bugs
        if normalize_finding_key(bug.module, bug.title) != target_key
    ]
    removed_bugs = original_bug_count - len(report.bugs)
    return updated_tcs, removed_bugs, matched_tc


def build_recorded_bugs(
    existing_bugs: list[BugItem],
    module: str,
    tc_id: str,
    title: str,
    steps: str,
    evidence: str,
    auth_mode: AuthMode,
    console_errors: list[str],
    network_errors: list[str],
    status: TestStatus = "Pass",
    actual: str = "",
    expected: str = "",
    user_role: str = "All User",
    platform: str = "LMS",
    user_story: str = "",
    priority: str = "High",
    assignee_dev: str = "",
    up_wave: str = "Up 1 W 1",
    env: str = "Staging",
    finding_at: str = "Internal QA",
    created_by: str = "QA Team",
    notes: str = "",
    captured_errors: list[CapturedError] | None = None,
) -> list[BugItem]:
    bugs: list[BugItem] = []
    bug_idx = next_bug_number(existing_bugs)
    now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    clean_prio = priority if priority in ("Low", "Medium", "High") else "High"
    clean_expected = (expected or "").strip() or "Alur aksi berjalan sesuai ekspektasi tanpa error."

    if status == "Fail" and not captured_errors:
        fail_actual = (
            actual.strip()
            if actual.strip()
            else f"Pengujian manual {tc_id} ({title}) ditandai Fail oleh tester."
        )
        bugs.append(
            BugItem(
                id=f"BUG-{bug_idx:03d}",
                module=module,
                title=title,
                severity=clean_prio,
                priority=clean_prio,
                steps=steps,
                expected=clean_expected,
                actual=fail_actual,
                evidence=evidence,
                source="Manual",
                auth_mode=auth_mode,
                user_role=user_role,
                platform=platform,
                user_story=user_story,
                assignee_dev=assignee_dev,
                bug_status="New",
                up_wave=up_wave,
                env=env,
                notes=notes,
                finding_at=finding_at,
                created_by=created_by,
                created_at=now_ts,
            )
        )
        bug_idx += 1

    if captured_errors is not None:
        seen_keys: set[tuple[str, str, str]] = set()
        for err in captured_errors:
            dedup = (err.kind, err.summary, err.page_url)
            if dedup in seen_keys:
                continue
            seen_keys.add(dedup)

            is_network = err.kind in ("network_5xx", "network_4xx", "request_failed")
            bug_platform = "BE" if is_network else platform
            if err.kind in ("network_5xx", "request_failed", "pageerror"):
                sev = "High"
            elif err.kind == "network_4xx":
                sev = "High" if err.status_code in (400, 401, 403, 404, 422) else "Medium"
            else:
                sev = "Medium"

            prefix_map = {
                "network_5xx": f"Server error saat E2E ({tc_id})",
                "network_4xx": f"API error {err.status_code} saat E2E ({tc_id})",
                "request_failed": f"Network gagal saat E2E ({tc_id})",
                "pageerror": f"Page crash saat E2E ({tc_id})",
                "console": f"Console error saat E2E ({tc_id})",
            }
            short_summary = err.summary if len(err.summary) <= 115 else f"{err.summary[:112]}..."
            bug_title = f"{prefix_map.get(err.kind, f'Error saat E2E ({tc_id})')}: {short_summary}"

            expected_msg = (
                "Seluruh request API selama alur E2E berhasil (HTTP 2xx/3xx) tanpa error response."
                if is_network
                else "Tidak ada runtime/console error selama alur E2E."
            )
            actual_lines = [
                f"Terjadi di halaman: {err.page_url}",
                f"Pemicu: Setelah step #{err.step_index} ({err.step_text}) pada {err.timestamp}",
                f"Error: {err.detail}",
            ]
            if err.response_snippet:
                actual_lines.append(f"Response Body: {err.response_snippet}")

            bugs.append(
                BugItem(
                    id=f"BUG-{bug_idx:03d}",
                    module=module,
                    title=bug_title,
                    severity=sev,
                    priority=sev,
                    steps=steps,
                    expected=expected_msg,
                    actual="\n".join(actual_lines),
                    evidence=err.evidence or evidence,
                    source="Manual",
                    auth_mode=auth_mode,
                    user_role=user_role,
                    platform=bug_platform,
                    user_story=user_story,
                    assignee_dev=assignee_dev,
                    bug_status="New",
                    up_wave=up_wave,
                    env=env,
                    notes=notes,
                    finding_at=finding_at,
                    created_by=created_by,
                    created_at=now_ts,
                )
            )
            bug_idx += 1
        return bugs

    for err in list(dict.fromkeys(network_errors)):
        if is_ignored_network_entry(err):
            continue
        bugs.append(
            BugItem(
                id=f"BUG-{bug_idx:03d}",
                module=module,
                title=f"Server error saat record ({tc_id}): {err}",
                severity="High",
                priority="High",
                steps=steps,
                expected="Seluruh request jaringan selama alur aksi mengembalikan status HTTP < 500.",
                actual=f"Request gagal selama rekaman {tc_id} ({title}): {err}",
                evidence=evidence,
                source="Manual",
                auth_mode=auth_mode,
                user_role=user_role,
                platform="BE",
                user_story=user_story,
                assignee_dev=assignee_dev,
                bug_status="New",
                up_wave=up_wave,
                env=env,
                notes=notes,
                finding_at=finding_at,
                created_by=created_by,
                created_at=now_ts,
            )
        )
        bug_idx += 1

    for err in list(dict.fromkeys(console_errors)):
        if should_ignore_console_error(err):
            continue
        first_line = err.splitlines()[0].strip() if err.strip() else err.strip()
        short_msg = first_line if len(first_line) <= 120 else f"{first_line[:117]}..."
        bugs.append(
            BugItem(
                id=f"BUG-{bug_idx:03d}",
                module=module,
                title=f"Console error ({tc_id}): {short_msg}",
                severity="Medium",
                priority="Medium",
                steps=steps,
                expected="Tidak ada runtime atau console error selama alur aksi.",
                actual=err,
                evidence=evidence,
                source="Manual",
                auth_mode=auth_mode,
                user_role=user_role,
                platform=platform,
                user_story=user_story,
                assignee_dev=assignee_dev,
                bug_status="New",
                up_wave=up_wave,
                env=env,
                notes=notes,
                finding_at=finding_at,
                created_by=created_by,
                created_at=now_ts,
            )
        )
        bug_idx += 1

    return bugs


async def run_record(
    url: str,
    module: str,
    title: str,
    status: str = "Auto",
    actual: str = "",
    role: str = "ADMIN",
    user_story: str = "",
    pre_condition: str = "",
    expected: str = "",
    platform: str = "LMS",
    priority: str = "High",
    assignee_dev: str = "",
    up_wave: str = "",
    env: str = "",
    finding_at: str = "Internal QA",
    created_by: str = "",
    notes: str = "",
    test_type: str = "E2E",
    capture_4xx: bool = True,
    session_path: Path = SESSION_PATH,
    session_storage_path: Path = SESSION_STORAGE_PATH,
    output_path: Path = RAW_FINDINGS_PATH,
    evidence_dir: Path = EVIDENCE_DIR,
) -> TestCaseItem:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    report = load_or_init_report(output_path, url)
    tc_id = next_tc_id(report.test_cases)
    screenshot_name = f"{tc_id}.png"
    screenshot_path = evidence_dir / screenshot_name
    evidence_rel = f"evidence/{screenshot_name}"

    recorded_entries: list[dict[str, object]] = [
        {"event_type": "open", "element_key": "", "text": f"Buka halaman {url}", "printed": True}
    ]
    recorded_data: dict[str, str] = {}
    console_errors: list[str] = []
    network_errors: list[str] = []
    captured_errors: list[CapturedError] = []
    seen_error_keys: set[tuple[str, str, str]] = set()
    error_counter = 0

    session_storage_data = load_session_storage(session_storage_path)
    auth_mode: AuthMode = (
        "authenticated" if (session_path.exists() or bool(session_storage_data)) else "guest"
    )

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=False,
            args=["--start-maximized"],
        )
        context_kwargs: dict = {"no_viewport": True}
        if session_path.exists():
            context_kwargs["storage_state"] = str(session_path)
            print(f"Memuat sesi dari {session_path}", flush=True)

        context = await browser.new_context(**context_kwargs)
        if session_storage_data:
            await context.add_init_script(
                build_session_storage_once_script(session_storage_data)
            )
            print(f"Menyuntikkan sessionStorage dari {session_storage_path}", flush=True)

        await context.add_init_script(RECORDER_INIT_SCRIPT)

        screenshot_lock = asyncio.Lock()
        pending_tasks: set[asyncio.Task] = set()
        attached_pages: set[int] = set()
        last_navigated_url: dict[int, str] = {}
        session_done = asyncio.Event()
        main_page = None

        def track_task(coro) -> None:
            task = asyncio.create_task(coro)
            pending_tasks.add(task)
            task.add_done_callback(pending_tasks.discard)

        async def safe_close_page(target_page) -> None:
            try:
                if not target_page.is_closed():
                    await target_page.close()
            except Exception:
                pass

        async def capture_screenshot(target_page) -> None:
            try:
                if target_page.is_closed() or is_external_protocol_url(target_page.url):
                    return
                async with screenshot_lock:
                    if target_page.is_closed() or is_external_protocol_url(target_page.url):
                        return
                    await target_page.screenshot(path=str(screenshot_path), full_page=False)
            except Exception:
                pass

        def emit_pending_step() -> None:
            flushed = flush_pending_step(recorded_entries)
            if flushed is not None:
                step_num, step_text = flushed
                print(f"  [REC] {step_num}. {step_text}", flush=True)

        def check_session_done(_=None) -> None:
            open_pages = [
                p for p in context.pages
                if not p.is_closed() and not is_external_protocol_url(p.url)
            ]
            if not open_pages:
                session_done.set()

        def current_step_context() -> tuple[int, str]:
            if recorded_entries:
                return len(recorded_entries), str(recorded_entries[-1]["text"])
            return 1, f"Buka halaman {url}"

        async def record_captured_error(
            target_page,
            kind: str,
            summary: str,
            detail: str,
            status_code: int = 0,
            method: str = "",
            endpoint_url: str = "",
            response_snippet: str = "",
        ) -> None:
            nonlocal error_counter
            page_url = ""
            try:
                if not target_page.is_closed():
                    page_url = target_page.url or url
            except Exception:
                page_url = url
            if is_external_protocol_url(page_url):
                return

            dedup_key = (kind, summary, page_url)
            if dedup_key in seen_error_keys:
                return
            seen_error_keys.add(dedup_key)

            error_counter += 1
            step_idx, step_txt = current_step_context()
            ts = datetime.now().strftime("%H:%M:%S")
            err_img_name = f"{tc_id}_err_{error_counter:02d}.png"
            err_img_path = evidence_dir / err_img_name
            err_obj = CapturedError(
                kind=kind,
                summary=summary,
                detail=detail,
                page_url=page_url,
                step_index=step_idx,
                step_text=step_txt,
                timestamp=ts,
                evidence="",
                status_code=status_code,
                method=method,
                endpoint_url=endpoint_url,
                response_snippet=response_snippet,
            )
            captured_errors.append(err_obj)

            captured_ok = await capture_error_evidence(
                target_page, err_img_path, err_obj, screenshot_lock
            )
            if captured_ok:
                err_obj.evidence = f"evidence/{err_img_name}"

            snippet_note = f" | Body: {response_snippet[:120]}" if response_snippet else ""
            ev_note = f" | Evidence: {err_obj.evidence}" if err_obj.evidence else ""
            print(
                f"  [ERR] [{kind.upper()}] {summary} @ {page_url}{snippet_note}{ev_note}",
                flush=True,
            )

        def attach_page(target_page) -> None:
            if is_external_protocol_url(target_page.url):
                if target_page is not main_page:
                    track_task(safe_close_page(target_page))
                return

            page_id = id(target_page)
            if page_id in attached_pages:
                return
            attached_pages.add(page_id)

            def on_console(msg) -> None:
                if msg.type != "error":
                    return
                if (
                    is_external_protocol_url(target_page.url)
                    or is_external_protocol_error(msg.text)
                    or should_ignore_console_error(msg.text)
                ):
                    return
                console_errors.append(msg.text)
                first_line = msg.text.splitlines()[0].strip() if msg.text.strip() else msg.text.strip()
                track_task(
                    record_captured_error(
                        target_page,
                        kind="console",
                        summary=first_line[:160],
                        detail=msg.text,
                    )
                )

            def on_page_error(err) -> None:
                err_text = str(err)
                if (
                    is_external_protocol_url(target_page.url)
                    or is_external_protocol_error(err_text)
                    or should_ignore_console_error(err_text)
                ):
                    return
                console_errors.append(err_text)
                first_line = err_text.splitlines()[0].strip() if err_text.strip() else err_text.strip()
                track_task(
                    record_captured_error(
                        target_page,
                        kind="pageerror",
                        summary=first_line[:160],
                        detail=err_text,
                    )
                )

            async def handle_error_response(response) -> None:
                status_code = response.status
                req_method = response.request.method
                resp_url = response.url
                parsed_resp = urlparse(resp_url)
                short_path = parsed_resp.path or resp_url
                if parsed_resp.query:
                    short_path = f"{short_path}?{parsed_resp.query[:60]}"

                snippet = ""
                try:
                    raw_body = await response.text()
                    snippet = extract_response_snippet(raw_body)
                except Exception:
                    snippet = ""

                entry = f"{status_code} {req_method} {resp_url}"
                if status_code >= 500:
                    network_errors.append(entry)
                kind = "network_5xx" if status_code >= 500 else "network_4xx"
                summary = f"HTTP {status_code} {req_method} {short_path}"
                await record_captured_error(
                    target_page,
                    kind=kind,
                    summary=summary,
                    detail=entry,
                    status_code=status_code,
                    method=req_method,
                    endpoint_url=resp_url,
                    response_snippet=snippet,
                )

            def on_response(response) -> None:
                if is_external_protocol_url(response.url):
                    return
                if response.status >= 500:
                    if is_ignored_network_error(response.status, response.url):
                        return
                    track_task(handle_error_response(response))
                elif capture_4xx and 400 <= response.status < 500:
                    if should_ignore_4xx_response(response.status, response.url, auth_mode):
                        return
                    track_task(handle_error_response(response))

            def on_request_failed(request) -> None:
                if is_external_protocol_url(request.url):
                    return
                failure = request.failure or ""
                if "ERR_ABORTED" in failure or is_external_protocol_error(failure):
                    return
                parsed_req = urlparse(request.url)
                short_path = parsed_req.path or request.url
                entry = f"FAILED {request.method} {request.url} ({failure or 'network error'})"
                network_errors.append(entry)
                track_task(
                    record_captured_error(
                        target_page,
                        kind="request_failed",
                        summary=f"Network Failed {request.method} {short_path}",
                        detail=entry,
                        method=request.method,
                        endpoint_url=request.url,
                        response_snippet=failure,
                    )
                )

            def on_frame_navigated(frame) -> None:
                if frame != target_page.main_frame:
                    return
                frame_url = (frame.url or "").strip()
                if is_external_protocol_url(frame_url):
                    if target_page is not main_page:
                        track_task(safe_close_page(target_page))
                    return
                if not frame_url.startswith(("http://", "https://")):
                    return
                prev_url = last_navigated_url.get(page_id)
                if prev_url == frame_url:
                    return
                last_navigated_url[page_id] = frame_url
                emit_pending_step()
                if prev_url is not None and urlparse(prev_url).path != urlparse(frame_url).path:
                    nav_path = urlparse(frame_url).path or "/"
                    recorded_entries.append(
                        {
                            "event_type": "navigate",
                            "element_key": "",
                            "text": f"Navigasi ke {nav_path}",
                            "printed": True,
                        }
                    )
                    print(f"  [REC] {len(recorded_entries)}. Navigasi ke {nav_path}", flush=True)
                track_task(capture_screenshot(target_page))

            target_page.on("console", on_console)
            target_page.on("pageerror", on_page_error)
            target_page.on("response", on_response)
            target_page.on("requestfailed", on_request_failed)
            target_page.on("framenavigated", on_frame_navigated)
            target_page.on("close", check_session_done)

        async def handle_event(info: dict) -> None:
            for step_num, step_text in apply_recorded_event(recorded_entries, recorded_data, info):
                print(f"  [REC] {step_num}. {step_text}", flush=True)

        await context.expose_function("__recordQaEvent", handle_event)
        context.on("close", lambda _=None: session_done.set())

        page = await context.new_page()
        main_page = page
        attach_page(page)
        context.on("page", attach_page)

        print(f"Mulai merekam {tc_id} ({module} - {title}) di {url}", flush=True)
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        last_navigated_url[id(page)] = page.url
        await capture_screenshot(page)
        print("Lakukan aksi di browser. Tutup tab atau jendela browser untuk mengakhiri rekaman...", flush=True)

        try:
            await session_done.wait()
        except Exception:
            pass

        for remaining_page in list(context.pages):
            if not remaining_page.is_closed() and not is_external_protocol_url(remaining_page.url):
                await capture_screenshot(remaining_page)
                break

        if pending_tasks:
            await asyncio.gather(*pending_tasks, return_exceptions=True)

        emit_pending_step()

        try:
            await browser.close()
        except Exception:
            pass

    effective_status: TestStatus
    if status == "Auto":
        effective_status = "Fail" if captured_errors else "Pass"
    elif status in ("Pass", "Fail", "Blocked"):
        effective_status = status  # type: ignore[assignment]
    else:
        effective_status = "Pass"

    first_error_evidence = next((e.evidence for e in captured_errors if e.evidence), "")
    tc_evidence = (
        first_error_evidence
        if (effective_status == "Fail" and first_error_evidence)
        else evidence_rel
    )

    raw_steps = "\n".join(
        f"{idx}. {entry['text']}" for idx, entry in enumerate(recorded_entries, start=1)
    )
    clean_role = (role or "ADMIN").strip().upper()
    role_title = clean_role.title()
    clean_pre = (
        pre_condition.strip()
        if pre_condition.strip()
        else f"Sebagai {role_title}, browser membuka {url}" + (" dengan sesi tersimpan" if auth_mode == "authenticated" else "")
    )
    steps_text = (
        f"Pre Conditions:\n( {clean_pre} )\n\n"
        f"Step Conditions:\n( Masuk Sebagai {role_title} )\n{raw_steps}"
    )
    clean_expected = (
        expected.strip()
        if expected.strip()
        else f"1. {role_title} dapat menyelesaikan alur {title} sesuai ekspektasi :\n     1.i Tampilan disesuaikan dengan design figma\n     1.ii Tidak terjadi error jaringan maupun konsol"
    )
    if actual.strip():
        actual_text = actual.strip()
    elif effective_status == "Fail" and captured_errors:
        preview = "; ".join(e.summary for e in captured_errors[:3])
        more = f" (+{len(captured_errors) - 3} lainnya)" if len(captured_errors) > 3 else ""
        actual_text = f"Tertangkap {len(captured_errors)} error saat E2E: {preview}{more}"
    elif effective_status == "Pass":
        actual_text = "As Expected"
    else:
        actual_text = f"Terekam {len(recorded_entries)} langkah pengujian manual."
    eff_pic = (created_by or report.metadata.qa_pic or "QA Team").strip()
    eff_env = (env or report.metadata.env or "Staging").strip()
    eff_wave = (up_wave or report.metadata.release_wave or "Up 1 W 1").strip()
    clean_story = (user_story or "").strip() or f"{tc_id}- As a {role_title}, I want to {title}"
    clean_test_type = (test_type or "E2E").strip() or "E2E"
    bug_role_map = {
        "SUPER ADMIN": "Admin",
        "ADMIN": "Admin",
        "MASTER TRAINER": "MT",
        "TRAINER": "Trainer",
        "TRAINEE": "Trainee",
    }
    bug_user_role = bug_role_map.get(clean_role, "All User")

    tc = TestCaseItem(
        id=tc_id,
        module=module,
        test_type=clean_test_type,
        title=title,
        pre_condition=clean_pre,
        steps=steps_text,
        test_data="; ".join(f"{k}: {v}" for k, v in recorded_data.items()) if recorded_data else "N/A",
        expected=clean_expected,
        actual=actual_text,
        evidence=tc_evidence,
        status=effective_status,
        source="Manual",
        user_story=clean_story,
        role=clean_role,
        acceptance_criteria=title,
        steps_mobile=steps_text,
        status_lms="Passed" if effective_status == "Pass" else ("Failed" if effective_status == "Fail" else "Pending"),
        notes=notes.strip(),
        pic_test=eff_pic,
        attachment_passed=tc_evidence if effective_status == "Pass" else "",
    )

    reconciled_tcs = 0
    removed_bugs = 0
    saved_tc = tc

    if effective_status == "Pass":
        reconciled_tcs, removed_bugs, matched_tc = reconcile_passed_recording(report, tc)
        if matched_tc is not None:
            saved_tc = matched_tc
        else:
            report.test_cases.append(tc)
    else:
        report.test_cases.append(tc)

    captured_bugs = build_recorded_bugs(
        existing_bugs=report.bugs,
        module=module,
        tc_id=saved_tc.id,
        title=title,
        steps=steps_text,
        evidence=tc_evidence,
        auth_mode=auth_mode,
        console_errors=console_errors,
        network_errors=network_errors,
        status=effective_status,
        actual=actual_text,
        expected=clean_expected,
        user_role=bug_user_role,
        platform=platform,
        user_story=clean_story,
        priority=priority,
        assignee_dev=assignee_dev,
        up_wave=eff_wave,
        env=eff_env,
        finding_at=finding_at,
        created_by=eff_pic,
        notes=notes.strip(),
        captured_errors=captured_errors,
    )

    report.bugs.extend(captured_bugs)
    report.last_updated = datetime.now(timezone.utc).isoformat(timespec="seconds")
    output_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    reconcile_info = (
        f", reconciled_tcs={reconciled_tcs}, removed_bugs={removed_bugs}"
        if (reconciled_tcs or removed_bugs)
        else ""
    )
    err_ev_count = sum(1 for e in captured_errors if e.evidence)
    print(
        f"Rekaman {saved_tc.id} disimpan ke {output_path} "
        f"(status={saved_tc.status}, type={clean_test_type}, bugs={len(captured_bugs)}, "
        f"error_screenshots={err_ev_count}{reconcile_info}, evidence={tc_evidence})",
        flush=True,
    )
    return saved_tc


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Record interactive E2E browser steps into a TestCaseItem.")
    parser.add_argument("--record", required=True, metavar="URL", help="URL awal sesi rekaman.")
    parser.add_argument("--module", required=True, help="Nama modul test case.")
    parser.add_argument("--title", required=True, help="Judul test case.")
    parser.add_argument(
        "--status",
        choices=("Auto", "Pass", "Fail", "Blocked"),
        default="Auto",
        help="Status hasil eksekusi test case (default: Auto — otomatis Fail jika tertangkap error).",
    )
    parser.add_argument(
        "--test-type",
        choices=("E2E", "Positive", "Negative"),
        default="E2E",
        help="Tipe pengujian (default: E2E).",
    )
    parser.add_argument(
        "--capture-4xx",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Tangkap error HTTP 4xx beserta response body sebagai temuan bug (default: True).",
    )
    parser.add_argument("--actual", default="", help="Catatan hasil aktual test case.")
    parser.add_argument("--role", default="ADMIN", help="Role SIT/UAT (SUPER ADMIN, ADMIN, MASTER TRAINER, TRAINER, TRAINEE).")
    parser.add_argument("--user-story", default="", help="User Story ID & deskripsi (mis. CN-001- As a Trainer, I want to ...).")
    parser.add_argument("--pre-condition", default="", help="Pre Conditions sebelum menjalankan langkah pengujian.")
    parser.add_argument("--expected", default="", help="Expected Result pengujian.")
    parser.add_argument("--platform", default="LMS", help="Platform pengujian (LMS, Mobile Android, Mobile iOS, BE, All Platform).")
    parser.add_argument("--priority", default="High", help="Prioritas jika Fail (Low, Medium, High).")
    parser.add_argument("--assignee-dev", default="", help="Assignee developer (mis. FE Syahidul Akbar).")
    parser.add_argument("--up-wave", default="", help="Wave rilis (Up 1 W 1, Up 1 W 2, Up 2).")
    parser.add_argument("--env", default="", help="Environment (Local, Dev, Staging, Prod).")
    parser.add_argument("--finding-at", default="Internal QA", help="Fase temuan (Regresi, Showcase w 1, Internal QA, UAT, dll).")
    parser.add_argument("--created-by", default="", help="Nama QA pelapor / PIC Test.")
    parser.add_argument("--notes", default="", help="Catatan tambahan pengujian.")
    parser.add_argument("--session", default=str(SESSION_PATH), help="Path file session.json.")
    parser.add_argument(
        "--session-storage",
        default=str(SESSION_STORAGE_PATH),
        help="Path file session_storage.json.",
    )
    parser.add_argument("--output", default=str(RAW_FINDINGS_PATH), help="Path file raw_findings.json.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    asyncio.run(
        run_record(
            url=args.record,
            module=args.module,
            title=args.title,
            status=args.status,
            actual=args.actual,
            role=args.role,
            user_story=args.user_story,
            pre_condition=args.pre_condition,
            expected=args.expected,
            platform=args.platform,
            priority=args.priority,
            assignee_dev=args.assignee_dev,
            up_wave=args.up_wave,
            env=args.env,
            finding_at=args.finding_at,
            created_by=args.created_by,
            notes=args.notes,
            test_type=args.test_type,
            capture_4xx=args.capture_4xx,
            session_path=Path(args.session),
            session_storage_path=Path(args.session_storage),
            output_path=Path(args.output),
        )
    )


if __name__ == "__main__":
    main()
