from typing import Annotated, Literal, Self, TypeAlias

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from harbor.personal_reasoning import ReasoningConfiguration
from harbor.view_contracts import ViewContext


class AnalyticalContract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class PublishedRunRef(AnalyticalContract):
    summary_id: str = Field(min_length=1, max_length=80)
    run_id: str = Field(min_length=1, max_length=80)


class AnalyticalContext(AnalyticalContract):
    runs: tuple[PublishedRunRef, ...] = Field(default=(), max_length=2)

    @model_validator(mode="after")
    def unique_runs(self) -> Self:
        if len({r.run_id for r in self.runs}) != len(self.runs):
            raise ValueError("Select distinct published runs")
        if len(self.runs) == 2 and self.runs[0].summary_id != self.runs[1].summary_id:
            raise ValueError("Comparison requires runs of the same summary")
        return self


class EvidenceReference(AnalyticalContract):
    kind: Literal["evidence"] = "evidence"
    id: str
    evidence_id: str
    quote: str = Field(min_length=1, max_length=1500)
    locator: str


class SourceReference(AnalyticalContract):
    kind: Literal["source"] = "source"
    id: str
    dataset_id: str
    revision_id: str
    upload_id: str
    source_sha256: str
    row_number: int
    locator: str
    quote: str = Field(min_length=1, max_length=1500)


class SummaryReference(AnalyticalContract):
    kind: Literal["summary"] = "summary"
    id: str
    summary_id: str
    run_id: str
    input_revision_id: str
    result_sha256: str
    group_index: int = Field(ge=0)
    group_key: str
    measure: str
    value: StrictInt | StrictStr | None
    contributing_count: int = Field(ge=0)
    missing_count: int = Field(ge=0)
    null_count: int = Field(ge=0)
    unit: Literal["count", "minor_units", "numeric"] = "numeric"
    currency: str | None = None


class ComparisonReference(AnalyticalContract):
    kind: Literal["comparison"] = "comparison"
    id: str
    summary_id: str
    earlier_run_id: str
    later_run_id: str
    group_key: str
    measure: str
    earlier: StrictInt | StrictStr | None
    later: StrictInt | StrictStr | None
    difference: StrictStr | None
    change: Literal["added", "absent", "changed", "unchanged"]
    unit: Literal["count", "minor_units", "numeric"] = "numeric"
    currency: str | None = None


AnalyticalReference: TypeAlias = Annotated[
    EvidenceReference | SourceReference | SummaryReference | ComparisonReference,
    Field(discriminator="kind"),
]


class AnalyticalClaim(AnalyticalContract):
    interpretation: str = Field(min_length=1, max_length=1800)
    reference_ids: tuple[str, ...] = Field(min_length=1, max_length=12)


class NextStep(AnalyticalContract):
    # action and params stay loose here: the next-steps policy drops and counts a bad step
    # instead of failing the turn.
    label: str = Field(min_length=1, max_length=80)
    action: str = Field(min_length=1, max_length=64)
    params: dict[str, JsonValue] = Field(default_factory=dict, max_length=6)


class ModelAnswer(AnalyticalContract):
    interpretation: str = Field(max_length=3000)
    claims: tuple[AnalyticalClaim, ...] = Field(max_length=12)
    limitations: tuple[str, ...] = Field(max_length=8)
    abstained: bool
    next_steps: tuple[NextStep, ...] = Field(default=(), max_length=3, exclude_if=lambda v: v == ())


class AnalyticalResult(ModelAnswer):
    label: Literal["AI interpretation · not a reviewed finding"] = (
        "AI interpretation · not a reviewed finding"
    )
    references: tuple[AnalyticalReference, ...] = Field(max_length=96)


class AnalyticalToolCall(AnalyticalContract):
    tool: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    query: str = Field(default="", max_length=500)
    object_id: str = Field(default="", max_length=80)
    summary_id: str = Field(default="", max_length=80)
    run_id: str = Field(default="", max_length=80)
    other_run_id: str = Field(default="", max_length=80)
    group_index: int = Field(
        default=0,
        ge=0,
        le=999,
        description="Required for contributions: copy the group_index that inspect_summary "
        "shows for the intended group.",
    )
    measure: str = Field(default="", max_length=200)
    offset: int = Field(default=0, ge=0, le=2000)
    object_set: str = Field(
        default="",
        max_length=4000,
        description="Required for query_objects: an object set as a JSON string, e.g. "
        '{"kind":"base","types":["person"],"filters":[{"property":"age","op":"range","gte":30}]}; '
        "kinds are base (types, q, filters, linked_to), around (of, link_type, direction, "
        "types) and union, intersect or subtract (sets).",
    )
    # Graph-tool fields are left out at their defaults, so stored calls and traces keep their
    # form. Bounds here are loose; each tool's handler refuses values outside its own range.
    other_object_id: str = Field(
        default="",
        max_length=80,
        exclude_if=lambda v: v == "",
        description="Required for analyze_path and compare_objects: the second object's id.",
    )
    max_hops: int = Field(
        default=0,
        ge=0,
        le=99,
        exclude_if=lambda v: v == 0,
        description="analyze_path: 1-6 links; 0 means 4.",
    )
    follow_direction: bool = Field(
        default=False,
        exclude_if=lambda v: v is False,
        description="analyze_path: true follows declared link directions.",
    )
    object_ids: tuple[str, ...] = Field(
        default=(),
        max_length=50,
        exclude_if=lambda v: v == (),
        description="suggest_graph_view: 1-10 object ids to show together.",
    )

    @field_validator("object_ids")
    @classmethod
    def bounded_object_ids(cls, ids: tuple[str, ...]) -> tuple[str, ...]:
        if any(not 1 <= len(i) <= 80 for i in ids):
            raise ValueError("Each object id must be 1-80 characters")
        return ids


class AnalyticalToolResult(AnalyticalContract):
    data: JsonValue
    references: tuple[AnalyticalReference, ...] = ()
    # Evidence ids, beyond the references, that decide whether the records the result names are
    # visible. They join the turn's retrieval lineage only; no dump includes them, so the output
    # the model reads, its hash and its size check are unchanged.
    lineage: tuple[str, ...] = Field(default=(), exclude=True)


class AnalyticalToolTrace(AnalyticalContract):
    sequence: int
    call: AnalyticalToolCall
    output_sha256: str
    reference_ids: tuple[str, ...]
    tool_version: str = "analytical-tools-v1"
    outcome: Literal["started", "completed", "failed"] = "completed"
    plugin: str | None = Field(default=None, max_length=128)
    refusal: str | None = Field(default=None, max_length=200)


class AnalyticalUsage(AnalyticalContract):
    request: int
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)


class AnalyticalTrace(AnalyticalContract):
    run_id: str
    user_id: str
    model: str
    reasoning: ReasoningConfiguration | None = None
    context: AnalyticalContext
    prompt_version: str = "personal-analyst-v1"
    tools: tuple[AnalyticalToolTrace, ...] = ()
    usage: tuple[AnalyticalUsage, ...] = ()
    dispatches: int = Field(default=0, ge=0, le=4)
    outcome: Literal["queued", "running", "completed", "failed", "cancelled", "interrupted"]
    connection_generation: str
    provider: str | None = Field(default=None, max_length=128)
    view: ViewContext | None = Field(default=None, exclude_if=lambda v: v is None)
    dropped_next_steps: int = Field(default=0, ge=0, le=3, exclude_if=lambda v: v == 0)
