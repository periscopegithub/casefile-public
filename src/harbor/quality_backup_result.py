from harbor.dataset_backup import BackupDatasetRevision
from harbor.dataset_contracts import ParsedUpload
from harbor.dataset_preview import PreviewContext, build_preview
from harbor.import_backup import MaintenanceError


def validate_quality_result(
    context: PreviewContext, item: BackupDatasetRevision, parsed: ParsedUpload
) -> None:
    revision, preview = item.revision, item.preview
    report = revision.quality_report
    if context.quality_policy is None or not revision.preview_digest:
        if (
            report is not None
            or preview.quality_report is not None
            or revision.acknowledged_warning_ids
        ):
            raise MaintenanceError("Quality result has no evaluated policy binding")
        return
    rebuilt = build_preview(context, parsed)
    if report is None or report != rebuilt.quality_report or preview.quality_report != report:
        raise MaintenanceError("Quality report differs from its policy and original source replay")
    blockers = {
        result.check_id
        for result in report.results
        if result.severity == "blocking" and result.status != "passed"
    }
    warnings = {
        result.check_id
        for result in report.results
        if result.severity == "warning" and result.status != "passed"
    }
    if blockers and revision.status in {"ready", "approved"}:
        raise MaintenanceError("Reviewable revision contains blocking quality failures")
    acknowledgements = revision.acknowledged_warning_ids
    if len(acknowledgements) != len(set(acknowledgements)):
        raise MaintenanceError("Duplicate quality warning acknowledgements")
    if revision.status == "approved":
        if set(acknowledgements) != warnings:
            raise MaintenanceError("Approved quality warnings lack exact acknowledgement")
    elif acknowledgements:
        raise MaintenanceError("Unapproved revision contains quality warning acknowledgements")
