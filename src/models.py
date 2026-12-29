from typing import Literal
from pydantic import BaseModel, Field

TestStatus = Literal["Pass", "Fail", "Blocked", "Pending"]
SeverityLevel = Literal["High", "Medium", "Low"]
AuthMode = Literal["guest", "authenticated"]
SourceType = Literal["Recon", "Manual", "AI Draft", "Custom API", "Custom UI"]

SIT_ROLES: tuple[str, ...] = (
    "SUPER ADMIN",
    "ADMIN",
    "MASTER TRAINER",
    "TRAINER",
    "TRAINEE",
)
SIT_STATUSES: tuple[str, ...] = (
    "Pending",
    "In Testing",
    "Passed",
    "Failed",
    "Not Tested in this platform",
    "Not Yet Testing",
)
BUG_USER_ROLES: tuple[str, ...] = (
    "All User",
    "Admin",
    "MT",
    "Trainer",
    "Trainee",
    "Multi Role",
)
BUG_PLATFORMS: tuple[str, ...] = (
    "LMS",
    "Mobile Android",
    "BE",
    "Mobile",
    "Mobile iOS",
    "All Platform",
)
BUG_STATUSES: tuple[str, ...] = (
    "New",
    "On-Progress",
    "Dev Done",
    "Ready to test",
    "On Testing",
    "Re-Open",
    "Done",
    "Need Confirm Client",
    "Failed",
    "Not Bug",
    "Reject",
    "Pending",
    "Need Info",
)
BUG_PRIORITIES: tuple[str, ...] = ("Low", "Medium", "High")
BUG_UP_WAVES: tuple[str, ...] = ("Up 1 W 1", "Up 1 W 2", "Up 2")
BUG_ENVS: tuple[str, ...] = ("Local", "Dev", "Staging", "Prod")
BUG_FINDING_AT: tuple[str, ...] = (
    "Regresi",
    "Showcase w 1",
    "Showcase w 2",
    "Internal QA",
    "Temuan Client",
    "UAT",
)
FORMULA_ROLES: tuple[str, ...] = ("All User", "Admin", "MT", "Trainer", "Trainee", "Group")
FORMULA_TYPES: tuple[str, ...] = ("Card", "Text", "Pie Chart", "Bar Chart", "Data-table", "Map")
MISSED_REQ_STATUSES: tuple[str, ...] = (
    "New",
    "On-Progress",
    "Dev Done",
    "Ready to test",
    "On Testing",
    "Done",
    "Need Confirm Client",
    "Failed",
    "Not Bug",
    "Reject",
)


def map_test_status_to_sit(status: str) -> str:
    cleaned = (status or "").strip()
    if cleaned in SIT_STATUSES:
        return cleaned
    mapping = {
        "Pass": "Passed",
        "Fail": "Failed",
        "Blocked": "Pending",
        "Pending": "Not Yet Testing",
    }
    return mapping.get(cleaned, "Not Yet Testing")


def normalize_priority_label(priority: str, severity: str = "Medium") -> str:
    low = (priority or "").strip().lower()
    if "high" in low or "p1" in low:
        return "High"
    if "low" in low or "p3" in low:
        return "Low"
    if "med" in low or "p2" in low:
        return "Medium"
    if severity in BUG_PRIORITIES:
        return severity
    return "Medium"


class ProjectMetadata(BaseModel):
    uat_number: str = "(Nomor UAT)"
    client_name: str = "(ISI NAME CLIENT- Platform)"
    project_name: str = ""
    env: str = "Staging"
    env_dev: bool = True
    env_staging: bool = True
    env_prod: bool = False
    env_dev_date: str = ""
    env_staging_date: str = ""
    env_prod_date: str = ""
    release_wave: str = "Up 1 W 1"
    qa_pic: str = "QA Team"
    pb_link: str = ""
    figma_link: str = ""
    launching_cms_link: str = ""
    launching_mobile_link: str = ""
    link_staging: str = ""
    link_dev: str = ""
    link_prod: str = ""
    doc_backend: str = ""
    doc_frontend: str = ""
    doc_mobile: str = ""
    doc_deployment: str = ""
    doc_operator_manual: str = ""
    doc_architecture: str = ""


class TestCaseItem(BaseModel):
    id: str
    module: str
    test_type: str
    title: str
    pre_condition: str
    steps: str
    test_data: str
    expected: str
    actual: str
    evidence: str = "N/A"
    status: TestStatus
    source: SourceType = "Recon"
    user_story: str = ""
    role: str = "ADMIN"
    acceptance_criteria: str = ""
    steps_mobile: str = ""
    status_lms: str = ""
    status_android: str = "Not Tested in this platform"
    status_ios: str = "Not Tested in this platform"
    notes: str = ""
    pic_test: str = ""
    attachment_passed: str = ""


class BugItem(BaseModel):
    id: str
    module: str
    title: str
    severity: SeverityLevel
    priority: str
    steps: str
    expected: str
    actual: str
    evidence: str = "N/A"
    source: SourceType = "Recon"
    auth_mode: AuthMode = "guest"
    user_role: str = "All User"
    platform: str = "LMS"
    user_story: str = ""
    attachment_passed: str = ""
    assignee_dev: str = ""
    bug_status: str = "New"
    up_wave: str = "Up 1 W 1"
    env: str = "Staging"
    notes: str = ""
    finding_at: str = "Internal QA"
    created_by: str = "QA Team"
    created_at: str = ""
    estimate_finish: str = ""
    dev_done_date: str = ""


class GeneralFormulaItem(BaseModel):
    name: str
    description_example: str
    role_note: str = ""


class FormulaCheckItem(BaseModel):
    user: str = "Admin"
    page: str
    link: str = ""
    value: str
    widget_type: str = "Card"
    description: str
    checked_by_qa: bool = False
    notes: str = ""
    formula_from_be: str = ""
    api: str = ""


class LogActivityItem(BaseModel):
    user: str = "Admin"
    menu: str
    sub_menu: str = ""
    exp_read: bool = True
    exp_create: bool = False
    exp_delete: bool = False
    exp_update: bool = False
    tested_read: bool = False
    tested_create: bool = False
    tested_delete: bool = False
    tested_update: bool = False


class MissedRequirementItem(BaseModel):
    id: str
    user: str = "All User"
    platform: str = "LMS"
    feature: str
    description: str
    expected_result: str = ""
    attachment_passed: str = ""
    attachment_failed: str = ""
    assignment_dev: str = ""
    status: str = "New"
    priority: str = "Medium"
    notes: str = ""
    created_by: str = "QA Team"
    created_at: str = ""
    estimate_finish: str = ""
    dev_done_date: str = ""
    taiga_ref: str = ""


class PageFinding(BaseModel):
    url: str
    title: str = ""
    auth_mode: AuthMode = "guest"
    console_errors: list[str] = Field(default_factory=list)
    network_errors: list[str] = Field(default_factory=list)
    mobile_overflow: bool = False
    forms: list[dict] = Field(default_factory=list)
    screenshot: str = ""


class RoutePerfMetric(BaseModel):
    path: str
    hits: int = 0
    avg_ms: float = 0.0
    p95_ms: float = 0.0
    ttfb_p95_ms: float = 0.0
    max_ms: float = 0.0
    avg_kb: float = 0.0
    status_breakdown: dict[str, int] = Field(default_factory=dict)
    error_rate: float = 0.0
    status: TestStatus = "Pending"
    diagnostic_reason: str = ""


class PerformanceResult(BaseModel):
    executed_at: str = ""
    vus: int = 0
    duration_sec: int = 0
    total_requests: int = 0
    min_ms: float = 0.0
    avg_latency_ms: float = 0.0
    med_ms: float = 0.0
    p90_ms: float = 0.0
    p95_latency_ms: float = 0.0
    max_ms: float = 0.0
    requests_per_second: float = 0.0
    failed_requests: int = 0
    error_rate: float = 0.0
    urls_tested: list[str] = Field(default_factory=list)
    status: TestStatus = "Pending"
    bottleneck_summary: str = ""
    routes: list[RoutePerfMetric] = Field(default_factory=list)


class ReconReport(BaseModel):
    target_url: str
    last_updated: str = ""
    metadata: ProjectMetadata = Field(default_factory=ProjectMetadata)
    pages: list[PageFinding] = Field(default_factory=list)
    test_cases: list[TestCaseItem] = Field(default_factory=list)
    bugs: list[BugItem] = Field(default_factory=list)
    general_formulas: list[GeneralFormulaItem] = Field(default_factory=list)
    formula_checks: list[FormulaCheckItem] = Field(default_factory=list)
    log_activities: list[LogActivityItem] = Field(default_factory=list)
    missed_requirements: list[MissedRequirementItem] = Field(default_factory=list)
    performance: PerformanceResult | None = None
