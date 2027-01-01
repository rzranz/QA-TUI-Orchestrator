import argparse
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urljoin, urlparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright

from src.workers.recon_worker import (
    build_session_storage_init_script,
    is_auth_flow_url,
    load_session_storage,
)

OUTPUT_DIR = Path("output")
SESSION_PATH = OUTPUT_DIR / "session.json"
SESSION_STORAGE_PATH = OUTPUT_DIR / "session_storage.json"

OPENAPI_CANDIDATE_PATHS: tuple[str, ...] = (
    "/openapi.json",
    "/swagger.json",
    "/api/openapi.json",
    "/api/swagger.json",
    "/v1/openapi.json",
    "/docs/openapi.json",
)

API_PATH_HINTS: tuple[str, ...] = (
    "/api/",
    "/v1/",
    "/v2/",
    "/v3/",
    "/graphql",
    "/rest/",
)

DOM_FORM_EXTRACT_JS = """() => {
    const fields = [];
    const seen = new Set();
    const forms = Array.from(document.querySelectorAll('form'));
    const roots = forms.length > 0 ? forms : [document];

    function getLabel(el) {
        if (el.id) {
            const explicit = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
            if (explicit) return (explicit.textContent || '').trim().replace(/\\s+/g, ' ');
        }
        const parent = el.closest('label');
        if (parent) return (parent.textContent || '').trim().replace(/\\s+/g, ' ');
        const aria = el.getAttribute('aria-label');
        if (aria) return aria.trim();
        return '';
    }

    for (const root of roots) {
        const els = root.querySelectorAll('input, textarea, select');
        for (const el of els) {
            const tag = (el.tagName || 'input').toLowerCase();
            const ftype = (el.getAttribute('type') || (tag === 'input' ? 'text' : tag)).toLowerCase();
            if (['submit', 'button', 'reset', 'hidden', 'image'].includes(ftype)) continue;
            const style = window.getComputedStyle(el);
            if (style.display === 'none' || style.visibility === 'hidden') continue;

            const fid = (el.id || '').trim();
            const fname = (el.getAttribute('name') || '').trim();
            const label = getLabel(el).replace(/\\s*\\*+\\s*$/, '').trim();
            const placeholder = (el.getAttribute('placeholder') || '').trim();
            const key = `${fid}|${fname}|${label || placeholder}`;
            if (seen.has(key)) continue;
            seen.add(key);

            let options = [];
            if (tag === 'select') {
                options = Array.from(el.options || [])
                    .map((opt) => (opt.value || opt.textContent || '').trim())
                    .filter(Boolean)
                    .slice(0, 15);
            }

            const displayName = label || fname || fid || placeholder || ftype || tag;
            fields.push({
                id: fid,
                name: fname,
                tag,
                type: ftype,
                label,
                placeholder,
                required: Boolean(el.required || el.getAttribute('aria-required') === 'true'),
                display_name: displayName,
                options,
            });
        }
    }

    const firstForm = forms[0];
    return {
        title: (document.title || '').trim(),
        form_action: firstForm ? (firstForm.getAttribute('action') || '') : '',
        form_method: firstForm ? (firstForm.getAttribute('method') || 'POST').toUpperCase() : 'POST',
        fields,
    };
}"""


def resolve_target_url(base_url: str, path_or_url: str) -> str:
    clean_path = (path_or_url or "").strip()
    if clean_path.startswith(("http://", "https://")):
        return clean_path
    clean_base = (base_url or "").strip()
    if not clean_base:
        raise ValueError("Base URL wajib diisi jika path bersifat relatif.")
    origin = clean_base if clean_base.endswith("/") else f"{clean_base}/"
    if clean_path.startswith("/"):
        parsed = urlparse(clean_base)
        return f"{parsed.scheme}://{parsed.netloc}{clean_path}"
    return urljoin(origin, clean_path)


def infer_inspect_mode(path_or_url: str, requested_mode: str = "auto") -> str:
    mode = (requested_mode or "auto").strip().lower()
    if mode in ("ui", "api"):
        return mode
    parsed = urlparse((path_or_url or "").strip())
    path_low = (parsed.path or path_or_url or "").lower()
    if any(hint in path_low for hint in API_PATH_HINTS) or path_low.endswith(".json"):
        return "api"
    return "ui"


def _resolve_openapi_ref(spec: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(schema, dict):
        return {}
    ref = schema.get("$ref")
    if not isinstance(ref, str) or not ref.startswith("#/"):
        return schema
    current: Any = spec
    for part in ref[2:].split("/"):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return schema
    return current if isinstance(current, dict) else schema


def _path_matches_openapi_template(actual_path: str, template_path: str) -> bool:
    a = "/" + actual_path.strip("/")
    t = "/" + template_path.strip("/")
    if a == t:
        return True
    pattern = re.sub(r"\{[^/]+\}", r"[^/]+", re.escape(t).replace(r"\{", "{").replace(r"\}", "}"))
    return re.fullmatch(pattern, a) is not None


def extract_openapi_fields(
    spec: dict[str, Any],
    target_path: str,
    preferred_method: str = "",
) -> tuple[str, list[dict[str, Any]]] | None:
    paths = spec.get("paths")
    if not isinstance(paths, dict):
        return None

    matched_item: dict[str, Any] | None = None
    for template_path, path_obj in paths.items():
        if isinstance(path_obj, dict) and _path_matches_openapi_template(target_path, str(template_path)):
            matched_item = path_obj
            break
    if not matched_item:
        return None

    method_order = (
        [preferred_method.lower()]
        if preferred_method
        else ["post", "put", "patch", "get", "delete"]
    )
    chosen_method = ""
    op_obj: dict[str, Any] | None = None
    for m in method_order:
        if isinstance(matched_item.get(m), dict):
            chosen_method = m.upper()
            op_obj = matched_item[m]
            break
    if not op_obj:
        for m in ("post", "put", "patch", "get", "delete"):
            if isinstance(matched_item.get(m), dict):
                chosen_method = m.upper()
                op_obj = matched_item[m]
                break
    if not op_obj:
        return None

    fields: list[dict[str, Any]] = []
    seen: set[str] = set()

    for param in op_obj.get("parameters") or []:
        if not isinstance(param, dict):
            continue
        pname = str(param.get("name") or "").strip()
        if not pname or pname in seen:
            continue
        seen.add(pname)
        pschema = _resolve_openapi_ref(spec, param.get("schema") or {})
        ptype = str(pschema.get("type") or "string")
        fields.append(
            {
                "id": pname,
                "name": pname,
                "tag": "input",
                "type": "password" if "password" in pname.lower() else ptype,
                "label": pname,
                "placeholder": str(pschema.get("example") or param.get("description") or f"Isi {pname}"),
                "required": bool(param.get("required")),
                "display_name": pname,
                "location": str(param.get("in") or "query"),
            }
        )

    req_body = op_obj.get("requestBody")
    if isinstance(req_body, dict):
        content = req_body.get("content") or {}
        media = (
            content.get("application/json")
            or content.get("application/x-www-form-urlencoded")
            or content.get("multipart/form-data")
            or (next(iter(content.values())) if isinstance(content, dict) and content else {})
        )
        raw_schema = _resolve_openapi_ref(spec, (media or {}).get("schema") or {})
        req_set = set(raw_schema.get("required") or [])
        props = raw_schema.get("properties") or {}
        if isinstance(props, dict):
            for prop_name, prop_def in props.items():
                if prop_name in seen:
                    continue
                seen.add(prop_name)
                resolved_prop = _resolve_openapi_ref(spec, prop_def if isinstance(prop_def, dict) else {})
                ptype = str(resolved_prop.get("type") or "string")
                pfmt = str(resolved_prop.get("format") or "").lower()
                is_pw = "password" in prop_name.lower() or pfmt == "password"
                fields.append(
                    {
                        "id": prop_name,
                        "name": prop_name,
                        "tag": "input",
                        "type": "password" if is_pw else ("email" if pfmt == "email" else ptype),
                        "label": prop_name,
                        "placeholder": str(
                            resolved_prop.get("example")
                            or resolved_prop.get("default")
                            or resolved_prop.get("description")
                            or f"Isi {prop_name}"
                        ),
                        "required": prop_name in req_set,
                        "display_name": prop_name,
                        "location": "body",
                    }
                )

    return chosen_method, fields


def extract_validation_error_fields(body_text: str) -> list[dict[str, Any]]:
    raw = (body_text or "").strip()
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []

    names: list[str] = []

    def _add(name: str) -> None:
        clean = str(name or "").strip()
        if clean and clean not in ("body", "query", "path", "header", "non_field_errors") and clean not in names:
            names.append(clean)

    if isinstance(data, dict):
        # FastAPI / Pydantic: {"detail": [{"loc": ["body", "username"], "msg": "Field required"}]}
        detail = data.get("detail")
        if isinstance(detail, list):
            for item in detail:
                if isinstance(item, dict):
                    loc = item.get("loc")
                    if isinstance(loc, list) and loc:
                        _add(str(loc[-1]))
                    elif item.get("field"):
                        _add(str(item["field"]))

        # Laravel / Express / Django / Rails: {"errors": {"email": [...], "password": [...]}}
        errors = data.get("errors")
        if isinstance(errors, dict):
            for key in errors.keys():
                _add(str(key))
        elif isinstance(errors, list):
            for item in errors:
                if isinstance(item, dict):
                    for key_name in ("field", "path", "param", "property", "name"):
                        if item.get(key_name):
                            _add(str(item[key_name]))
                            break

        # NestJS / generic message list: {"message": ["username should not be empty", "password must be a string"]}
        msg = data.get("message")
        if isinstance(msg, list):
            for line in msg:
                m = re.match(r"^([a-zA-Z_][a-zA-Z0-9_.-]*)\s+(?:should|must|is|cannot|can't|wajib|harus)", str(line).strip())
                if m:
                    _add(m.group(1))
        elif isinstance(msg, str) and not names:
            for m in re.finditer(r"\b(username|email|password|phone|name|token|otp|code|id)\b", msg, flags=re.IGNORECASE):
                _add(m.group(1).lower())

    fields: list[dict[str, Any]] = []
    for name in names:
        is_pw = "password" in name.lower()
        fields.append(
            {
                "id": name,
                "name": name,
                "tag": "input",
                "type": "password" if is_pw else ("email" if "email" in name.lower() else "text"),
                "label": name,
                "placeholder": f"Isi {name}",
                "required": True,
                "display_name": name,
                "location": "body",
            }
        )
    return fields


def inspect_ui_path(
    target_url: str,
    session_path: Path = SESSION_PATH,
    session_storage_path: Path = SESSION_STORAGE_PATH,
) -> dict[str, Any]:
    is_login = is_auth_flow_url(target_url)
    use_saved = (not is_login) and (session_path.exists() or session_storage_path.exists())
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context_kwargs: dict[str, Any] = {"viewport": {"width": 1280, "height": 800}}
        if use_saved and session_path.exists():
            context_kwargs["storage_state"] = str(session_path)
        context = browser.new_context(**context_kwargs)
        if use_saved:
            ss_data = load_session_storage(session_storage_path)
            if ss_data:
                context.add_init_script(build_session_storage_init_script(ss_data))
        page = context.new_page()
        try:
            resp = page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
            try:
                page.wait_for_load_state("networkidle", timeout=6000)
            except PlaywrightTimeoutError:
                pass
            content_type = (resp.headers.get("content-type", "") if resp else "").lower()
            if "application/json" in content_type:
                return {
                    "mode": "api",
                    "url": target_url,
                    "method": "GET",
                    "title": "",
                    "fields": [],
                    "source": "json_response",
                    "note": "Endpoint mengembalikan JSON (terdeteksi sebagai API).",
                }
            extracted = page.evaluate(DOM_FORM_EXTRACT_JS)
            fields = extracted.get("fields") or []
            return {
                "mode": "ui",
                "url": page.url or target_url,
                "method": extracted.get("form_method") or "POST",
                "title": extracted.get("title") or "",
                "fields": fields,
                "source": "dom",
                "note": (
                    f"Terdeteksi {len(fields)} field form dari DOM halaman."
                    if fields
                    else "Tidak ditemukan field form interaktif pada halaman ini."
                ),
            }
        finally:
            context.close()
            browser.close()


def inspect_api_endpoint(
    target_url: str,
    preferred_method: str = "",
    session_path: Path = SESSION_PATH,
) -> dict[str, Any]:
    parsed = urlparse(target_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    target_path = parsed.path or "/"

    with sync_playwright() as pw:
        ctx_kwargs: dict[str, Any] = {}
        if session_path.exists():
            ctx_kwargs["storage_state"] = str(session_path)
        req_ctx = pw.request.new_context(**ctx_kwargs)
        try:
            for spec_path in OPENAPI_CANDIDATE_PATHS:
                try:
                    resp = req_ctx.get(f"{origin}{spec_path}", timeout=3000)
                    if resp.status == 200:
                        spec = resp.json()
                        if isinstance(spec, dict) and "paths" in spec:
                            found = extract_openapi_fields(spec, target_path, preferred_method)
                            if found is not None:
                                method, fields = found
                                return {
                                    "mode": "api",
                                    "url": target_url,
                                    "method": method,
                                    "title": f"{method} {target_path}",
                                    "fields": fields,
                                    "source": "openapi",
                                    "note": f"Terdeteksi {len(fields)} variabel dari OpenAPI ({spec_path}).",
                                }
                except Exception:
                    continue

            probe_method = (preferred_method or "POST").upper()
            try:
                if probe_method == "GET":
                    probe_resp = req_ctx.get(target_url, timeout=6000)
                else:
                    probe_resp = req_ctx.fetch(
                        target_url,
                        method=probe_method,
                        headers={"Content-Type": "application/json", "Accept": "application/json"},
                        data={},
                        timeout=6000,
                    )
                body_text = probe_resp.text()
                fields = extract_validation_error_fields(body_text)
                if fields:
                    return {
                        "mode": "api",
                        "url": target_url,
                        "method": probe_method,
                        "title": f"{probe_method} {target_path}",
                        "fields": fields,
                        "source": "probe",
                        "note": (
                            f"Terdeteksi {len(fields)} variabel wajib dari validasi "
                            f"HTTP {probe_resp.status} endpoint."
                        ),
                    }
                return {
                    "mode": "api",
                    "url": target_url,
                    "method": probe_method,
                    "title": f"{probe_method} {target_path}",
                    "fields": [],
                    "source": "probe_empty",
                    "note": (
                        f"Probe {probe_method} mengembalikan HTTP {probe_resp.status} tanpa daftar field. "
                        "Tambahkan variabel manual di bawah jika diperlukan."
                    ),
                }
            except Exception as exc:
                return {
                    "mode": "api",
                    "url": target_url,
                    "method": probe_method,
                    "title": f"{probe_method} {target_path}",
                    "fields": [],
                    "source": "error",
                    "note": f"Gagal menginspeksi endpoint: {exc}",
                }
        finally:
            req_ctx.dispose()


def inspect_path(
    base_url: str,
    path_or_url: str,
    mode: str = "auto",
    method: str = "",
    session_path: Path = SESSION_PATH,
    session_storage_path: Path = SESSION_STORAGE_PATH,
) -> dict[str, Any]:
    target_url = resolve_target_url(base_url, path_or_url)
    resolved_mode = infer_inspect_mode(target_url, mode)

    if resolved_mode == "api":
        return inspect_api_endpoint(target_url, preferred_method=method, session_path=session_path)

    ui_result = inspect_ui_path(
        target_url,
        session_path=session_path,
        session_storage_path=session_storage_path,
    )
    if ui_result.get("mode") == "api":
        return inspect_api_endpoint(target_url, preferred_method=method, session_path=session_path)
    return ui_result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Inspect a web path or API endpoint and return required input variables as JSON."
    )
    parser.add_argument("--base-url", default="")
    parser.add_argument("--path", required=True)
    parser.add_argument("--mode", choices=("auto", "ui", "api"), default="auto")
    parser.add_argument("--method", default="")
    args = parser.parse_args()

    result = inspect_path(
        base_url=args.base_url,
        path_or_url=args.path,
        mode=args.mode,
        method=args.method,
    )
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
