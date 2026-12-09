import json
from collections.abc import Iterable, Sequence
from hashlib import sha256
from pathlib import Path
from typing import Any, Final

import org_fixture

from harbor.config import Settings
from harbor.database import Database
from harbor.evidence_files import write_evidence
from harbor.ontology_contracts import OntologySnapshot
from harbor.ontology_writes import Cause
from harbor.schemas import Evidence, Hypothesis, Note, Workspace
from harbor.store import graph_is_empty, load_workspace, save_workspace_with_ontology

FIXTURE: Final = Path(__file__).parent / "fixtures" / "qa_graph.json"
CANARY_FIXTURE: Final = Path(__file__).parent / "fixtures" / "qa_canary.json"
LISTS: Final = (
    "data_sources",
    "evidence",
    "object_types",
    "link_types",
    "objects",
    "assertions",
    "links",
    "notes",
    "hypotheses",
)


def merged(paths: Iterable[Path]) -> dict[str, list[Any]]:
    data: dict[str, list[Any]] = {key: [] for key in LISTS}
    for path in paths:
        fixture = json.loads(path.read_text(encoding="utf-8"))
        unknown = set(fixture) - set(LISTS)
        if unknown:
            raise ValueError(f"{path.name} has unknown sections {sorted(unknown)}")
        for key in LISTS:
            data[key].extend(fixture.get(key, []))
    return data


async def load_qa_fixtures(settings: Settings, paths: Sequence[Path]) -> Workspace:
    data = merged(paths)
    evidence = []
    for item in data["evidence"]:
        value = Evidence(**item, sha256=sha256(item["content"].encode()).hexdigest())
        evidence.append(
            value.model_copy(update={"file_sha256": write_evidence(settings.data_dir, value)})
        )
    snapshot = OntologySnapshot.model_validate(
        {key: data[key] for key in ("object_types", "link_types", "objects", "assertions", "links")}
    )
    notes = [Note.model_validate(item) for item in data["notes"]]
    hypotheses = [Hypothesis.model_validate(item) for item in data["hypotheses"]]
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            if not await graph_is_empty(session):
                raise RuntimeError("The QA graph loads only into an empty graph")
            for source in data["data_sources"]:
                if isinstance(source, str):
                    await org_fixture.register_source(session, source)
                else:
                    await org_fixture.register_source(
                        session, source["label"], readers=source["readers"]
                    )
            current = await load_workspace(session, locked=True, ontology=False)
            workspace = current.model_copy(
                update={
                    "evidence": evidence,
                    "ontology": snapshot,
                    "notes": [*current.notes, *notes],
                    "hypotheses": [*current.hypotheses, *hypotheses],
                }
            )
            await save_workspace_with_ontology(
                session, workspace, Cause("test", "test", "qa-graph")
            )
        return workspace
    finally:
        await database.close()


async def load_qa_graph(settings: Settings, path: Path = FIXTURE) -> Workspace:
    return await load_qa_fixtures(settings, [path])
