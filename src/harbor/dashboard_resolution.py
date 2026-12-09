from decimal import Decimal, InvalidOperation
from typing import Final, assert_never

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from harbor.dashboard_contracts import (
    DashboardPanel,
    DashboardVersion,
    GraphLinkPanel,
    ResolvedDashboardPanel,
    SummaryBarPanel,
    SummaryTablePanel,
)
from harbor.dataset_records import IngestionSession
from harbor.ontology_rows import ObjectRow
from harbor.summary_contracts import (
    CountMeasure,
    Summary,
    SummaryVersion,
    SumMeasure,
    currency_property,
)
from harbor.summary_review import publication_sha256
from harbor.summary_rows import SummaryRow, SummaryRunRow, SummaryVersionRow
from harbor.summary_run_contracts import SummaryRun, canonical_sha256
from harbor.summary_store import run_contract
from harbor.summary_visibility import run_visible

UNAVAILABLE_MESSAGE: Final = "Panel reference is unavailable"


def validate_bar_reference(
    panel: SummaryBarPanel, definition: SummaryVersion, run: SummaryRun
) -> None:
    """Validate a chart selection against its pinned definition and published result."""
    measure = next((item for item in definition.measures if item.name == panel.measure), None)
    if measure is None or run.result is None:
        raise ValueError(UNAVAILABLE_MESSAGE)
    match measure:
        case CountMeasure():
            currency = None
        case SumMeasure():
            currency = currency_property(measure) or (
                "currency" if "currency" in definition.group_by else None
            )
        case unreachable:
            assert_never(unreachable)
    if currency is None:
        if panel.currency is not None:
            raise ValueError(UNAVAILABLE_MESSAGE)
        groups = run.result.groups
    else:
        if panel.currency is None:
            raise ValueError(UNAVAILABLE_MESSAGE)
        groups = tuple(
            group
            for group in run.result.groups
            if any(
                key.property == currency and key.kind == "string" and key.value == panel.currency
                for key in group.keys
            )
        )
        if not groups:
            raise ValueError(UNAVAILABLE_MESSAGE)
    for group in groups:
        result = next((item for item in group.measures if item.name == panel.measure), None)
        if result is None or result.op != measure.op:
            raise ValueError(UNAVAILABLE_MESSAGE)
        if result.value is not None:
            try:
                finite = Decimal(result.value).is_finite()
            except InvalidOperation as exc:
                raise ValueError(UNAVAILABLE_MESSAGE) from exc
            if not finite:
                raise ValueError(UNAVAILABLE_MESSAGE)


async def published_reference(
    scope: IngestionSession, panel: SummaryTablePanel | SummaryBarPanel
) -> tuple[SummaryRun, SummaryVersion] | None:
    """Resolve only consistent, published summary references."""
    summary_row = await scope.session.get(SummaryRow, panel.summary_id)
    run_row = await scope.session.get(SummaryRunRow, panel.run_id)
    if summary_row is None or run_row is None or run_row.summary_id != panel.summary_id:
        return None
    try:
        summary = Summary.model_validate_json(summary_row.payload_json)
        run = await run_contract(scope, run_row)
        if not await run_visible(scope, run):
            return None
        if (
            summary.id != panel.summary_id
            or run.status != "published"
            or run.result is None
            or run.errors
            or run.reviewed_at is None
            or run.applied_version is None
            or run.publication_id is None
        ):
            return None
        row = await scope.session.get(SummaryVersionRow, (panel.summary_id, run.definition_version))
        if row is None:
            return None
        definition = SummaryVersion.model_validate_json(row.payload_json)
        if (
            (definition.summary_id, definition.version)
            != (panel.summary_id, run.definition_version)
            or definition.dataset_id != run.dataset_id
            or definition.engine_version != run.engine_version
            or run.result.engine_version != run.engine_version
            or run.result.result_sha256 != run.result_sha256
            or run.result.lineage_sha256 != run.lineage_sha256
            or str(definition.request_id) != row.request_id
            or canonical_sha256(definition.model_dump(mode="json")) != run.definition_sha256
        ):
            return None
        publication = await scope.session.get(SummaryRunRow, run.publication_id)
        if (
            publication is None
            or publication.summary_id != panel.summary_id
            or publication.publication_sha256 != publication_sha256(run)
        ):
            return None
        return run, definition
    except (ValidationError, HTTPException):
        return None


async def graph_present(scope: IngestionSession, panel: GraphLinkPanel) -> frozenset[str]:
    ids = {node.id for node in panel.state.nodes}
    statement = select(ObjectRow.id).where(ObjectRow.id.in_(ids))
    return frozenset(await scope.session.scalars(scope.visibility.objects(statement)))


async def graph_missing(scope: IngestionSession, panel: GraphLinkPanel) -> frozenset[str]:
    """Nodes the saver can't see, hidden and unknown alike."""
    return frozenset(node.id for node in panel.state.nodes) - await graph_present(scope, panel)


async def resolve_panel(scope: IngestionSession, panel: DashboardPanel) -> ResolvedDashboardPanel:
    unavailable = ResolvedDashboardPanel(
        panel_id=panel.id, status="unavailable", message=UNAVAILABLE_MESSAGE
    )
    match panel:
        case GraphLinkPanel():
            present = await graph_present(scope, panel)
            graph = panel.state.model_copy(
                update={
                    "nodes": [node for node in panel.state.nodes if node.id in present],
                    "hidden_ids": [i for i in panel.state.hidden_ids if i in present],
                }
            )
            return ResolvedDashboardPanel(
                panel_id=panel.id,
                status="available" if present else "unavailable",
                message=None if present else UNAVAILABLE_MESSAGE,
                graph=graph,
            )
        case SummaryTablePanel() | SummaryBarPanel():
            reference = await published_reference(scope, panel)
            if reference is None:
                return unavailable
            run, definition = reference
            match panel:
                case SummaryBarPanel():
                    try:
                        validate_bar_reference(panel, definition, run)
                    except ValueError:
                        return unavailable
                case SummaryTablePanel():
                    pass
                case unreachable:
                    assert_never(unreachable)
            newer: list[SummaryRun] = []
            for row in await scope.session.scalars(
                select(SummaryRunRow).where(SummaryRunRow.summary_id == panel.summary_id)
            ):
                candidate = panel.model_copy(update={"run_id": row.id})
                resolved = await published_reference(scope, candidate)
                if resolved is not None and resolved[0].publication_id != run.publication_id:
                    value = resolved[0]
                    if publication_order(value) > publication_order(run):
                        newer.append(value)
            latest = max(newer, key=publication_order, default=None)
            return ResolvedDashboardPanel(
                panel_id=panel.id,
                status="available",
                run=run,
                definition=definition,
                newer_run_id=latest.id if latest else None,
            )
        case unreachable:
            assert_never(unreachable)


def publication_order(run: SummaryRun) -> tuple[int, str, str]:
    return run.applied_version or 0, run.reviewed_at or "", run.id


async def validate_panels(scope: IngestionSession, panels: tuple[DashboardPanel, ...]) -> None:
    for panel in panels:
        match panel:
            case GraphLinkPanel():
                refused = not panel.state.nodes or bool(await graph_missing(scope, panel))
            case SummaryTablePanel() | SummaryBarPanel():
                refused = (await resolve_panel(scope, panel)).status != "available"
            case unreachable:
                assert_never(unreachable)
        if refused:
            raise HTTPException(422, UNAVAILABLE_MESSAGE)


async def readable_version(scope: IngestionSession, value: DashboardVersion) -> DashboardVersion:
    """The reader's projection: panels that don't resolve for her are absent (D-56)."""
    panels: list[DashboardPanel] = []
    for panel in value.panels:
        resolved = await resolve_panel(scope, panel)
        if resolved.status == "unavailable":
            continue
        match panel:
            case GraphLinkPanel():
                if resolved.graph is not None:
                    panel = panel.model_copy(update={"state": resolved.graph})
            case SummaryTablePanel() | SummaryBarPanel():
                pass
            case unreachable:
                assert_never(unreachable)
        panels.append(panel)
    return value.model_copy(update={"panels": tuple(panels)})
