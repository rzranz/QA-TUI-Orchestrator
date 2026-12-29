import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import urllib.error
import urllib.request

from google import genai
from google.genai import errors, types
from pydantic import BaseModel, Field

from src.models import BugItem, ReconReport, TestCaseItem
from src.reporting.report_builder import build_qa_report

DEFAULT_INPUT = Path("output/raw_findings.json")
DEFAULT_OUTPUT = Path("output/Manual_Testing_Report.xlsx")
FALLBACK_MODELS = (
    "gemini-2.5-pro",
)
PRO_FALLBACK_MODELS = (
    "gemini-2.5-pro",
)
PROTECTED_STATUSES = frozenset({"Pass", "Fail", "Blocked"})
RUNTIME_BUG_SOURCES = frozenset({"Recon", "Manual"})
DEFAULT_DRAFT_ACTUAL = "Menunggu eksekusi pengujian"
DISALLOWED_DRAFT_TYPES = frozenset({"positive"})


class BugStepRefinement(BaseModel):
    bug_id: str
    refined_steps: str


class SynthesizedOutput(BaseModel):
    draft_test_cases: list[TestCaseItem] = Field(default_factory=list)
    bug_step_refinements: list[BugStepRefinement] = Field(default_factory=list)


def load_dotenv_if_present(env_path: Path | None = None) -> None:
    candidates = (
        [env_path]
        if env_path is not None
        else [Path(".env"), Path(__file__).resolve().parents[2] / ".env"]
    )
    resolved_path = next((path for path in candidates if path.exists()), None)
    if resolved_path is None:
        return

    for raw_line in resolved_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        key, value = line.split("=", 1)
        key = key.strip().lstrip("\ufeff")
        value = value.strip().strip('"').strip("'")
        if key and not os.environ.get(key):
            os.environ[key] = value


load_dotenv_if_present()
DEFAULT_MODEL = os.getenv("GEMINI_MODEL") or "gemini-2.5-pro"
DEFAULT_CLAUDE_BASE_URL = "https://api.anthropic.com/v1"
DEFAULT_CLAUDE_MODEL = "claude-sonnet-4-20250514"


def is_protected_test_case(tc: TestCaseItem) -> bool:
    return tc.source == "Manual" or tc.status in PROTECTED_STATUSES


def build_model_candidates(primary_model: str) -> list[str]:
    candidates: list[str] = []
    primary = (primary_model or "").strip()
    fallbacks = PRO_FALLBACK_MODELS if "flash" not in primary.lower() else FALLBACK_MODELS
    for candidate in (primary, *fallbacks):
        name = candidate.strip()
        if name and name not in candidates:
            candidates.append(name)
    return candidates


def is_model_not_found_error(exc: Exception) -> bool:
    if isinstance(exc, errors.APIError):
        code = getattr(exc, "code", None)
        status = str(getattr(exc, "status", "") or "").upper()
        if code == 404 or status == "NOT_FOUND":
            return True
    message = str(exc).upper()
    return "404" in message and ("NOT_FOUND" in message or "NOT FOUND" in message)


def is_quota_error(exc: Exception) -> bool:
    if isinstance(exc, errors.APIError):
        code = getattr(exc, "code", None)
        status = str(getattr(exc, "status", "") or "").upper()
        if code == 429 or status == "RESOURCE_EXHAUSTED":
            return True
    message = str(exc).upper()
    return "429" in message or "RESOURCE_EXHAUSTED" in message or "QUOTA" in message


def is_connection_error(exc: Exception) -> bool:
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
        return True
    module_name = type(exc).__module__
    if module_name.startswith(("httpx", "httpcore", "urllib3")):
        return True
    message = str(exc).lower()
    connection_markers = (
        "connection",
        "timed out",
        "timeout",
        "connecterror",
        "getaddrinfo failed",
        "name or service not known",
        "network is unreachable",
    )
    return any(marker in message for marker in connection_markers)


def format_gemini_error(exc: Exception, model: str) -> str:
    suffix = "Melanjutkan pembaruan Excel dari data yang sudah ada."
    if is_quota_error(exc):
        return f"[AI Synthesizer] Gagal memanggil Gemini ({model}): error kuota/rate limit (429). {suffix}"
    if is_model_not_found_error(exc):
        return f"[AI Synthesizer] Gagal memanggil Gemini ({model}): model tidak ditemukan (404). {suffix}"
    if is_connection_error(exc):
        return f"[AI Synthesizer] Gagal memanggil Gemini ({model}): koneksi gagal. {suffix}"
    if isinstance(exc, errors.APIError):
        code = getattr(exc, "code", None)
        status = str(getattr(exc, "status", "") or "").strip()
        detail = " ".join(part for part in (str(code) if code is not None else "", status) if part) or "APIError"
        return f"[AI Synthesizer] Gagal memanggil Gemini ({model}): error API ({detail}). {suffix}"
    reason = " ".join(str(exc).split())[:160] or type(exc).__name__
    return f"[AI Synthesizer] Gagal memanggil Gemini ({model}): {reason}. {suffix}"


def normalize_title(title: str) -> str:
    return " ".join(title.strip().lower().split())


def has_runtime_evidence(bug: BugItem) -> bool:
    if bug.source not in RUNTIME_BUG_SOURCES:
        return False
    evidence = bug.evidence.strip()
    has_evidence_file = bool(evidence) and evidence.upper() != "N/A"
    has_runtime_log = bool(bug.actual.strip())
    return has_evidence_file or has_runtime_log


def is_allowed_draft_test_type(test_type: str) -> bool:
    normalized = " ".join(test_type.strip().lower().split())
    return bool(normalized) and normalized not in DISALLOWED_DRAFT_TYPES


def next_id_number(items: list[TestCaseItem]) -> int:
    max_num = 0
    for item in items:
        match = re.search(r"(\d+)$", item.id)
        if match:
            max_num = max(max_num, int(match.group(1)))
    return max_num + 1


def build_prompt(report: ReconReport) -> str:
    pages_summary = [
        {
            "url": p.url,
            "title": p.title,
            "auth_mode": p.auth_mode,
            "console_errors": p.console_errors[:10],
            "network_errors": p.network_errors[:10],
            "mobile_overflow": p.mobile_overflow,
            "screenshot": p.screenshot,
            "forms": p.forms[:8],
        }
        for p in report.pages
    ]
    existing_bugs = [
        {
            "id": bug.id,
            "module": bug.module,
            "title": bug.title,
            "steps": bug.steps,
            "actual": bug.actual,
            "evidence": bug.evidence,
            "source": bug.source,
        }
        for bug in report.bugs
        if has_runtime_evidence(bug)
    ]
    existing_tc_titles = [tc.title for tc in report.test_cases]

    payload = {
        "target_url": report.target_url,
        "pages": pages_summary,
        "existing_bugs": existing_bugs,
        "existing_test_case_titles": existing_tc_titles,
    }

    return (
        "Anda adalah QA Engineer senior. Analisis ringkasan hasil recon web berikut dan hasilkan JSON terstruktur.\n"
        "Instruksi:\n"
        "1. Fokuskan draft_test_cases MURNI untuk menambah draf TestCaseItem skenario Negative, "
        "Boundary Value Analysis, dan Security/Edge Case berdasarkan halaman serta atribut form DOM yang ditemukan. "
        "Jangan membuat skenario Positive.\n"
        "2. Jangan menduplikasi judul test case yang sudah ada di existing_test_case_titles.\n"
        "3. Setiap item draft_test_cases WAJIB memiliki source 'AI Draft', status 'Pending', "
        f"dan actual '{DEFAULT_DRAFT_ACTUAL}' (jangan mengulang label Draft AI atau Draft Recon karena kolom Source sudah menampilkannya).\n"
        "4. DILARANG menambah atau menciptakan bug baru. Gunakan bug_step_refinements HANYA untuk memperjelas "
        "kalimat langkah reproduksi (refined_steps) dari bug_id yang sudah ada pada existing_bugs jika perlu; "
        "kosongkan bug_step_refinements jika langkah reproduksi yang ada sudah jelas.\n"
        "5. Tulis nama module dalam Title Case yang rapi (bukan slug URL), serta ikuti standar penulisan Docs Scenario QA:\n"
        "   - Isi user_story dengan format '<KODE>-<NNN>- As a <Role>, I want to <tujuan>'.\n"
        "   - Isi role dengan salah satu: SUPER ADMIN, ADMIN, MASTER TRAINER, TRAINER, atau TRAINEE.\n"
        "   - Isi acceptance_criteria secara ringkas dan jelas (bernomor, mis. '1. ...').\n"
        "   - Tulis steps menggunakan format dua blok:\n"
        "     Pre Conditions:\n     ( ... )\n\n     Step Conditions:\n     ( Masuk Sebagai <Role> )\n     1. ...\n"
        "   - Tulis expected dengan sub-penomoran hierarkis (1. ... :\\n     1.i ...\\n     1.ii ...) dalam bahasa Indonesia yang natural dan mudah dipahami stakeholder.\n\n"
        f"Data Recon:\n{json.dumps(payload, ensure_ascii=False, indent=2)}"
    )


def refine_existing_bugs(
    bugs: list[BugItem],
    refinements: list[BugStepRefinement],
) -> list[BugItem]:
    step_map = {
        item.bug_id.strip(): item.refined_steps.strip()
        for item in refinements
        if item.bug_id.strip() and item.refined_steps.strip()
    }
    return [
        bug.model_copy(update={"steps": step_map[bug.id]})
        if has_runtime_evidence(bug) and bug.id in step_map
        else bug
        for bug in bugs
    ]


def merge_synthesized_report(
    report: ReconReport,
    synthesized: SynthesizedOutput,
) -> ReconReport:
    protected_tcs = [tc for tc in report.test_cases if is_protected_test_case(tc)]
    other_existing_tcs = [tc for tc in report.test_cases if not is_protected_test_case(tc)]
    merged_tcs = [*protected_tcs, *other_existing_tcs]

    tc_counter = next_id_number(merged_tcs)
    existing_titles = {normalize_title(tc.title) for tc in merged_tcs}

    for draft in synthesized.draft_test_cases:
        normalized_title = normalize_title(draft.title)
        if not normalized_title or normalized_title in existing_titles:
            continue
        if not is_allowed_draft_test_type(draft.test_type):
            continue
        draft_copy = draft.model_copy(
            update={
                "id": f"TC-{tc_counter:03d}",
                "status": "Pending",
                "source": "AI Draft",
                "actual": DEFAULT_DRAFT_ACTUAL,
            }
        )
        merged_tcs.append(draft_copy)
        existing_titles.add(normalized_title)
        tc_counter += 1

    merged_bugs = refine_existing_bugs(report.bugs, synthesized.bug_step_refinements)

    return ReconReport(
        target_url=report.target_url,
        last_updated=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        metadata=report.metadata,
        pages=report.pages,
        test_cases=merged_tcs,
        bugs=merged_bugs,
        general_formulas=report.general_formulas,
        formula_checks=report.formula_checks,
        log_activities=report.log_activities,
        missed_requirements=report.missed_requirements,
        performance=report.performance,
    )


def generate_with_fallback(
    client: genai.Client,
    prompt: str,
    primary_model: str,
) -> tuple[SynthesizedOutput, str]:
    candidates = build_model_candidates(primary_model)
    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=SynthesizedOutput,
        temperature=0.2,
    )

    for idx, candidate_model in enumerate(candidates):
        try:
            response = client.models.generate_content(
                model=candidate_model,
                contents=prompt,
                config=config,
            )
            if isinstance(response.parsed, SynthesizedOutput):
                return response.parsed, candidate_model
            return SynthesizedOutput.model_validate_json(response.text), candidate_model
        except Exception as exc:
            has_next = idx < len(candidates) - 1
            if is_model_not_found_error(exc) and has_next:
                next_model = candidates[idx + 1]
                print(
                    f"Model {candidate_model} mengembalikan 404 NOT_FOUND, fallback ke {next_model}...",
                    flush=True,
                )
                continue
            raise

    raise RuntimeError("Tidak ada model Gemini yang tersedia untuk sintesis.")


def resolve_ai_provider(provider: str = "auto") -> str:
    explicit = (provider or "auto").strip().lower()
    if explicit in ("claude", "gemini"):
        return explicit
    env_provider = (os.environ.get("AI_PROVIDER") or "auto").strip().lower()
    if env_provider in ("claude", "gemini"):
        return env_provider
    if os.environ.get("ANTHROPIC_AUTH_TOKEN") or os.environ.get("ANTHROPIC_API_KEY"):
        return "claude"
    return "gemini"


def _extract_json_block(text: str) -> str:
    cleaned = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL)
    if fenced:
        return fenced.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


def generate_with_claude(
    prompt: str,
    model: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
) -> tuple[SynthesizedOutput, str]:
    resolved_base = (
        base_url or os.environ.get("ANTHROPIC_BASE_URL") or DEFAULT_CLAUDE_BASE_URL
    ).rstrip("/")
    resolved_key = (
        api_key
        or os.environ.get("ANTHROPIC_AUTH_TOKEN")
        or os.environ.get("ANTHROPIC_API_KEY")
    )
    if not resolved_key:
        raise RuntimeError(
            "ANTHROPIC_AUTH_TOKEN atau ANTHROPIC_API_KEY tidak ditemukan di environment atau .env."
        )

    resolved_model = (
        (model or "").strip()
        or (os.environ.get("CLAUDE_MODEL") or "").strip()
        or (os.environ.get("ANTHROPIC_DEFAULT_SONNET_MODEL") or "").strip()
        or DEFAULT_CLAUDE_MODEL
    )
    if resolved_model.startswith("gemini-"):
        resolved_model = DEFAULT_CLAUDE_MODEL

    schema_json = json.dumps(SynthesizedOutput.model_json_schema(), ensure_ascii=False)
    user_content = (
        f"{prompt}\n\n"
        "KEMBALIKAN HANYA JSON VALID tanpa teks tambahan yang mematuhi JSON Schema berikut:\n"
        f"{schema_json}"
    )

    body = json.dumps(
        {
            "model": resolved_model,
            "max_tokens": 4096,
            "temperature": 0.2,
            "system": "Anda adalah Senior QA Engineer. Kembalikan hanya JSON valid sesuai schema.",
            "messages": [{"role": "user", "content": user_content}],
        }
    ).encode("utf-8")

    endpoint = f"{resolved_base}/messages"
    req = urllib.request.Request(
        endpoint,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "x-api-key": resolved_key,
            "Authorization": f"Bearer {resolved_key}",
            "anthropic-version": "2023-06-01",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            raw_body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        err_detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"Claude API HTTP {exc.code}: {err_detail}") from exc

    parsed_resp = json.loads(raw_body)
    text_parts = [
        block.get("text", "")
        for block in parsed_resp.get("content", [])
        if isinstance(block, dict) and block.get("type") == "text"
    ]
    raw_json = _extract_json_block("\n".join(text_parts))
    return SynthesizedOutput.model_validate_json(raw_json), resolved_model


def synthesize_report(
    report: ReconReport,
    model: str = DEFAULT_MODEL,
    api_key: str | None = None,
    provider: str = "auto",
) -> ReconReport:
    load_dotenv_if_present()
    active_provider = resolve_ai_provider(provider)
    prompt = build_prompt(report)

    if active_provider == "claude":
        try:
            synthesized, used_model = generate_with_claude(
                prompt, model=model, api_key=api_key
            )
        except Exception as exc:
            print(
                f"[AI Synthesizer] Gagal memanggil Claude ({model}): {exc}. "
                "Melanjutkan pembaruan Excel dari data yang sudah ada.",
                flush=True,
            )
            return report
        print(f"Sintesis berhasil menggunakan Claude model: {used_model}", flush=True)
        return merge_synthesized_report(report, synthesized)

    resolved_key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not resolved_key:
        raise RuntimeError(
            "GEMINI_API_KEY (atau ANTHROPIC_AUTH_TOKEN/ANTHROPIC_API_KEY untuk Claude) "
            "tidak ditemukan di environment atau file .env."
        )

    try:
        client = genai.Client(api_key=resolved_key)
        synthesized, used_model = generate_with_fallback(client, prompt, model)
    except Exception as exc:
        print(format_gemini_error(exc, model), flush=True)
        return report

    if used_model != model:
        print(f"Sintesis berhasil menggunakan model fallback: {used_model}", flush=True)

    return merge_synthesized_report(report, synthesized)


def run_pipeline(
    input_path: Path = DEFAULT_INPUT,
    output_path: Path = DEFAULT_OUTPUT,
    model: str = DEFAULT_MODEL,
    provider: str = "auto",
) -> ReconReport:
    if not input_path.exists():
        raise FileNotFoundError(f"File temuan tidak ditemukan: {input_path}")

    raw_report = ReconReport.model_validate_json(input_path.read_text(encoding="utf-8"))
    active_provider = resolve_ai_provider(provider)
    print(
        f"Mengirim {len(raw_report.pages)} halaman & {len(raw_report.bugs)} bug "
        f"ke provider '{active_provider}' ({model})...",
        flush=True,
    )

    final_report = synthesize_report(raw_report, model=model, provider=active_provider)
    if final_report is not raw_report:
        input_path.write_text(final_report.model_dump_json(indent=2), encoding="utf-8")
    build_qa_report(final_report, output_path)
    status_label = "Sintesis selesai" if final_report is not raw_report else "Pembaruan Excel selesai (tanpa sintesis AI)"
    print(
        f"{status_label}: {len(final_report.test_cases)} test case, "
        f"{len(final_report.bugs)} bug -> {output_path.resolve()}",
        flush=True,
    )
    return final_report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Synthesize AI draft QA test cases (Claude or Gemini) and build Excel report."
    )
    parser.add_argument("--input", default=str(DEFAULT_INPUT), help="Path file raw_findings.json.")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="Path output laporan Excel.")
    parser.add_argument("--provider", default="auto", choices=["auto", "claude", "gemini"], help="AI provider.")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Nama model AI (Claude/Gemini).")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    run_pipeline(
        input_path=Path(args.input),
        output_path=Path(args.output),
        model=args.model,
        provider=args.provider,
    )


if __name__ == "__main__":
    main()
