from dataclasses import dataclass

from harbor.dataset_contracts import ParsedUpload, SourceRow
from harbor.dataset_parser import MAX_FIELDS, MAX_ROWS, DatasetError
from harbor.join_contracts import JoinMatch, JoinRun, JoinStep, ReferenceRecord, ReferenceSnapshot
from harbor.pipeline_validation import canonical_output


@dataclass(frozen=True, slots=True)
class JoinedRows:
    rows: list[SourceRow]
    run: JoinRun


def reference_index(reference: ReferenceSnapshot, step: JoinStep) -> dict[str, ReferenceRecord]:
    if (reference.manifest.dataset_id, reference.manifest.revision_id) != (
        step.reference.dataset_id,
        step.reference.revision_id,
    ):
        raise DatasetError("Join reference does not match the pinned revision")
    if len(reference.rows) > MAX_ROWS or len(reference.fields) > MAX_FIELDS:
        raise DatasetError("Join reference exceeds row or field limits")
    if len(set(reference.fields)) != len(reference.fields):
        raise DatasetError("Join reference fields must be unique")
    if set(step.outputs) - set(reference.fields):
        raise DatasetError("Selected reference fields are unavailable")
    index: dict[str, ReferenceRecord] = {}
    for row in reference.rows:
        if not row.source_id.strip() or len(row.source_id) > 500 or row.source_id in index:
            raise DatasetError("Join reference requires unique nonblank source identifiers")
        if set(row.values) - set(reference.fields):
            raise DatasetError("Join reference contains undeclared fields")
        index[row.source_id] = row
    _ = canonical_output(
        ParsedUpload(
            fields=reference.fields,
            rows=[
                SourceRow(number=r.row_number, locator=r.locator, values=r.values)
                for r in reference.rows
            ],
        )
    )
    return index


def join_rows(rows: list[SourceRow], step: JoinStep, reference: ReferenceSnapshot) -> JoinedRows:
    index = reference_index(reference, step)
    results: list[SourceRow] = []
    matches: list[JoinMatch] = []
    unmatched: list[int] = []
    for row in rows:
        key = row.values.get(step.field)
        if key is not None and not isinstance(key, str):
            raise DatasetError(f"Row {row.number}: join key requires a string or null")
        found = index.get(key) if isinstance(key, str) and key else None
        if found is None:
            unmatched.append(row.number)
            if step.mode == "left":
                results.append(row)
            continue
        values = {
            output: found.values[field]
            for field, output in step.outputs.items()
            if field in found.values
        }
        results.append(row.model_copy(update={"values": {**row.values, **values}}))
        matches.append(
            JoinMatch(
                primary_row=row.number,
                reference_source_id=found.source_id,
                reference_row=found.row_number,
                reference_locator=found.locator,
            )
        )
    return JoinedRows(
        results,
        JoinRun(
            reference=reference.manifest,
            step_index=0,
            field=step.field,
            mode=step.mode,
            matched_rows=[m.primary_row for m in matches],
            unmatched_rows=unmatched,
            matches=matches,
            outputs=step.outputs,
        ),
    )
