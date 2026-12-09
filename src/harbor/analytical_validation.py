import re
from collections.abc import Collection
from typing import Final

from pydantic import JsonValue

from harbor.analytical_contracts import (
    AnalyticalClaim,
    AnalyticalContext,
    AnalyticalReference,
    AnalyticalResult,
    AnalyticalToolCall,
    ComparisonReference,
    ModelAnswer,
    SummaryReference,
)
from harbor.inference import InferenceUnavailable

NUMERAL: Final = re.compile(r"\d(?:[\d.,:/+\-]*\d)?")


def numeral_tokens(text: str) -> set[str]:
    return {found[0] for found in NUMERAL.finditer(text)}


def numerals_allowed(text: str, allowed: Collection[str]) -> bool:
    # D12: a numeral in prose must appear verbatim in the turn's tool outputs or resolved view
    # text; any numeric character the pattern does not match is refused as before.
    if any(found[0] not in allowed for found in NUMERAL.finditer(text)):
        return False
    return not any(character.isnumeric() for character in NUMERAL.sub("", text))


def shown(citation: str) -> str:
    # Rejected citations are model-written, so they are recorded as one bounded printable line.
    line = " ".join("".join(c if c.isprintable() else " " for c in citation).split())
    return line if len(line) <= 80 else f"{line[:79]}…"


def rejected_marker(
    problem: str, marker: str, retrieved: dict[str, AnalyticalReference], cited: set[str]
) -> InferenceUnavailable:
    status = (
        "cited by another claim"
        if marker in cited
        else "retrieved but not cited by any claim"
        if marker in retrieved
        else "not a retrieved reference"
    )
    return InferenceUnavailable(f"{problem}: [[{shown(marker)}]] ({status})")


def validate_answer(
    answer: ModelAnswer,
    retrieved: dict[str, AnalyticalReference],
    context: AnalyticalContext | None = None,
    *,
    numerals: frozenset[str] = frozenset(),
) -> AnalyticalResult:
    context = context or AnalyticalContext()
    cited = {ref for claim in answer.claims for ref in claim.reference_ids}
    unretrieved = [ref for c in answer.claims for ref in c.reference_ids if ref not in retrieved]
    if unretrieved:
        raise InferenceUnavailable(
            f'Answer contains a reference that was not retrieved: "{shown(unretrieved[0])}"'
        )
    if not answer.abstained and not answer.claims:
        raise InferenceUnavailable("An answer without supporting references must abstain")
    for claim in answer.claims:
        markers = re.findall(r"\[\[([^\[\]]+)\]\]", claim.interpretation)
        stray = [marker for marker in markers if marker not in claim.reference_ids]
        if stray:
            raise rejected_marker(
                "Inline reference is not attached to this claim", stray[0], retrieved, cited
            )
    references = tuple(retrieved[ref] for ref in sorted(cited))
    quantitative = [r for r in references if isinstance(r, (SummaryReference, ComparisonReference))]
    texts = [
        answer.interpretation,
        *answer.limitations,
        *(claim.interpretation for claim in answer.claims),
    ]
    for value in texts:
        markers = re.findall(r"\[\[([^\[\]]+)\]\]", value)
        unsupported = [marker for marker in markers if marker not in cited]
        if unsupported:
            raise rejected_marker(
                "Answer contains an unsupported inline reference", unsupported[0], retrieved, cited
            )
        # Calculated answers keep model text only as a words-only interpretation (below), so
        # only displayed prose is digit-checked here.
        prose = re.sub(r"\[\[[^\[\]]+\]\]", "", value)
        if not quantitative and not numerals_allowed(prose, numerals):
            raise InferenceUnavailable(
                "Numeric assertions must use retrieved reference markers, not generated numbers"
            )
    if quantitative:
        claims = tuple(
            quantitative_claim(r, context)
            if isinstance(r, (SummaryReference, ComparisonReference))
            else AnalyticalClaim(
                interpretation=f"Retrieved supporting source: [[{r.id}]].", reference_ids=(r.id,)
            )
            for r in references
        )
        if len(claims) > 12:
            raise InferenceUnavailable("Too many quantitative claims; narrow the question")
        fixed = (
            "Insufficient evidence to answer the question. "
            "Cited calculated results are provided only as context."
            if answer.abstained
            else "Calculated results from the cited published runs are shown below."
        )
        words = answer.interpretation.strip()
        words_only = (
            bool(words)
            and "[[" not in words
            and not any(character.isnumeric() for character in words)
            and len(words) + len(fixed) < 3000
        )
        answer = ModelAnswer(
            interpretation=f"{words} {fixed}" if words_only else fixed,
            claims=claims,
            limitations=(
                "Run labels and quantitative statements are generated from stored references. "
                "Selection order does not establish publication chronology.",
                "Only cited groups are represented; tool results may be paginated. "
                "These calculations do not establish causes or independently verified facts.",
            ),
            abstained=answer.abstained,
            next_steps=answer.next_steps,
        )
    return AnalyticalResult(**answer.model_dump(), references=references)


def run_label(summary_id: str, run_id: str, context: AnalyticalContext) -> str:
    for label, pinned in zip(("A", "B"), context.runs, strict=False):
        if (summary_id, run_id) == (pinned.summary_id, pinned.run_id):
            return f"Selected run {label} · Published run {run_id}"
    if context.runs:
        raise InferenceUnavailable("Quantitative reference is outside the pinned runs")
    return f"Published run {run_id}"


def quantitative_claim(
    reference: SummaryReference | ComparisonReference,
    context: AnalyticalContext,
) -> AnalyticalClaim:
    if isinstance(reference, SummaryReference):
        label = run_label(reference.summary_id, reference.run_id, context)
        text = (
            f"{label}; input revision {reference.input_revision_id}; "
            f"group index {reference.group_index}; {reference.measure}: [[{reference.id}]]."
        )
    else:
        first = run_label(reference.summary_id, reference.earlier_run_id, context)
        second = run_label(reference.summary_id, reference.later_run_id, context)
        if len(context.runs) == 2 and (reference.earlier_run_id, reference.later_run_id) != tuple(
            r.run_id for r in context.runs
        ):
            raise InferenceUnavailable("Comparison direction differs from the selected order")
        text = f"Comparison from {first} to {second}; {reference.measure}: [[{reference.id}]]."
    return AnalyticalClaim(interpretation=text, reference_ids=(reference.id,))


CALCULATED_TOOLS: Final = frozenset({"inspect_summary", "contributions", "compare_summaries"})


def validate_tool_scope(
    call: AnalyticalToolCall, context: AnalyticalContext, pinned_scope: bool = False
) -> None:
    if not context.runs:
        return
    if call.tool not in CALCULATED_TOOLS and not pinned_scope:
        runs = {pinned.run_id for pinned in context.runs}
        summaries = {pinned.summary_id for pinned in context.runs}
        if (
            (call.run_id and call.run_id not in runs)
            or (call.other_run_id and call.other_run_id not in runs)
            or (call.summary_id and call.summary_id not in summaries)
        ):
            raise InferenceUnavailable("Quantitative reference is outside the pinned runs")
        return
    run_label(call.summary_id, call.run_id, context)
    if call.other_run_id and call.other_run_id not in {pinned.run_id for pinned in context.runs}:
        raise InferenceUnavailable("Quantitative reference is outside the pinned runs")
    if call.tool == "compare_summaries":
        if len(context.runs) != 2 or (call.run_id, call.other_run_id) != tuple(
            r.run_id for r in context.runs
        ):
            raise InferenceUnavailable("Comparison must use the explicitly selected run order")


DEFAULT_TOOLS: Final = (
    "search_evidence",
    "inspect_object",
    "list_summaries",
    "inspect_summary",
    "contributions",
    "compare_summaries",
)


def tool_parameters(
    context: AnalyticalContext,
    measures: tuple[str, ...] = (),
    tools: tuple[str, ...] = DEFAULT_TOOLS,
) -> dict[str, JsonValue]:
    schema = AnalyticalToolCall.model_json_schema()
    properties = schema["properties"]
    if "query_objects" not in tools:
        properties.pop("object_set")
    if "analyze_path" not in tools and "compare_objects" not in tools:
        properties.pop("other_object_id")
    if "analyze_path" not in tools:
        properties.pop("max_hops")
        properties.pop("follow_direction")
    if "suggest_graph_view" not in tools:
        properties.pop("object_ids")
    properties["tool"] = {"enum": list(tools), "title": "Tool", "type": "string"}
    if context.runs:
        properties["summary_id"]["enum"] = sorted({r.summary_id for r in context.runs})
        properties["summary_id"]["description"] = "The pinned summary; used when omitted."
        for field in ("run_id", "other_run_id"):
            properties[field]["enum"] = [r.run_id for r in context.runs]
            properties[field]["description"] = "Copy an exact pinned run identifier from this enum."
        if len(context.runs) == 2:
            properties["other_run_id"]["enum"] = [context.runs[1].run_id]
            properties["other_run_id"]["description"] = (
                "Selection B; compare_summaries compares run_id (selection A) to it."
            )
        if measures:
            properties["measure"]["enum"] = ["", *measures]
            properties["measure"]["description"] = (
                "Copy an exact pinned measure name from this enum; empty means every measure."
            )
    return schema
