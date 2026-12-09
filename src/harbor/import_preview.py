import json
from hashlib import sha256
from typing import Final
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.database import now
from harbor.import_contracts import ImportBatch, ImportMapping
from harbor.import_rows import ImportBatchRow
from harbor.ontograph_seed import MAPPING_VERSION, build_seed
from harbor.ontograph_seed_schema import TABLE_MAP, adopt_existing_types
from harbor.ontograph_seed_source import SourceError, SourceSnapshot
from harbor.ontology import OntologyError
from harbor.schemas import Workspace
from harbor.store import graph_is_empty

WARNINGS: Final = (
    "Synthetic seed export of old Ontograph. "
    "Allegations and risk labels are not reviewed findings.",
    "Original reports and PDFs are absent. "
    "Text artifacts contain only the 25 exported Text contents.",
    "Every value keeps its data source: one of 7 agencies, one of 7 text categories, "
    "or Ontograph seed for the export's own columns.",
    "Teams read seeded values only through the data sources an admin grants them.",
    "Five upstream Case records map to case_record objects.",
    "Realistic names and locations may collide with real people. "
    "Review before any public demonstration.",
)


def fingerprint(workspace: Workspace) -> str:
    data = workspace.model_dump(mode="json")
    if workspace.ontology is not None:
        data["ontology"] = {
            key: sorted(value, key=lambda item: str(item["id"]))
            for key, value in workspace.ontology.model_dump(mode="json").items()
        }
    return sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def source_changes(previous: SourceSnapshot, current: SourceSnapshot) -> list[str]:
    before = {(r.table, str(r.values.get("id"))): r.values for r in previous.rows}
    after = {(r.table, str(r.values.get("id"))): r.values for r in current.rows}
    changes = []
    for key in sorted(before.keys() | after.keys()):
        if key not in before:
            changes.append(f"Added {key[0]}/{key[1]}")
        elif key not in after:
            changes.append(f"Removed {key[0]}/{key[1]}")
        else:
            for field in sorted(before[key].keys() | after[key].keys()):
                if before[key].get(field) != after[key].get(field):
                    changes.append(
                        f"Changed {key[0]}/{key[1]}.{field}: "
                        f"{json.dumps(before[key].get(field), ensure_ascii=False)} → "
                        f"{json.dumps(after[key].get(field), ensure_ascii=False)}"
                    )
    return changes


async def stage_import(
    session: AsyncSession, workspace: Workspace, source: SourceSnapshot, actor: str
) -> ImportBatch:
    rows = list(await session.scalars(select(ImportBatchRow)))
    for row in rows:
        batch = ImportBatch.model_validate_json(row.payload_json)
        if (
            batch.source_sha256 == source.sha256
            and batch.mapping_version == MAPPING_VERSION
            and (batch.status == "approved" or batch.expected_version == workspace.meta.version)
        ):
            return batch
    errors: list[str] = []
    try:
        seed = build_seed(source)
        candidate = adopt_existing_types(seed.workspace, workspace.ontology)
        counts = {
            "objects": len(candidate.ontology.objects) if candidate.ontology else 0,
            "links": len(candidate.ontology.links) if candidate.ontology else 0,
            "assertions": len(candidate.ontology.assertions) if candidate.ontology else 0,
            "values": seed.counts.values,
            "link_types": len(candidate.ontology.link_types) if candidate.ontology else 0,
            "text_artifacts": sum(r.table == "texts" for r in source.rows),
            "source_rows": len(source.rows),
            "evidence_artifacts": len(candidate.evidence),
            "accounted_fields": sum(len(r.values) for r in source.rows),
            "sources": seed.counts.sources,
        }
    except (OntologyError, SourceError) as exc:
        errors.append(str(exc))
        counts = {"source_rows": len(source.rows)}
    changes = []
    for row in rows:
        batch = ImportBatch.model_validate_json(row.payload_json)
        if batch.status == "approved":
            changes = source_changes(SourceSnapshot.model_validate_json(row.source_json), source)
            errors.append(
                "A dataset is already approved. Review the diff; "
                "version replacement is not enabled."
            )
            break
    if not await graph_is_empty(session):
        errors.append(
            "Destination must be an empty graph; existing records will not be overwritten."
        )
    tables = sorted({r.table for r in source.rows})
    batch = ImportBatch(
        id=str(uuid4()),
        status="blocked" if errors else "ready",
        source_sha256=source.sha256,
        expected_version=workspace.meta.version,
        counts=counts,
        mappings=[
            ImportMapping(
                table=table,
                object_type=TABLE_MAP.get(table),
                columns=sorted({k for r in source.rows if r.table == table for k in r.values}),
            )
            for table in tables
        ],
        errors=errors,
        changes=changes,
        created_at=now().isoformat(),
        created_by=actor,
        mapping_version=MAPPING_VERSION,
        warnings=list(WARNINGS),
    )
    session.add(
        ImportBatchRow(
            id=batch.id,
            source_sha256=source.sha256,
            mapping_version=batch.mapping_version,
            expected_version=batch.expected_version,
            payload_json=batch.model_dump_json(),
            source_json=source.model_dump_json(),
        )
    )
    return batch
