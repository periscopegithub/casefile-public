from hashlib import sha256
from pathlib import PurePosixPath
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select

from harbor import approval, stamping
from harbor.database import now
from harbor.dataset_contracts import DatasetUpload
from harbor.dataset_parser import MAX_BYTES, parse_upload
from harbor.dataset_records import (
    IngestionSession,
    get_dataset,
    get_upload,
    read_upload,
    record_ingestion_event,
)
from harbor.dataset_routes import ScopeProvider
from harbor.dataset_rows import DatasetUploadRow
from harbor.evidence_files import write_payload
from harbor.source_datasets import hidden_rows, require_upload, without_upload_rows


def upload_router(provider: ScopeProvider) -> APIRouter:
    router = APIRouter()

    @router.get("/{dataset_id}/uploads")
    async def uploads(
        dataset_id: str, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> list[DatasetUpload]:
        approval.require_proposer(scope.user)
        dataset = await get_dataset(scope.session, dataset_id)
        return [
            without_upload_rows(
                DatasetUpload.model_validate_json(row.payload_json),
                await hidden_rows(scope, row.id),
            )
            for row in await scope.session.scalars(
                scope.visibility.uploads(
                    select(DatasetUploadRow).where(DatasetUploadRow.dataset_id == dataset.id)
                ).order_by(DatasetUploadRow.id)
            )
        ]

    @router.post("/{dataset_id}/uploads", status_code=201)
    async def upload(
        dataset_id: str,
        filename: str,
        request: Request,
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> DatasetUpload:
        approval.require_proposer(scope.user)
        dataset = await get_dataset(scope.session, dataset_id)
        if (
            not filename
            or len(filename) > 180
            or PurePosixPath(filename).name != filename
            or "\\" in filename
            or any(ord(c) < 32 for c in filename)
        ):
            raise HTTPException(422, "Use a CSV/JSON basename, never a path or URL")
        media = request.headers.get("content-type", "").split(";")[0].strip().lower()
        formats: dict[tuple[str, str], Literal["csv", "json"]] = {
            (".csv", "text/csv"): "csv",
            (".json", "application/json"): "json",
        }
        format = formats.get((PurePosixPath(filename).suffix.lower(), media))
        if format is None:
            raise HTTPException(
                415, "Only text/csv .csv or application/json .json uploads are accepted"
            )
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAX_BYTES:
                raise HTTPException(413, "Upload exceeds 2 MiB")
            raw.extend(chunk)
        payload = bytes(raw)
        parsed = parse_upload(payload, format)
        digest = sha256(payload).hexdigest()
        existing = await scope.session.scalar(
            scope.visibility.uploads(
                select(DatasetUploadRow).where(
                    DatasetUploadRow.dataset_id == dataset.id,
                    DatasetUploadRow.source_sha256 == digest,
                )
            )
            .order_by(DatasetUploadRow.id)
            .limit(1)
        )
        if existing:
            value = DatasetUpload.model_validate_json(existing.payload_json)
            if value.format != format:
                raise HTTPException(409, "Identical bytes already uploaded in a different format")
            return without_upload_rows(value, await hidden_rows(scope, existing.id))
        write_payload(scope.settings.data_dir, payload)
        value = DatasetUpload(
            id=str(uuid4()),
            dataset_id=dataset.id,
            filename=filename,
            format=format,
            source_sha256=digest,
            size_bytes=len(payload),
            row_count=len(parsed.rows),
            fields=parsed.fields,
            sample_rows=parsed.rows[:5],
            created_by=scope.user.id,
            created_at=now().isoformat(),
            data_source_id=stamping.upload_source(scope.user),
        )
        scope.session.add(
            DatasetUploadRow(
                id=value.id,
                dataset_id=dataset.id,
                source_sha256=digest,
                data_source_id=value.data_source_id,
                payload_json=value.model_dump_json(),
            )
        )
        await record_ingestion_event(scope, "dataset.uploaded", value.id)
        return value

    @router.get("/{dataset_id}/uploads/{upload_id}/source")
    async def download(
        dataset_id: str, upload_id: str, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> Response:
        dataset = await get_dataset(scope.session, dataset_id)
        await require_upload(scope, dataset, upload_id)
        upload = await get_upload(scope.session, dataset, upload_id)
        if await hidden_rows(scope, upload.id):
            raise HTTPException(404, "Upload not found")
        payload = read_upload(scope.settings, upload)
        return Response(
            payload,
            media_type="text/csv" if upload.format == "csv" else "application/json",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(upload.filename)}",
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    return router
