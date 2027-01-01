import argparse
import asyncio
from collections import deque
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urldefrag, urljoin, urlparse

from playwright.async_api import async_playwright

from src.models import AuthMode, BugItem, PageFinding, ReconReport, TestCaseItem

OUTPUT_DIR = Path("output")
CHROME_AUTH_PROFILE_DIR = OUTPUT_DIR / "chrome_auth_profile"
SESSION_PATH = OUTPUT_DIR / "session.json"
SESSION_STORAGE_PATH = OUTPUT_DIR / "session_storage.json"
SESSION_META_PATH = OUTPUT_DIR / "session_meta.json"
RAW_FINDINGS_PATH = OUTPUT_DIR / "raw_findings.json"
EVIDENCE_DIR = OUTPUT_DIR / "evidence"
MAX_PAGES = 15
MAX_SAMPLES_PER_PREFIX = 3
AUTH_FLOW_EXCLUDED_PATTERNS = (
    "/login",
    "accounts.google.com",
)
BLOCKED_URL_SEGMENTS = frozenset({
    "logout",
    "keluar",
    "signout",
    "delete",
    "hapus",
})
SKIP_KEYWORDS = (
    "/auth",
    "/login",
    "/logout",
    "accounts.google.com",
    "logout",
    "log-out",
    "log_out",
    "signout",
    "sign-out",
    "sign_out",
    "delete",
    "remove",
    "destroy",
    "deactivate",
    "revoke",
)
IGNORED_CONSOLE_SUBSTRINGS = (
    "failed to load resource: the server responded with a status of 401",
)
URL_QUERY_PATTERN = re.compile(r"(https?://[^\s'\"<>()\[\]{}?#]+)\?[^\s'\"<>()\[\]{}]*")
DEFAULT_PENDING_ACTUAL = "Menunggu eksekusi pengujian"
MODULE_ACRONYMS = frozenset({"faq", "api", "sql", "php", "ui", "ux", "id"})
HTTP_STATUS_PATTERN = re.compile(r"status of (\d{3})", re.IGNORECASE)


def format_module_name(url_or_path: str) -> str:
    raw = (url_or_path or "").strip()
    if not raw:
        return "Beranda"
    path = urlparse(raw).path if "://" in raw else raw.split("?", 1)[0].split("#", 1)[0]
    segments = [seg for seg in unquote(path).strip("/").split("/") if seg]
    if not segments:
        return "Beranda"

    formatted_segments: list[str] = []
    for segment in segments:
        words = [w for w in re.split(r"[-_\s]+", segment.strip()) if w]
        if not words:
            continue
        formatted_words = [
            w.upper() if w.lower() in MODULE_ACRONYMS else w.capitalize()
            for w in words
        ]
        formatted_segments.append(" ".join(formatted_words))

    return " - ".join(formatted_segments) if formatted_segments else "Beranda"


def strip_url_query(url: str) -> str:
    return url.split("?", 1)[0].split("#", 1)[0]


def normalize_error_urls(text: str) -> str:
    return URL_QUERY_PATTERN.sub(r"\1", text)


def normalize_network_error(entry: str) -> str:
    parts = entry.split(" ", 2)
    if len(parts) == 3 and parts[0].isdigit():
        return f"{parts[0]} {parts[1]} {strip_url_query(parts[2])}"
    return normalize_error_urls(entry)


def translate_network_error(raw_error: str) -> tuple[str, str]:
    normalized = normalize_network_error(raw_error)
    parts = normalized.split(" ", 2)
    if len(parts) == 3 and parts[0].isdigit():
        status_code = int(parts[0])
        clean_url = parts[2]
        parsed = urlparse(clean_url)
        host_path = f"{parsed.netloc}{parsed.path.rstrip('/')}" or clean_url
        lowered_url = clean_url.lower()
        lowered_path = parsed.path.lower()

        if "avatar" in lowered_url or any(
            lowered_path.endswith(ext)
            for ext in (".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif", ".ico")
        ):
            resource_label = "gambar/aset"
        elif "/api/" in lowered_path or lowered_path.endswith("/api"):
            resource_label = "layanan API"
        else:
            resource_label = "sumber daya"

        if status_code == 404:
            title = f"Gagal memuat {resource_label} karena tidak ditemukan (HTTP 404) pada {host_path}"
        elif status_code == 403:
            title = f"Akses ke {resource_label} ditolak (HTTP 403) pada {host_path}"
        elif status_code == 401:
            title = f"Permintaan ke {resource_label} memerlukan autentikasi (HTTP 401) pada {host_path}"
        elif status_code == 429:
            title = f"Permintaan ke {resource_label} dibatasi karena terlalu banyak akses (HTTP 429) pada {host_path}"
        elif status_code >= 500:
            title = f"Terjadi gangguan server (HTTP {status_code}) saat mengakses {resource_label} pada {host_path}"
        else:
            title = f"Gagal memuat {resource_label} (HTTP {status_code}) pada {host_path}"

        return f"network:{status_code}:{host_path.lower()}", title

    short_msg = normalized if len(normalized) <= 100 else f"{normalized[:97]}..."
    return f"network:{normalized.lower()}", f"Gagal memuat sumber daya jaringan: {short_msg}"


def translate_console_error(raw_error: str) -> tuple[str, str]:
    normalized = normalize_error_urls(raw_error)
    lowered = normalized.lower()

    if "cors" in lowered or "private network" in lowered or "address space" in lowered:
        if "fetch" in lowered or "xmlhttprequest" in lowered:
            return (
                "console:cors_api",
                "Gagal mengambil data API karena diblokir kebijakan CORS atau akses jaringan lokal",
            )
        return (
            "console:cors_asset",
            "Gagal memuat gambar avatar/aset karena diblokir kebijakan CORS atau akses jaringan lokal",
        )

    if "net::err_failed" in lowered:
        return "console:net_err_failed", "Gagal memuat sumber daya eksternal halaman"

    if "net::err_timed_out" in lowered:
        return "console:net_err_timed_out", "Gagal memuat sumber daya eksternal karena waktu tunggu habis"

    if "net::err_name_not_resolved" in lowered or "net::err_connection_refused" in lowered:
        return "console:net_err_connection", "Gagal terhubung ke server sumber daya eksternal"

    if "net::err_cert_" in lowered or "net::err_ssl_" in lowered:
        return "console:net_err_ssl", "Gagal memuat sumber daya karena masalah sertifikat keamanan SSL/TLS"

    if "net::err_blocked_by_client" in lowered:
        return "console:net_err_blocked", "Sumber daya halaman diblokir oleh kebijakan browser"

    if "net::err_" in lowered:
        return "console:net_err_generic", "Gagal memuat sumber daya eksternal halaman"

    status_match = HTTP_STATUS_PATTERN.search(normalized)
    if "failed to load resource" in lowered and status_match:
        status_code = int(status_match.group(1))
        if status_code == 404:
            return "console:http_404", "Sumber daya halaman tidak ditemukan (HTTP 404)"
        if status_code == 403:
            return "console:http_403", "Akses ke sumber daya halaman ditolak (HTTP 403)"
        if status_code >= 500:
            return (
                f"console:http_{status_code}",
                f"Terjadi gangguan server saat memuat sumber daya (HTTP {status_code})",
            )
        return f"console:http_{status_code}", f"Gagal memuat sumber daya halaman (HTTP {status_code})"

    if "content security policy" in lowered or "violates the following content security policy" in lowered:
        return "console:csp", "Sumber daya atau skrip diblokir oleh kebijakan keamanan konten (CSP)"

    if "mixed content" in lowered:
        return "console:mixed_content", "Konten tidak aman (HTTP) diblokir pada halaman HTTPS"

    if "chunkloaderror" in lowered or "loading chunk" in lowered:
        return "console:chunk_load", "Gagal memuat modul skrip halaman"

    if "hydration" in lowered:
        return "console:hydration", "Ketidaksesuaian tampilan saat halaman dirender"

    if "typeerror" in lowered:
        return "console:typeerror", "Terjadi kesalahan JavaScript (TypeError) saat memproses halaman"

    if "referenceerror" in lowered:
        return "console:referenceerror", "Terjadi kesalahan JavaScript (ReferenceError) pada skrip halaman"

    if "syntaxerror" in lowered:
        return "console:syntaxerror", "Terjadi kesalahan sintaks JavaScript pada halaman"

    first_line = normalized.splitlines()[0].strip() if normalized.strip() else normalized.strip()
    short_msg = first_line if len(first_line) <= 100 else f"{first_line[:97]}..."
    return f"console:{first_line.lower()}", f"Terjadi kesalahan konsol pada halaman: {short_msg}"


def is_ignored_console_error(text: str) -> bool:
    lowered = text.lower()
    return any(pattern in lowered for pattern in IGNORED_CONSOLE_SUBSTRINGS)


def is_ignored_network_error(status: int, url: str) -> bool:
    path = urlparse(url).path.rstrip("/").lower()
    return status == 401 and path.endswith("/api/session")


def is_ignored_network_entry(entry: str) -> bool:
    parts = entry.split(" ", 2)
    if len(parts) < 3 or not parts[0].isdigit():
        return False
    return is_ignored_network_error(int(parts[0]), parts[2])


def normalize_url(url: str) -> str:
    clean, _ = urldefrag(url.strip())
    parsed = urlparse(clean)
    path = parsed.path.rstrip("/") or "/"
    normalized = f"{parsed.scheme}://{parsed.netloc}{path}"
    if parsed.query:
        normalized = f"{normalized}?{parsed.query}"
    return normalized


def is_auth_flow_url(url: str) -> bool:
    lowered = (url or "").strip().lower()
    if not lowered or lowered.startswith("about:"):
        return True
    return any(pattern in lowered for pattern in AUTH_FLOW_EXCLUDED_PATTERNS)


def has_authenticated_session(
    storage_state: dict | None,
    session_storage: dict[str, str] | None,
) -> bool:
    if storage_state is None:
        return False
    cookies = storage_state.get("cookies") or []
    origins = storage_state.get("origins") or []
    has_local_storage = any(
        bool(origin.get("localStorage")) for origin in origins if isinstance(origin, dict)
    )
    return bool(cookies or has_local_storage or session_storage)


def has_blocked_url_segment(path: str) -> bool:
    for segment in unquote(path).strip("/").split("/"):
        lowered_segment = segment.strip().lower()
        if not lowered_segment:
            continue
        if lowered_segment in BLOCKED_URL_SEGMENTS:
            return True
        tokens = re.split(r"[-_]+", lowered_segment)
        if any(token in BLOCKED_URL_SEGMENTS for token in tokens):
            return True
    return False


NAMESPACE_PREFIXES = frozenset({
    "admin",
    "app",
    "dashboard",
    "panel",
    "portal",
    "console",
    "manage",
    "backoffice",
})
DYNAMIC_ID_SEGMENT_PATTERN = re.compile(
    r"^(?:\d+|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{16,})$",
    re.IGNORECASE,
)


def get_nested_path_prefix(url: str) -> str | None:
    path = urlparse(url).path
    segments = [seg.strip().lower() for seg in unquote(path).strip("/").split("/") if seg.strip()]
    if len(segments) < 2:
        return None
    if (
        len(segments) == 2
        and segments[0] in NAMESPACE_PREFIXES
        and not DYNAMIC_ID_SEGMENT_PATTERN.match(segments[1])
    ):
        return None
    return "/" + "/".join(segments[:-1])


def should_skip_url(url: str, base_netloc: str) -> bool:
    lowered = url.lower()
    if any(keyword in lowered for keyword in SKIP_KEYWORDS):
        return True
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return True
    if parsed.netloc != base_netloc:
        return True
    return has_blocked_url_segment(parsed.path)


async def _capture_session_storage(page) -> dict[str, str] | None:
    try:
        data = await page.evaluate(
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
        return None


def load_session_storage(session_storage_path: Path) -> dict[str, str]:
    if not session_storage_path.exists():
        return {}
    try:
        data = json.loads(session_storage_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
    except Exception:
        pass
    return {}


def load_session_meta(session_meta_path: Path = SESSION_META_PATH) -> dict[str, str]:
    if not session_meta_path.exists():
        return {}
    try:
        data = json.loads(session_meta_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
    except Exception:
        pass
    return {}


def resolve_recon_start_url(
    start_url: str,
    auth_mode: AuthMode,
    session_meta_path: Path = SESSION_META_PATH,
) -> tuple[str, str | None]:
    normalized = normalize_url(start_url)
    if auth_mode != "authenticated" or not is_auth_flow_url(normalized):
        return normalized, None

    base_netloc = urlparse(normalized).netloc
    meta = load_session_meta(session_meta_path)
    post_auth_url = (meta.get("post_auth_url") or "").strip()
    if post_auth_url and not is_auth_flow_url(post_auth_url):
        post_norm = normalize_url(post_auth_url)
        if urlparse(post_norm).netloc == base_netloc:
            return post_norm, f"Mengalihkan start URL login ke halaman pasca-login tersimpan: {post_norm}"

    parsed = urlparse(normalized)
    segments = [seg for seg in parsed.path.strip("/").split("/") if seg]
    if segments and segments[-1].lower() in ("login", "signin", "sign-in", "auth"):
        fallback_path = "/" + "/".join(segments[:-1]) if len(segments) > 1 else "/"
        fallback_url = normalize_url(f"{parsed.scheme}://{parsed.netloc}{fallback_path}")
        if not is_auth_flow_url(fallback_url):
            return fallback_url, f"Start URL adalah halaman login; mengalihkan Recon terautentikasi ke: {fallback_url}"

    return normalized, None


def build_session_storage_init_script(storage_data: dict[str, str]) -> str:
    payload = json.dumps(storage_data)
    return (
        "(() => {\n"
        f"    const items = {payload};\n"
        "    try {\n"
        "        for (const [key, value] of Object.entries(items)) {\n"
        "            window.sessionStorage.setItem(key, String(value));\n"
        "        }\n"
        "    } catch (_) {}\n"
        "})();"
    )


async def run_auth(
    url: str,
    session_path: Path = SESSION_PATH,
    session_storage_path: Path = SESSION_STORAGE_PATH,
    profile_dir: Path = CHROME_AUTH_PROFILE_DIR,
) -> bool:
    session_path.parent.mkdir(parents=True, exist_ok=True)
    session_storage_path.parent.mkdir(parents=True, exist_ok=True)
    profile_dir.mkdir(parents=True, exist_ok=True)

    latest_storage_state: dict | None = None
    latest_session_storage: dict[str, str] | None = None
    latest_post_auth_url: str = ""
    authenticated_snapshot_captured = False
    snapshot_lock = asyncio.Lock()
    pending_tasks: set[asyncio.Task] = set()
    all_pages_closed = asyncio.Event()

    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            channel="chrome",
            headless=False,
            args=["--disable-blink-features=AutomationControlled"],
        )

        async def capture_snapshot(target_page) -> None:
            nonlocal latest_storage_state, latest_session_storage, latest_post_auth_url, authenticated_snapshot_captured
            try:
                if target_page.is_closed():
                    return
                if is_auth_flow_url(target_page.url):
                    return
                async with snapshot_lock:
                    if target_page.is_closed():
                        return
                    current_page_url = target_page.url
                    storage_state = await context.storage_state()
                    session_storage = await _capture_session_storage(target_page)
                    if storage_state is not None:
                        latest_storage_state = storage_state
                    if session_storage is not None:
                        latest_session_storage = session_storage
                    if has_authenticated_session(latest_storage_state, latest_session_storage):
                        authenticated_snapshot_captured = True
                        if current_page_url and not is_auth_flow_url(current_page_url):
                            latest_post_auth_url = normalize_url(current_page_url)
            except Exception:
                pass

        def check_all_closed(_=None) -> None:
            if not any(not p.is_closed() for p in context.pages):
                all_pages_closed.set()

        def on_context_close(_=None) -> None:
            all_pages_closed.set()

        attached_pages: set[int] = set()

        def attach_page(target_page) -> None:
            page_id = id(target_page)
            if page_id in attached_pages:
                return
            attached_pages.add(page_id)

            def on_load(_=None) -> None:
                task = asyncio.create_task(capture_snapshot(target_page))
                pending_tasks.add(task)
                task.add_done_callback(pending_tasks.discard)

            def on_frame_navigated(frame) -> None:
                if frame == target_page.main_frame:
                    on_load()

            target_page.on("load", on_load)
            target_page.on("framenavigated", on_frame_navigated)
            target_page.on("close", check_all_closed)

        context.on("close", on_context_close)
        for existing_page in context.pages:
            attach_page(existing_page)
        context.on("page", attach_page)

        page = context.pages[0] if context.pages else await context.new_page()
        attach_page(page)
        print(f"Membuka Chrome untuk login manual: {url}", flush=True)
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        except Exception:
            pass
        print("Silakan selesaikan login manual, lalu tutup seluruh tab atau jendela browser...", flush=True)

        check_all_closed()
        await all_pages_closed.wait()

        if pending_tasks:
            await asyncio.gather(*pending_tasks, return_exceptions=True)

        try:
            await context.close()
        except Exception:
            pass

    if not authenticated_snapshot_captured or not has_authenticated_session(
        latest_storage_state, latest_session_storage
    ):
        print(
            "Snapshot sesi terautentikasi tidak ditemukan sebelum browser ditutup. File sesi lama tidak ditimpa.",
            flush=True,
        )
        return False

    session_path.write_text(json.dumps(latest_storage_state, indent=2), encoding="utf-8")
    print(f"Sesi berhasil disimpan ke: {session_path}", flush=True)

    session_storage_path.write_text(
        json.dumps(latest_session_storage or {}, indent=2),
        encoding="utf-8",
    )
    print(f"sessionStorage disimpan ke: {session_storage_path}", flush=True)

    if latest_post_auth_url:
        meta_path = session_path.parent / SESSION_META_PATH.name
        meta_path.write_text(
            json.dumps(
                {
                    "post_auth_url": latest_post_auth_url,
                    "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"URL pasca-login dicatat: {latest_post_auth_url}", flush=True)
    return True


async def extract_forms(page) -> list[dict]:
    return await page.evaluate(
        """() => {
            return Array.from(document.querySelectorAll('form')).map((form, idx) => {
                const fields = Array.from(
                    form.querySelectorAll('input, select, textarea, button')
                ).map((el) => {
                    const labelEl = el.id ? document.querySelector(`label[for="${CSS.escape(el.id)}"]`) : el.closest('label');
                    return {
                        tag: el.tagName.toLowerCase(),
                        type: el.getAttribute('type') || '',
                        name: el.getAttribute('name') || '',
                        id: el.id || '',
                        required: el.hasAttribute('required'),
                        maxlength: el.getAttribute('maxlength') || '',
                        minlength: el.getAttribute('minlength') || '',
                        min: el.getAttribute('min') || '',
                        max: el.getAttribute('max') || '',
                        pattern: el.getAttribute('pattern') || '',
                        placeholder: el.getAttribute('placeholder') || '',
                        label: labelEl ? labelEl.innerText.trim() : '',
                    };
                });
                return {
                    index: idx,
                    id: form.id || '',
                    name: form.getAttribute('name') || '',
                    action: form.getAttribute('action') || '',
                    method: (form.getAttribute('method') || 'GET').toUpperCase(),
                    fields,
                };
            });
        }"""
    )


async def extract_links(page, current_url: str, base_netloc: str) -> list[str]:
    raw_hrefs = await page.evaluate(
        """() => Array.from(document.querySelectorAll('a[href]')).map(a => a.getAttribute('href') || '')"""
    )
    links: list[str] = []
    for href in raw_hrefs:
        joined = urljoin(current_url, href.strip())
        if not should_skip_url(joined, base_netloc):
            links.append(normalize_url(joined))
    return links


def build_recon_bugs(pages: list[PageFinding], start_index: int = 1) -> list[BugItem]:
    grouped: dict[tuple[AuthMode, str], dict] = {}

    def record_bug(
        dedup_key: str,
        title: str,
        module: str,
        severity: str,
        priority: str,
        category: str,
        expected: str,
        detail: str,
        url: str,
        evidence: str,
        auth_mode: AuthMode,
    ) -> None:
        key = (auth_mode, dedup_key)
        if key not in grouped:
            grouped[key] = {
                "title": title,
                "modules": [module],
                "severity": severity,
                "priority": priority,
                "category": category,
                "expected": expected,
                "raw_logs": [detail],
                "urls": [url],
                "evidence": evidence if evidence != "N/A" else "",
                "auth_mode": auth_mode,
            }
            return

        entry = grouped[key]
        if url not in entry["urls"]:
            entry["urls"].append(url)
        if module not in entry["modules"]:
            entry["modules"].append(module)
        if detail not in entry["raw_logs"]:
            entry["raw_logs"].append(detail)
        if not entry["evidence"] and evidence != "N/A":
            entry["evidence"] = evidence

    for page_finding in pages:
        module_name = format_module_name(page_finding.url)
        evidence_ref = page_finding.screenshot or "N/A"

        if page_finding.mobile_overflow:
            record_bug(
                dedup_key="mobile_overflow",
                title="Tampilan halaman melebar melebihi layar mobile (375x812)",
                module=module_name,
                severity="Medium",
                priority="P2 - Medium",
                category="mobile_overflow",
                expected="Konten halaman menyesuaikan lebar layar 375px tanpa perlu digulir ke samping.",
                detail="Log teknis: document.documentElement.scrollWidth > window.innerWidth pada viewport 375x812.",
                url=page_finding.url,
                evidence=evidence_ref,
                auth_mode=page_finding.auth_mode,
            )

        for err in page_finding.network_errors:
            if is_ignored_network_entry(err):
                continue
            dedup_key, human_title = translate_network_error(err)
            record_bug(
                dedup_key=dedup_key,
                title=human_title,
                module=module_name,
                severity="High",
                priority="P1 - High",
                category="network",
                expected="Seluruh permintaan jaringan berhasil dimuat dengan status HTTP < 400.",
                detail=f"Log teknis: {err}",
                url=page_finding.url,
                evidence=evidence_ref,
                auth_mode=page_finding.auth_mode,
            )

        for err in page_finding.console_errors:
            if is_ignored_console_error(err):
                continue
            dedup_key, human_title = translate_console_error(err)
            record_bug(
                dedup_key=dedup_key,
                title=human_title,
                module=module_name,
                severity="Medium",
                priority="P2 - Medium",
                category="console",
                expected="Tidak ada kesalahan konsol atau pemblokiran aset saat halaman dimuat.",
                detail=f"Log teknis: {err}",
                url=page_finding.url,
                evidence=evidence_ref,
                auth_mode=page_finding.auth_mode,
            )

    bugs: list[BugItem] = []
    for bug_idx, entry in enumerate(grouped.values(), start=start_index):
        urls: list[str] = entry["urls"]
        modules: list[str] = entry["modules"]
        raw_logs: list[str] = entry["raw_logs"]
        module_label = modules[0] if len(modules) == 1 else "Beberapa Halaman"

        if len(raw_logs) <= 3:
            detail_text = "\n".join(raw_logs)
        else:
            detail_text = "\n".join(raw_logs[:3]) + f"\n(+{len(raw_logs) - 3} variasi log teknis serupa)"

        if len(urls) == 1:
            open_step = f"1. Buka {urls[0]}"
            actual_text = detail_text
        else:
            url_lines = "\n".join(f"- {u}" for u in urls)
            open_step = f"1. Buka halaman terdampak:\n{url_lines}"
            actual_text = f"{detail_text}\n(Terjadi pada {len(urls)} halaman)"

        if entry["category"] == "mobile_overflow":
            steps = (
                f"{open_step}\n"
                "2. Ubah ukuran layar browser ke mode mobile (375x812)\n"
                "3. Periksa apakah konten melebar melebihi batas layar"
            )
        elif entry["category"] == "network":
            steps = (
                f"{open_step}\n"
                "2. Buka DevTools tab Network lalu muat ulang halaman\n"
                "3. Periksa permintaan jaringan yang gagal dimuat"
            )
        else:
            steps = (
                f"{open_step}\n"
                "2. Buka DevTools tab Console lalu muat ulang halaman\n"
                "3. Periksa pesan kesalahan yang muncul"
            )

        now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        bugs.append(
            BugItem(
                id=f"BUG-{bug_idx:03d}",
                module=module_label,
                title=entry["title"],
                severity=entry["severity"],
                priority=entry["priority"],
                steps=steps,
                expected=entry["expected"],
                actual=actual_text,
                evidence=entry["evidence"] or "N/A",
                source="Recon",
                auth_mode=entry["auth_mode"],
                user_role="Admin" if entry["auth_mode"] == "authenticated" else "All User",
                platform="LMS",
                bug_status="New",
                finding_at="Internal QA",
                created_at=now_ts,
            )
        )

    return bugs


def _clean_field_name(field: dict) -> str:
    for key in ("label", "name", "id", "placeholder"):
        raw = str(field.get(key) or "").strip()
        if raw:
            cleaned = " ".join(raw.split()).rstrip("*").strip()
            if cleaned:
                return cleaned
    return str(field.get("type") or field.get("tag") or "field")


def build_draft_test_cases(pages: list[PageFinding], start_index: int = 1) -> list[TestCaseItem]:
    drafts: list[TestCaseItem] = []
    tc_idx = start_index

    def add_draft(
        module: str,
        test_type: str,
        title: str,
        pre_condition: str,
        steps: str,
        test_data: str,
        expected: str,
    ) -> None:
        nonlocal tc_idx
        drafts.append(
            TestCaseItem(
                id=f"TC-{tc_idx:03d}",
                module=module,
                test_type=test_type,
                title=title,
                pre_condition=pre_condition,
                steps=steps,
                test_data=test_data,
                expected=expected,
                actual=DEFAULT_PENDING_ACTUAL,
                status="Pending",
                source="Recon",
            )
        )
        tc_idx += 1

    for page_finding in pages:
        module_name = format_module_name(page_finding.url)
        page_label = (page_finding.title or "").split("|")[0].strip() or module_name

        add_draft(
            module=module_name,
            test_type="Positive",
            title=f"Navigasi dan pemuatan halaman {page_label}",
            pre_condition="Browser terbuka dan aplikasi dapat diakses.",
            steps=(
                f"1. Akses URL {page_finding.url}\n"
                "2. Tunggu hingga seluruh konten halaman selesai dimuat\n"
                "3. Periksa judul halaman, navigasi, serta tampilan desktop dan mobile"
            ),
            test_data=f"URL: {page_finding.url}",
            expected="Halaman terbuka normal tanpa error console/jaringan dan tampilan responsif.",
        )

        for form in page_finding.forms:
            fields = form.get("fields") or []
            interactive = [
                f
                for f in fields
                if f.get("tag") != "button"
                and str(f.get("type") or "").lower() not in ("submit", "button", "reset", "hidden")
            ]
            form_tag = form.get("name") or form.get("id") or f"Form #{form.get('index', 0) + 1}"
            field_names = list(dict.fromkeys(_clean_field_name(f) for f in interactive))
            required_names = list(
                dict.fromkeys(_clean_field_name(f) for f in interactive if f.get("required"))
            )

            add_draft(
                module=module_name,
                test_type="Positive",
                title=f"Pengisian dan pengiriman {form_tag} pada halaman {page_label}",
                pre_condition=f"Pengguna berada di halaman {page_finding.url}.",
                steps=(
                    f"1. Buka {page_finding.url}\n"
                    f"2. Isi seluruh field pada {form_tag} dengan data valid\n"
                    "3. Klik tombol submit"
                ),
                test_data=f"Field: {', '.join(field_names[:8])}" if field_names else "Data input valid",
                expected="Form berhasil dikirim dan sistem menampilkan konfirmasi yang sesuai.",
            )

            has_email_or_pattern = any(
                str(f.get("type") or "").lower() == "email" or f.get("pattern")
                for f in interactive
            )
            if required_names or has_email_or_pattern:
                add_draft(
                    module=module_name,
                    test_type="Negative",
                    title=f"Validasi input wajib dan format pada {form_tag} di halaman {page_label}",
                    pre_condition=f"Pengguna berada di halaman {page_finding.url} dengan form kosong.",
                    steps=(
                        f"1. Buka {page_finding.url}\n"
                        "2. Biarkan field wajib kosong atau isi dengan format tidak valid\n"
                        "3. Klik tombol submit"
                    ),
                    test_data=(
                        f"Field wajib: {', '.join(required_names[:8])}"
                        if required_names
                        else "Input kosong / format tidak valid"
                    ),
                    expected="Sistem menolak pengiriman dan menampilkan pesan validasi pada field terkait.",
                )

            constraints: list[str] = []
            for f in interactive:
                limits = []
                for attr in ("minlength", "maxlength", "min", "max"):
                    val = str(f.get(attr) or "").strip()
                    if val:
                        limits.append(f"{attr}={val}")
                if limits:
                    constraints.append(f"{_clean_field_name(f)} ({', '.join(limits)})")

            if constraints:
                add_draft(
                    module=module_name,
                    test_type="BVA",
                    title=f"Uji batas input (BVA) pada {form_tag} di halaman {page_label}",
                    pre_condition=f"Pengguna berada di halaman {page_finding.url}.",
                    steps=(
                        f"1. Buka {page_finding.url}\n"
                        "2. Isi field dengan nilai tepat di batas dan melebihi batas\n"
                        "3. Periksa perilaku input dan validasi saat submit"
                    ),
                    test_data="; ".join(constraints[:5]),
                    expected="Input dalam batas diterima, sedangkan input melebihi batas ditolak atau dibatasi.",
                )

    return drafts


def _next_id_number(ids: list[str]) -> int:
    max_num = 0
    for item_id in ids:
        match = re.search(r"(\d+)$", item_id)
        if match:
            max_num = max(max_num, int(match.group(1)))
    return max_num + 1


def merge_recon_report(
    existing: ReconReport | None,
    start_url: str,
    auth_mode: AuthMode,
    findings: list[PageFinding],
) -> ReconReport:
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if existing is None:
        return ReconReport(
            target_url=start_url,
            last_updated=timestamp,
            pages=findings,
            test_cases=build_draft_test_cases(findings),
            bugs=build_recon_bugs(findings),
        )

    preserved_pages = [p for p in existing.pages if p.auth_mode != auth_mode]
    merged_pages = preserved_pages + findings

    preserved_bugs = [
        b for b in existing.bugs if b.source != "Recon" or b.auth_mode != auth_mode
    ]
    next_bug_idx = _next_id_number([b.id for b in preserved_bugs])
    new_recon_bugs = build_recon_bugs(findings, start_index=next_bug_idx)
    merged_bugs = preserved_bugs + new_recon_bugs

    preserved_non_recon_tcs = [
        tc for tc in existing.test_cases if tc.source != "Recon"
    ]
    existing_recon_tcs = [tc for tc in existing.test_cases if tc.source == "Recon"]
    seen_recon_keys = {
        (tc.module, tc.test_type, tc.title) for tc in existing_recon_tcs
    }
    merged_test_cases = preserved_non_recon_tcs + existing_recon_tcs
    next_tc_idx = _next_id_number([tc.id for tc in merged_test_cases])

    for draft in build_draft_test_cases(findings, start_index=next_tc_idx):
        key = (draft.module, draft.test_type, draft.title)
        if key not in seen_recon_keys:
            draft.id = f"TC-{next_tc_idx:03d}"
            next_tc_idx += 1
            seen_recon_keys.add(key)
            merged_test_cases.append(draft)

    return ReconReport(
        target_url=existing.target_url or start_url,
        last_updated=timestamp,
        metadata=existing.metadata,
        pages=merged_pages,
        test_cases=merged_test_cases,
        bugs=merged_bugs,
        general_formulas=existing.general_formulas,
        formula_checks=existing.formula_checks,
        log_activities=existing.log_activities,
        missed_requirements=existing.missed_requirements,
        performance=existing.performance,
    )


async def run_scan(
    start_url: str,
    max_depth: int = 2,
    session_path: Path = SESSION_PATH,
    session_storage_path: Path = SESSION_STORAGE_PATH,
    output_path: Path = RAW_FINDINGS_PATH,
    evidence_dir: Path = EVIDENCE_DIR,
) -> ReconReport:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    session_storage_data = load_session_storage(session_storage_path)
    auth_mode: AuthMode = (
        "authenticated" if (session_path.exists() or bool(session_storage_data)) else "guest"
    )

    meta_path = session_path.parent / SESSION_META_PATH.name
    normalized_start, redirect_note = resolve_recon_start_url(
        start_url, auth_mode, session_meta_path=meta_path
    )
    if redirect_note:
        print(redirect_note, flush=True)
    base_netloc = urlparse(normalized_start).netloc
    visited: set[str] = set()
    queued: set[str] = {normalized_start}
    prefix_counts: dict[str, int] = {}
    start_prefix = get_nested_path_prefix(normalized_start)
    if start_prefix is not None:
        prefix_counts[start_prefix] = 1
    queue: deque[tuple[str, int]] = deque([(normalized_start, 0)])
    findings: list[PageFinding] = []

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        context_kwargs: dict = {"viewport": {"width": 1280, "height": 800}}
        if session_path.exists():
            context_kwargs["storage_state"] = str(session_path)
            print(f"Memuat sesi dari {session_path}", flush=True)

        context = await browser.new_context(**context_kwargs)
        if session_storage_data:
            await context.add_init_script(
                build_session_storage_init_script(session_storage_data)
            )
            print(f"Menyuntikkan sessionStorage dari {session_storage_path}", flush=True)

        page = await context.new_page()

        while queue and len(findings) < MAX_PAGES:
            current_url, depth = queue.popleft()
            if current_url in visited:
                continue
            visited.add(current_url)

            console_errors: list[str] = []
            network_errors: list[str] = []

            def on_console(msg) -> None:
                if msg.type == "error" and not is_ignored_console_error(msg.text):
                    console_errors.append(msg.text)

            def on_page_error(err) -> None:
                err_text = str(err)
                if not is_ignored_console_error(err_text):
                    console_errors.append(err_text)

            def on_response(response) -> None:
                if response.status >= 400 and not is_ignored_network_error(response.status, response.url):
                    network_errors.append(f"{response.status} {response.request.method} {response.url}")

            page.on("console", on_console)
            page.on("pageerror", on_page_error)
            page.on("response", on_response)

            try:
                print(
                    f"[{len(findings) + 1}/{MAX_PAGES}] Memindai ({auth_mode}, depth={depth}): {current_url}",
                    flush=True,
                )
                await page.set_viewport_size({"width": 1280, "height": 800})
                try:
                    await page.goto(current_url, wait_until="networkidle", timeout=25000)
                except Exception:
                    await page.goto(current_url, wait_until="domcontentloaded", timeout=25000)

                title = await page.title()
                forms = await extract_forms(page)

                if depth < max_depth:
                    discovered = await extract_links(page, page.url, base_netloc)
                    for link in discovered:
                        if link in visited or link in queued:
                            continue
                        prefix = get_nested_path_prefix(link)
                        if prefix is not None and prefix_counts.get(prefix, 0) >= MAX_SAMPLES_PER_PREFIX:
                            continue
                        if prefix is not None:
                            prefix_counts[prefix] = prefix_counts.get(prefix, 0) + 1
                        queued.add(link)
                        queue.append((link, depth + 1))

                await page.set_viewport_size({"width": 375, "height": 812})
                await page.wait_for_timeout(300)
                mobile_overflow = bool(
                    await page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
                )

                screenshot_rel = ""
                if mobile_overflow or console_errors or network_errors:
                    shot_name = f"recon_{auth_mode}_{len(findings) + 1:02d}.png"
                    shot_path = evidence_dir / shot_name
                    await page.screenshot(path=str(shot_path), full_page=True)
                    screenshot_rel = f"evidence/{shot_name}"

                findings.append(
                    PageFinding(
                        url=current_url,
                        title=title,
                        auth_mode=auth_mode,
                        console_errors=console_errors,
                        network_errors=network_errors,
                        mobile_overflow=mobile_overflow,
                        forms=forms,
                        screenshot=screenshot_rel,
                    )
                )
            except Exception as exc:
                print(f"Gagal memindai {current_url}: {exc}", flush=True)
            finally:
                page.remove_listener("console", on_console)
                page.remove_listener("pageerror", on_page_error)
                page.remove_listener("response", on_response)

        await browser.close()

    existing_report: ReconReport | None = None
    if output_path.exists():
        try:
            loaded = ReconReport.model_validate_json(output_path.read_text(encoding="utf-8"))
            if urlparse(normalize_url(loaded.target_url)).netloc == base_netloc:
                existing_report = loaded
        except Exception:
            pass

    report = merge_recon_report(
        existing=existing_report,
        start_url=start_url,
        auth_mode=auth_mode,
        findings=findings,
    )
    output_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    print(f"Recon selesai ({auth_mode}): {len(findings)} halaman dipindai -> {output_path}", flush=True)
    return report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Playwright read-only recon and auth worker.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--auth", metavar="URL", help="Buka browser headed untuk login manual dan simpan session.json.")
    group.add_argument("--scan", metavar="URL", help="Jalankan headless read-only crawl.")
    parser.add_argument("--max-depth", type=int, default=2, help="Kedalaman maksimum crawl (default: 2).")
    parser.add_argument("--session", default=str(SESSION_PATH), help="Path file session.json.")
    parser.add_argument(
        "--session-storage",
        default=str(SESSION_STORAGE_PATH),
        help="Path file session_storage.json.",
    )
    parser.add_argument("--output", default=str(RAW_FINDINGS_PATH), help="Path output raw_findings.json.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.auth:
        if not asyncio.run(run_auth(args.auth, Path(args.session), Path(args.session_storage))):
            sys.exit(1)
    else:
        asyncio.run(
            run_scan(
                start_url=args.scan,
                max_depth=args.max_depth,
                session_path=Path(args.session),
                session_storage_path=Path(args.session_storage),
                output_path=Path(args.output),
            )
        )


if __name__ == "__main__":
    main()
