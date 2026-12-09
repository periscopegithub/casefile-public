import json
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from typing import Any, Final

from fastapi import HTTPException
from sqlalchemy import Select, String, any_, bindparam, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from harbor.database import EvidenceRow
from harbor.dataset_apply import stable_id
from harbor.dataset_contracts import (
    Dataset,
    DatasetIdentity,
    DatasetRevision,
    DatasetUpload,
    RecordChange,
)
from harbor.dataset_records import IngestionSession
from harbor.dataset_rows import DatasetIdentityRow, DatasetRevisionRow, DatasetUploadRow
from harbor.import_rows import ImportBatchRow
from harbor.join_contracts import ReferenceSnapshot
from harbor.ontology_contracts import NAME_KEY
from harbor.ontology_rows import AssertionRow, LinkRow, ObjectRow
from harbor.ontology_writes import canonical
from harbor.source_policy import Visibility, import_sources, read_links, upload_visible

STATUSES = ("new", "unchanged", "changed", "missing")
DISPLAY_NAME: Final = "$display_name"


@dataclass(frozen=True)
class HiddenRows:
    """Rows of one upload whose evidence comes from a data source the reader can't read."""

    evidence: frozenset[str] = frozenset()
    locators: frozenset[str] = frozenset()

    def __bool__(self) -> bool:
        return bool(self.evidence)

    def row_hidden(self, revision_id: str, source_id: str | None) -> bool:
        return (
            source_id is not None and stable_id(revision_id, source_id, "source") in self.evidence
        )


async def hidden_among(
    session: AsyncSession,
    table: Any,
    visible: Callable[[Select[Any], Any], Select[Any]],
    ids: Collection[str],
) -> set[str]:
    """The listed rows that exist and that the reader can't see."""
    shown = aliased(table)
    return set(
        await session.scalars(
            select(table.id).where(
                table.id.in_(ids), table.id.not_in(visible(select(shown.id), shown))
            )
        )
    )


async def upload_hidden_rows(
    session: AsyncSession, visibility: Visibility, upload_id: str
) -> HiddenRows:
    """The rows the upload's own approved revisions recorded in a source the reader can't read.
    Another upload of the same bytes holds its own copy of each row, so it hides nothing here."""
    if visibility.readable is None:
        return HiddenRows()
    revisions = await session.scalars(
        select(DatasetRevisionRow.payload_json).where(DatasetRevisionRow.upload_id == upload_id)
    )
    own = sorted(
        {
            stable_id(revision.id, change.source_id, "source")
            for revision in map(DatasetRevision.model_validate_json, revisions)
            if revision.status == "approved"
            for change in revision.changes
            if change.status in {"new", "changed"}
        }
    )
    if not own:
        return HiddenRows()
    shown = aliased(EvidenceRow)
    rows = await session.execute(
        select(EvidenceRow.id, EvidenceRow.payload_json).where(
            EvidenceRow.id == any_(bindparam(None, own, type_=ARRAY(String))),
            EvidenceRow.id.not_in(visibility.evidence(select(shown.id), shown)),
        )
    )
    hidden = rows.tuples().all()
    return HiddenRows(
        frozenset(i for i, _ in hidden), frozenset(json.loads(p)["locator"] for _, p in hidden)
    )


async def hidden_rows(scope: IngestionSession, upload_id: str) -> HiddenRows:
    return await upload_hidden_rows(scope.session, scope.visibility, upload_id)


async def upload_row(scope: IngestionSession, upload_id: str) -> DatasetUploadRow | None:
    if not await upload_visible(scope, upload_id):
        return None
    return await scope.session.get(DatasetUploadRow, upload_id)


def without_upload_rows(upload: DatasetUpload, hidden: HiddenRows) -> DatasetUpload:
    if not hidden:
        return upload
    return upload.model_copy(
        update={
            "row_count": upload.row_count - len(hidden.locators),
            "sample_rows": [r for r in upload.sample_rows if r.locator not in hidden.locators],
        }
    )


def recounted(counts: dict[str, int], changes: list[RecordChange]) -> dict[str, int]:
    return {
        **counts,
        **{
            status: sum(c.status == status for c in changes)
            for status in STATUSES
            if status in counts
        },
    }


def without_revision_rows(revision: DatasetRevision, hidden: HiddenRows) -> DatasetRevision:
    """Leave out the hidden rows and recount what remains, as if they were never uploaded."""
    if not hidden:
        return revision
    changes = [c for c in revision.changes if not hidden.row_hidden(revision.id, c.source_id)]
    report = revision.quality_report
    if report is not None:
        report = report.model_copy(
            update={
                "results": tuple(
                    result.model_copy(
                        update={
                            "affected_rows": tuple(
                                row
                                for row in result.affected_rows
                                if row.locator not in hidden.locators
                                and not hidden.row_hidden(revision.id, row.source_id)
                            )
                        }
                    )
                    for result in report.results
                )
            }
        )
    return revision.model_copy(
        update={
            "changes": changes,
            "counts": recounted(revision.counts, changes),
            "transformed_sample_rows": [
                r for r in revision.transformed_sample_rows if r.locator not in hidden.locators
            ],
            "quality_report": report,
        }
    )


async def with_readable_priors(
    scope: IngestionSession, revision: DatasetRevision
) -> DatasetRevision:
    """Each change keeps its earlier side (its record, an earlier value, a missing row) only as far
    as the reader reads it: a row whose record she can't see is new to her, and an earlier value is
    left out unless one of the record's values she reads holds it (a candidate, a link property, or
    the record's dataset identity, as her dataset history shows it)."""
    visibility, session = scope.visibility, scope.session
    named = {c.record_id for c in revision.changes if c.record_id}
    if visibility.readable is None or not named:
        return revision
    objects = set(
        await session.scalars(
            visibility.objects(select(ObjectRow.id).where(ObjectRow.id.in_(named)))
        )
    )
    links = await read_links(
        session, visibility, visibility.links(select(LinkRow).where(LinkRow.id.in_(named)))
    )
    values = (
        await session.execute(
            visibility.assertions(
                select(
                    AssertionRow.object_id,
                    AssertionRow.property_name,
                    AssertionRow.payload["value"],
                ).where(AssertionRow.object_id.in_(objects))
            )
        )
        if objects
        else None
    )
    held = {
        (owner, DISPLAY_NAME if key == NAME_KEY else key, canonical(value))
        for owner, key, value in (values.tuples() if values is not None else ())
    } | {
        (link.id, key, canonical(value)) for link in links for key, value in link.properties.items()
    }
    seen = objects | {link.id for link in links}
    if seen:
        stored = await session.scalars(
            select(DatasetIdentityRow.payload_json).where(
                DatasetIdentityRow.dataset_id == revision.dataset_id,
                DatasetIdentityRow.record_id.in_(seen),
            )
        )
        identities = await readable_identities(
            scope, [DatasetIdentity.model_validate_json(payload) for payload in stored]
        )
        held |= {
            (identity.record_id, key, canonical(value))
            for identity in identities
            for key, value in {
                DISPLAY_NAME: identity.record.name,
                **identity.record.properties,
            }.items()
        }
    changes: list[RecordChange] = []
    for change in revision.changes:
        if change.record_id is None:
            changes.append(change)
        elif change.record_id not in seen:
            if change.status != "missing":
                changes.append(RecordChange(source_id=change.source_id, status="new"))
        else:
            fields = [
                f
                for f in change.fields
                if not f.before_present or (change.record_id, f.field, canonical(f.before)) in held
            ]
            status = "unchanged" if change.status == "changed" and not fields else change.status
            changes.append(change.model_copy(update={"fields": fields, "status": status}))
    return revision.model_copy(
        update={"changes": changes, "counts": recounted(revision.counts, changes)}
    )


async def revision_visible(
    session: AsyncSession, visibility: Visibility, revision: DatasetRevision
) -> bool:
    """Whether the reader sees the revision at all: its upload, and every reference row it
    joined against. readable_revision returns None exactly when this is False."""
    upload = await session.get(DatasetUploadRow, revision.upload_id)
    if upload is None or not visibility.reads(upload.data_source_id):
        return False
    return await joined_visible_to(session, visibility, revision)


async def readable_revision(
    scope: IngestionSession, revision: DatasetRevision
) -> DatasetRevision | None:
    if not await revision_visible(scope.session, scope.visibility, revision):
        return None
    rows = without_revision_rows(revision, await hidden_rows(scope, revision.upload_id))
    return await with_readable_priors(scope, rows)


async def reference_upload_visible(
    session: AsyncSession, visibility: Visibility, upload_id: str
) -> bool:
    """A join reads every reference row, so the reader must see the whole reference."""
    upload = await session.get(DatasetUploadRow, upload_id)
    if upload is None or not visibility.reads(upload.data_source_id):
        return False
    return not await upload_hidden_rows(session, visibility, upload_id)


async def joined_visible_to(
    session: AsyncSession, visibility: Visibility, revision: DatasetRevision
) -> bool:
    manifest = revision.reference_manifest
    if manifest is None or visibility.readable is None:
        return True
    row = await session.get(DatasetRevisionRow, manifest.revision_id)
    if row is None:
        return False
    return await reference_upload_visible(session, visibility, row.upload_id)


async def joined_visible(scope: IngestionSession, revision: DatasetRevision) -> bool:
    """Whether the viewer may see every reference row this revision joined against."""
    return await joined_visible_to(scope.session, scope.visibility, revision)


Walked = tuple[str, int, str, dict[str, str]]


def evidence_walk(
    revisions: Iterable[Walked], revision_id: str, source_ids: Collection[str] | None
) -> set[tuple[str, str]]:
    """(revision id, row source id) of each named row's evidence as of the cited revision: the
    newest approved revision at or before it that wrote the row (new or changed). None names
    every row present then."""
    ordered = sorted(revisions, key=lambda r: r[1])
    cited = next((number for rid, number, _, _ in ordered if rid == revision_id), None)
    if cited is None:
        return set()
    status: dict[str, str] = {}
    written: dict[str, str] = {}
    for rid, number, state, changes in ordered:
        if number > cited or state != "approved":
            continue
        for source_id, change in changes.items():
            status[source_id] = change
            if change in {"new", "changed"}:
                written[source_id] = rid
    wanted = (
        {s for s, change in status.items() if change != "missing"}
        if source_ids is None
        else set(source_ids)
    )
    return {(written[s], s) for s in wanted if s in written}


async def row_evidence_ids(
    session: AsyncSession, rows: Iterable[tuple[str, str, Collection[str] | None]]
) -> set[str]:
    """The current evidence id of every named dataset row (dataset, cited revision, source ids;
    None for every row present at that revision)."""
    named = list(rows)
    datasets = {dataset_id for dataset_id, _, _ in named}
    if not datasets:
        return set()
    found = await session.execute(
        select(
            DatasetRevisionRow.dataset_id,
            DatasetRevisionRow.id,
            DatasetRevisionRow.number,
            DatasetRevisionRow.payload_json,
        ).where(DatasetRevisionRow.dataset_id.in_(datasets))
    )
    walked: dict[str, list[Walked]] = {}
    for dataset_id, revision_id, number, payload in found.tuples():
        revision = DatasetRevision.model_validate_json(payload)
        changes = {c.source_id: c.status for c in revision.changes}
        walked.setdefault(dataset_id, []).append((revision_id, number, revision.status, changes))
    return {
        stable_id(revision_id, source_id, "source")
        for dataset_id, cited, source_ids in named
        for revision_id, source_id in evidence_walk(walked.get(dataset_id, []), cited, source_ids)
    }


async def require_revision(scope: IngestionSession, revision: DatasetRevision) -> DatasetRevision:
    readable = await readable_revision(scope, revision)
    if readable is None:
        raise HTTPException(404, "Revision not found")
    return readable


async def require_upload(scope: IngestionSession, dataset: Dataset, upload_id: str) -> None:
    row = await upload_row(scope, upload_id)
    if row is None or row.dataset_id != dataset.id:
        raise HTTPException(404, "Upload not found")


async def readable_identities(
    scope: IngestionSession, values: list[DatasetIdentity]
) -> list[DatasetIdentity]:
    if scope.visibility.readable is None:
        return values
    visibility, session = scope.visibility, scope.session
    records = {v.record_id for v in values}
    evidence = {stable_id(v.revision_id, v.source_id, "source") for v in values}
    hidden_records = await hidden_among(
        session, ObjectRow, visibility.objects, records
    ) | await hidden_among(session, LinkRow, visibility.links, records)
    hidden_evidence = await hidden_among(session, EvidenceRow, visibility.evidence, evidence)
    return [
        v
        for v in values
        if v.record_id not in hidden_records
        and stable_id(v.revision_id, v.source_id, "source") not in hidden_evidence
    ]


async def readable_reference(
    scope: IngestionSession, revision: DatasetRevision, snapshot: ReferenceSnapshot
) -> int | None:
    """The reference's visible row count, or None when its upload is hidden."""
    upload = await upload_row(scope, revision.upload_id)
    if upload is None:
        return None
    hidden = await hidden_rows(scope, upload.id)
    return sum(row.locator not in hidden.locators for row in snapshot.rows)


async def import_visible(
    session: AsyncSession, visibility: Visibility, batch: ImportBatchRow
) -> bool:
    return visibility.readable is None or visibility.allows(await import_sources(session, batch))
