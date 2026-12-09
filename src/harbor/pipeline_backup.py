from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.pipeline_contracts import Pipeline, PipelineVersion
from harbor.pipeline_rows import PipelineRow, PipelineVersionRow
from harbor.schemas import Contract


class PipelineArchive(Contract):
    pipelines: list[Pipeline] = Field(default_factory=list)
    pipeline_versions: list[PipelineVersion] = Field(default_factory=list)


async def export_pipelines(session: AsyncSession) -> PipelineArchive:
    return PipelineArchive(
        pipelines=[
            Pipeline.model_validate_json(row.payload_json)
            for row in await session.scalars(select(PipelineRow).order_by(PipelineRow.id))
        ],
        pipeline_versions=[
            PipelineVersion.model_validate_json(row.payload_json)
            for row in await session.scalars(
                select(PipelineVersionRow).order_by(
                    PipelineVersionRow.pipeline_id,
                    PipelineVersionRow.version,
                )
            )
        ],
    )


async def restore_pipelines(session: AsyncSession, archive: PipelineArchive) -> None:
    for pipeline in archive.pipelines:
        session.add(
            PipelineRow(
                id=pipeline.id,
                request_id=str(pipeline.request_id),
                payload_json=pipeline.model_dump_json(),
            )
        )
    await session.flush()
    for version in archive.pipeline_versions:
        session.add(
            PipelineVersionRow(
                pipeline_id=version.pipeline_id,
                version=version.version,
                request_id=str(version.request_id),
                payload_json=version.model_dump_json(),
            )
        )
    await session.flush()
