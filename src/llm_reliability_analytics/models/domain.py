import json
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, computed_field


class DifficultyLevel(str, Enum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"


class OracleType(str, Enum):
    EXACT_MATCH = "exact_match"
    SEMANTIC_MATCH = "semantic_match"
    CUSTOM = "custom"
    REGEX_MATCH = "regex_match"
    KEYWORD_MATCH = "keyword_match"
    NUMERIC_TOLERANCE = "numeric_tolerance"
    JSON_SCHEMA = "json_schema"
    WORD_OVERLAP = "word_overlap"
    SEMANTIC_SIMILARITY = "semantic_similarity"
    COMPOSITE_RULE = "composite_rule"


class RunStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class TestSource(str, Enum):
    REGRESSION = "regression"
    TRACE_REPLAY = "trace_replay"
    ADVERSARIAL = "adversarial"
    SYNTHETIC = "synthetic"


class EvaluationMode(str, Enum):
    REGRESSION = "regression"
    EXPLORATORY = "exploratory"
    ADVERSARIAL = "adversarial"
    TRACE_REPLAY = "trace_replay"


class ErrorTaxonomy(str, Enum):
    NONE = "none"
    RUNTIME = "runtime"
    ORACLE = "oracle"
    VALIDATION = "validation"
    PARSING = "parsing"
    TIMEOUT = "timeout"
    UNKNOWN = "unknown"


class Provenance(BaseModel):
    """Where an imported case came from."""

    kind: Literal["trace"]
    ref: str
    model: str | None = None


class TestCase(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    test_source: TestSource = TestSource.REGRESSION
    dataset_version: str = "v1"
    category: str
    difficulty: DifficultyLevel | None = None  # stored only; no metric reads it
    prompt: str
    expected_answer: str
    oracle_type: OracleType
    metadata: dict[str, Any] = Field(default_factory=dict)
    status: Literal["draft", "approved", "archived"] | None = None
    provenance: Provenance | None = None


class TestRun(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    name: str
    model_name: str
    provider: str = "local"
    model_version: str = "n/a"
    dataset_version: str = "v1"
    evaluation_mode: EvaluationMode = EvaluationMode.REGRESSION
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    temperature: float = 0.0
    max_output_tokens: int = Field(default=128, ge=1)
    repeat_count: int = Field(default=1, ge=1)
    mode: str = "mock"
    notes: str = ""
    status: RunStatus = RunStatus.PENDING
    started_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    finished_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class TestResult(BaseModel):
    run_id: str
    test_case_id: str
    attempt_index: int = Field(default=1, ge=1)
    category: str | None = None
    test_source: str | None = None
    oracle_type: str | None = None
    dataset_version: str | None = None
    prompt: str | None = None
    expected_answer: str | None = None
    normalized_output: str | None = None
    actual_answer: str | None = None
    expected_answer_normalized: str | None = None
    is_correct: bool
    score: float = Field(ge=0.0, le=1.0)
    latency_ms: float = Field(ge=0.0)
    latency_source: str = "measured"
    error_type: str | None = None
    explanation: str | None = None
    oracle_details_json: str | None = None
    error_taxonomy: ErrorTaxonomy = ErrorTaxonomy.NONE
    critical_error_flag: bool = False
    target_result_json: str | None = Field(default=None, exclude=True)

    @property
    def call_failed(self) -> bool:
        """The target gave no answer, so nothing was graded."""
        return self.error_type is not None and json.loads(self.oracle_details_json or "{}").get("reason") == "model_generation_error"

    # Published names of the two stored answers, kept for run.json and API readers.
    @computed_field
    @property
    def raw_output(self) -> str | None:
        return self.actual_answer

    @computed_field
    @property
    def actual_answer_normalized(self) -> str | None:
        return self.normalized_output

    @computed_field
    @property
    def normalized_answer(self) -> str | None:
        return self.normalized_output


class CategoryLevelReport(BaseModel):
    category: str
    total_test_cases: int = Field(ge=0)
    passed: int = Field(ge=0)
    failed: int = Field(ge=0)
    accuracy: float = Field(ge=0.0, le=1.0)
    average_latency_ms: float = Field(ge=0.0)


