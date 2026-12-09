from collections.abc import Sequence

from harbor.admin_test_contracts import AdminTestPayload, AdminTestStatus
from harbor.import_backup import MaintenanceError
from harbor.maintenance_contracts import BackupJob


def validate_admin_tests(jobs: Sequence[BackupJob], version: int) -> None:
    for job in jobs:
        if job.kind != "admin_test":
            continue
        if version < 18:
            raise MaintenanceError("Administrator tests require backup format 18")
        AdminTestStatus.model_validate(job, from_attributes=True)
        pin = AdminTestPayload.model_validate_json(job.payload_json)
        if not pin.usage_reserved or not job.deduplication_key:
            raise MaintenanceError("Administrator test reservation missing")
        if job.status in {"queued", "running"}:
            raise MaintenanceError("Active administrator tests cannot be restored")
