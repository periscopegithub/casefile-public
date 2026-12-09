from hashlib import sha256

from fastapi import HTTPException
from fastapi.responses import Response
from sqlalchemy import cast, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.config import Settings
from harbor.database import EvidenceRow
from harbor.dataset_rows import DatasetUploadRow
from harbor.schemas import Evidence
from harbor.source_policy import Visibility


async def holds_a_copy(session: AsyncSession, visibility: Visibility, item: Evidence) -> bool:
    """Whether the reader holds every row of the item's file in a copy of her own: the item is
    the whole file, or she reads an upload of those bytes and every row it recorded."""
    from harbor.source_datasets import upload_hidden_rows

    if sha256(item.content.encode()).hexdigest() == item.file_sha256:
        return True
    uploads = await session.scalars(
        visibility.uploads(
            select(DatasetUploadRow.id).where(DatasetUploadRow.source_sha256 == item.file_sha256)
        ).order_by(DatasetUploadRow.id)
    )
    for upload_id in list(uploads):
        if not await upload_hidden_rows(session, visibility, upload_id):
            return True
    return False


async def downloadable(
    session: AsyncSession, visibility: Visibility, evidence_id: str
) -> Evidence | None:
    """The evidence, if the reader holds its whole file in a copy of her own (then no other copy
    matters), or else reads the data source of every record from that file."""
    row = await session.scalar(
        visibility.evidence(select(EvidenceRow).where(EvidenceRow.id == evidence_id))
    )
    if row is None:
        return None
    item = Evidence.model_validate_json(row.payload_json)
    if (
        visibility.readable is None
        or not item.file_sha256
        or await holds_a_copy(session, visibility, item)
    ):
        return item
    shared = await session.scalars(
        select(EvidenceRow.data_source_id).where(
            cast(EvidenceRow.payload_json, JSONB)["file_sha256"].astext == item.file_sha256,
        )
    )
    uploads = await session.scalars(
        select(DatasetUploadRow.data_source_id).where(
            DatasetUploadRow.source_sha256 == item.file_sha256,
        )
    )
    return item if visibility.allows({*shared, *uploads}) else None


def evidence_response(item: Evidence | None, settings: Settings) -> Response:
    if item is None:
        raise HTTPException(404, "Evidence not found")
    path = settings.data_dir / "evidence" / item.file_sha256
    if not item.file_sha256 or not path.is_file():
        raise HTTPException(503, "Original source file is unavailable")
    payload = path.read_bytes()
    if sha256(payload).hexdigest() != item.file_sha256:
        raise HTTPException(409, "Source file integrity check failed")
    suffix = {"text": "txt", "csv": "csv", "pdf": "pdf"}[item.kind]
    return Response(
        payload,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{item.id}.{suffix}"',
        },
    )
