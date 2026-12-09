from dataclasses import dataclass
from hashlib import sha256
from typing import Final

import httpx
import org_fixture
from sqlalchemy import select
from test_objects import seed

from harbor import org_store
from harbor.config import Settings
from harbor.database import Database
from harbor.evidence_files import write_payload
from harbor.ontology_contracts import (
    LinkRecord,
    ObjectRecord,
    PropertyAssertion,
    SourceReference,
)
from harbor.ontology_rows import AssertionRow, LinkRow, ObjectRow
from harbor.ontology_writes import Cause, add_assertions, add_links, create_objects
from harbor.schemas import Evidence
from harbor.store import load_workspace, save_workspace

CANARY = "CANARY-7f3e"
CANARY_TEXT = "canary-7f3e-secret-payload"
INVESTIGATOR = "canary-investigator"
CANARY_SOURCE: Final = "seed-canary"


@dataclass(frozen=True)
class Canary:
    evidence_id: str
    object_id: str
    assertion_id: str
    link_id: str
    host_object_id: str


async def plant_canary(client: httpx.AsyncClient, settings: Settings) -> Canary:
    await seed(client, settings)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.add_member(session, INVESTIGATOR, "investigator")
            await org_fixture.register_source(session, "Canary", readers=(org_store.ROOT.id,))
            workspace = await load_workspace(session, locked=True, ontology=False)
            content = f"{CANARY_TEXT} records a meeting at the harbour."
            evidence = Evidence(
                id=CANARY,
                title="Canary 7f3e",
                kind="text",
                content=content,
                occurred_at="2024-01-01",
                sha256=sha256(content.encode()).hexdigest(),
                file_sha256=write_payload(settings.data_dir, content.encode()),
                data_source_id=CANARY_SOURCE,
            )
            await save_workspace(
                session, workspace.model_copy(update={"evidence": [*workspace.evidence, evidence]})
            )
            source = SourceReference(
                evidence_id=CANARY,
                version=1,
                sha256=evidence.sha256,
                locator=evidence.locator,
                quote=CANARY_TEXT,
            )
            link_row = (await session.scalars(select(LinkRow).order_by(LinkRow.id).limit(1))).one()
            host = await session.get(ObjectRow, link_row.source_id)
            assertion_row = (
                await session.scalars(
                    select(AssertionRow)
                    .where(AssertionRow.object_id == link_row.source_id)
                    .order_by(AssertionRow.id)
                    .limit(1)
                )
            ).one()
            assert host is not None
            cause = Cause("test", "setup", "canary", CANARY_SOURCE)
            twin = ObjectRecord.model_validate(host.payload)
            await create_objects(
                session,
                [
                    twin.model_copy(
                        update={
                            "id": "CANARY-OBJ",
                            "name": "Canary 7f3e object",
                            "source": source,
                            "name_source_id": "",
                            "property_sources": {},
                            "pinned": {},
                        }
                    )
                ],
                cause,
            )
            assertion = PropertyAssertion.model_validate(assertion_row.payload)
            await add_assertions(
                session,
                [
                    assertion.model_copy(
                        update={
                            "id": "CANARY-ASSERTION",
                            "source": source,
                            "data_source_id": "",
                            "recorded_at": "",
                            "source_date": None,
                        }
                    )
                ],
                cause,
            )
            link = LinkRecord.model_validate(link_row.payload)
            await add_links(
                session,
                [
                    link.model_copy(
                        update={"id": "CANARY-LINK", "evidence_ids": [CANARY], "data_source_id": ""}
                    )
                ],
                cause,
            )
    finally:
        await database.close()
    return Canary(CANARY, "CANARY-OBJ", "CANARY-ASSERTION", "CANARY-LINK", host.id)
