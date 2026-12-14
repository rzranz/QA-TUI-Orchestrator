from typing import Literal
from pydantic import BaseModel, Field

TestStatus = Literal["Pass", "Fail", "Blocked", "Pending"]
SeverityLevel = Literal["High", "Medium", "Low"]
AuthMode = Literal["guest", "authenticated"]
SourceType = Literal["Recon", "Manual", "AI Draft", "Custom API", "Custom UI"]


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
    pages: list[PageFinding] = Field(default_factory=list)
    test_cases: list[TestCaseItem] = Field(default_factory=list)
    bugs: list[BugItem] = Field(default_factory=list)
    performance: PerformanceResult | None = None
