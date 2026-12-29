from datetime import datetime
from src.models import BugItem, ReconReport


def _extract_stack_tag(bug: BugItem) -> str:
    assignee = (bug.assignee_dev or "").strip().upper()
    for prefix in ("BE", "FE", "MOBILE", "DATA"):
        if assignee.startswith(prefix):
            return "Mobile" if prefix == "MOBILE" else prefix
    platform = (bug.platform or "").strip().lower()
    if platform == "be":
        return "BE"
    if "mobile" in platform or "android" in platform or "ios" in platform:
        return "Mobile"
    if "all" in platform:
        return "All"
    return "FE"


def format_issue_report(
    bug: BugItem,
    report: ReconReport | None = None,
    jam_url: str = "",
    device_info: str = "Windows 11, Chrome (Latest)",
) -> str:
    date_str = (bug.created_at or datetime.now().strftime("%Y-%m-%d")).strip()
    reporter = bug.created_by or (report.metadata.qa_pic if report else "QA Team")
    env = bug.env or (report.metadata.env if report else "Staging")
    version = bug.up_wave or (report.metadata.release_wave if report else "Up 1 W 1")
    evidence = jam_url.strip() or (
        bug.evidence if bug.evidence and bug.evidence.upper() != "N/A" else "<Tempel link Jam.dev di sini>"
    )

    return (
        f"**Judul:** {bug.title}\n"
        f"**Tanggal & Pelapor:** {date_str} | Reporter: {reporter}\n"
        f"**Environment:** {env}\n"
        f"**Versi Aplikasi / Wave:** {version}\n"
        f"**Platform / Role:** {bug.platform} ({bug.user_role})\n"
        f"**User Story / Modul:** {bug.user_story or '-'} / {bug.module}\n\n"
        f"**Langkah Reproduksi:**\n{bug.steps or '1. (Lengkapi langkah reproduksi)'}\n\n"
        f"**Hasil Aktual:** {bug.actual}\n"
        f"**Hasil yang Diharapkan:** {bug.expected}\n"
        f"**Bukti Visual (Jam.dev / Evidence):** {evidence}\n"
        f"**Device / Browser Info:** {device_info}\n"
        f"**Prioritas / Severity:** {bug.priority} ({bug.severity})\n"
        f"**Assignee Dev:** {bug.assignee_dev or '(Belum ditentukan)'}"
    )


def format_reopen_report(
    bug: BugItem,
    ticket_id: str = "",
    reason: str = "",
    jam_url: str = "",
    pm_mention: str = "@PM",
    test_date: str = "",
) -> str:
    tid = ticket_id.strip().lstrip("#") or bug.id
    env = bug.env or "Staging"
    stack = _extract_stack_tag(bug)
    module = bug.module or "General"
    date_label = test_date.strip() or datetime.now().strftime("%d %m %Y")
    evidence = jam_url.strip() or (
        bug.evidence if bug.evidence and bug.evidence.upper() != "N/A" else "<Link Jam.dev / Screen Record>"
    )
    reopen_reason = reason.strip() or f"masih terjadi: {bug.actual}"
    dev_mention = f"@{bug.assignee_dev}" if bug.assignee_dev else "@Dev"

    return (
        f"[Issues Re-Open] #{tid} - [{env}] - [{stack}] - [{module}] - {bug.title}\n\n"
        f"dari pengetesan {date_label} belum ada update :\n"
        f"{evidence}\n\n"
        f"Re-Open karena {reopen_reason}\n\n"
        f"cc : {dev_mention} {pm_mention}"
    )
