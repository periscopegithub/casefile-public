import importlib.util
import re
from collections.abc import Callable, Iterable
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Any, Final

import httpx
import org_fixture
import pytest
from fastapi import HTTPException
from qa_graph import load_qa_graph
from sqlalchemy import String, bindparam, literal_column, select, type_coerce
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import org_store, proposal_service, source_datasets, source_policy
from harbor.action_access import action_access
from harbor.auth import Identity, Member, require_member
from harbor.config import Settings
from harbor.database import Database, EvidenceRow
from harbor.dataset_rows import DatasetUploadRow
from harbor.ontology_contracts import LinkRecord, ObjectRecord, PropertyAssertion, SourceReference
from harbor.ontology_rows import AssertionRow, LinkRow, ObjectRow
from harbor.ontology_writes import ROOT_SOURCE, Cause, add_links, create_objects, delete_records
from harbor.requests import AssistantOriginRequest, ProposalRequest
from harbor.schemas import AssistantOrigin, Evidence
from harbor.source_policy import (
    ALLOW_ALL,
    NAME_KEY,
    SourcePolicy,
    UnknownProperty,
    Visibility,
    displayed,
    primary,
    project_candidate,
    project_evidence,
    project_link,
    project_object,
    readable_evidence_ids,
    reader_name_sql,
    reader_value_sql,
    visible_name_sql,
)
from harbor.store import load_workspace, save_workspace

pytestmark = pytest.mark.anyio
APP: Final = Path(__file__).resolve().parents[1]
FAMILY: Final = re.compile(
    r"harbor\.marking_(engine|store|rows|routes|contracts|backup|access)"
    r"|from harbor import marking_(engine|store|rows|routes|contracts|backup|access)"
)
PLACEHOLDER: Final = re.compile(r"%\(\w+\)s")
ANA_READS: Final = frozenset({"T0003", "seed-cnb-surveillance", "seed-spf"})
VIC_READS: Final = frozenset({"T0004", "seed-mas-tip-off"})
ANA: Final = SourcePolicy(ANA_READS)
ICA_READER: Final = SourcePolicy(frozenset({"seed-ica"}))
RECORDED: Final = "2026-01-01T00:00:00+00:00"
ROOT_WORDS: Final = "root description words"


@pytest.fixture
async def qa_fixture(settings: Settings, org: org_fixture.Org) -> None:
    await load_qa_graph(settings)


async def visibility_of(settings: Settings, *staff_ids: str) -> dict[str, Visibility]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            return {
                staff_id: await source_policy.visibility_for(
                    session, await require_member(session, Identity(id=staff_id))
                )
                for staff_id in staff_ids
            }
    finally:
        await database.close()


def readable_sets(seen: dict[str, Visibility]) -> dict[str, tuple[str, frozenset[str] | None]]:
    return {name: (type(value).__name__, value.readable) for name, value in seen.items()}


def candidate(
    candidate_id: str,
    value: str,
    source: str,
    dated: date | None = None,
    *,
    recorded: str = RECORDED,
    key: str = "nationality",
    object_id: str = "P1",
    proof: SourceReference | None = None,
    metadata: dict[str, Any] | None = None,
) -> PropertyAssertion:
    return PropertyAssertion(
        id=candidate_id,
        object_id=object_id,
        property_name=key,
        value=value,
        source=proof,
        metadata=metadata or {},
        data_source_id=source,
        source_date=dated,
        recorded_at=recorded,
    )


def proof(evidence_id: str) -> SourceReference:
    return SourceReference(
        evidence_id=evidence_id, version=1, sha256="0" * 64, locator="lines 1-end", quote="Ada Lim"
    )


def compiled(expression: Any) -> tuple[str, list[object]]:
    statement = select(expression).compile(dialect=postgresql.dialect())
    return PLACEHOLDER.sub("%(p)s", str(statement)), list(statement.params.values())


def naming_the_family(*roots: Path) -> list[str]:
    return sorted(
        str(path.relative_to(APP))
        for root in roots
        for path in root.rglob("*.py")
        if FAMILY.search(path.read_text(encoding="utf-8"))
    )


def bound_set(params: Iterable[object], expected: frozenset[str]) -> bool:
    return any(
        isinstance(value, list | tuple) and sorted(value) == sorted(expected) for value in params
    )


async def test_a_reader_of_every_source_in_use_gets_allow_all(
    settings: Settings, qa_fixture: None
) -> None:
    # Given the D16 org and the QA graph, whose values come from three seed sources
    # When local-developer and cara, whose Team reads every registered source, are resolved
    seen = await visibility_of(settings, "local-developer", "cara")

    # Then neither reader gets a filter
    assert all(value is ALLOW_ALL for value in seen.values()), readable_sets(seen)


async def test_an_empty_graph_gives_every_member_allow_all(
    settings: Settings, org: org_fixture.Org
) -> None:
    # Given the D16 org, whose 21 sources no stored value comes from yet
    database = Database(settings)
    try:
        # When every D16 user is resolved
        async with database.sessions() as session:
            seen = {
                staff_id: await source_policy.visibility_for(session, Identity(id=staff_id))
                for staff_id in org_fixture.D16_STAFF_IDS
            }
    finally:
        await database.close()

    # Then even ana, who reads three of them, gets no filter: unused sources cost nothing
    assert seen["ana"] is ALLOW_ALL
    assert all(value is ALLOW_ALL for value in seen.values()), readable_sets(seen)


async def test_a_reader_missing_a_source_in_use_gets_its_readable_set(
    settings: Settings, qa_fixture: None
) -> None:
    # Given the QA graph, with values from ICA, which ana and vic do not read
    # When they are resolved
    seen = await visibility_of(settings, "ana", "vic")

    # Then each gets a source policy holding exactly the sources their Team reads
    assert readable_sets(seen) == {
        "ana": ("SourcePolicy", ANA_READS),
        "vic": ("SourcePolicy", VIC_READS),
    }
    assert all(isinstance(value, SourcePolicy) for value in seen.values())


async def test_a_registered_but_unused_source_costs_nobody_the_fast_path(
    settings: Settings,
) -> None:
    database = Database(settings)
    try:
        # Given a source that no Team reads and no value comes from
        async with database.sessions.begin() as session:
            unused = await org_fixture.register_source(session, "Unused Agency", readers=())

        # When local-developer is resolved
        async with database.sessions() as session:
            before = await source_policy.visibility_for(session, Identity(id="local-developer"))

        # And one evidence item then comes from that source
        content = "An unused agency reports a meeting at the harbour."
        tip = Evidence(
            id="E-unused",
            title="Tip",
            kind="text",
            content=content,
            occurred_at="2026-01-01",
            sha256=sha256(content.encode()).hexdigest(),
            data_source_id=unused,
        )
        async with database.sessions.begin() as session:
            workspace = await load_workspace(session, locked=True, ontology=False)
            await save_workspace(
                session, workspace.model_copy(update={"evidence": [*workspace.evidence, tip]})
            )
        async with database.sessions() as session:
            after = await source_policy.visibility_for(session, Identity(id="local-developer"))
    finally:
        await database.close()

    # Then the unused source left local-developer on the fast path, and the used one does not
    assert unused == "seed-unused-agency"
    assert before is ALLOW_ALL
    assert isinstance(after, SourcePolicy)
    assert after.readable == frozenset({"T0001"})


async def test_a_source_left_only_in_history_still_costs_the_fast_path(
    settings: Settings, qa_fixture: None
) -> None:
    root_link = LinkRecord(
        id="L-ROOT",
        type_id="employed_by",
        source_id="P2",
        target_id="O1",
        evidence_ids=["E4"],
        metadata={"note": "ROOT-ONLY-LINK"},
    )
    database = Database(settings)
    try:
        # Given ben, whose Team reads every source the QA graph's values come from
        async with database.sessions() as session:
            before = await source_policy.visibility_for(session, Identity(id="ben"))

        # And a link from the root Team's source, which his Team does not read
        async with database.sessions.begin() as session:
            await add_links(session, [root_link], Cause("test", "setup", "root-link"))
        async with database.sessions() as session:
            stored = await source_policy.visibility_for(session, Identity(id="ben"))

        # When the link is deleted, so only its history still holds that source's values
        async with database.sessions.begin() as session:
            await delete_records(session, "link", [root_link.id], Cause("test", "setup", "gone"))
        async with database.sessions() as session:
            after = await source_policy.visibility_for(session, Identity(id="ben"))
    finally:
        await database.close()

    # Then ben is filtered while the link is stored and after it is gone, never given every value
    assert before is ALLOW_ALL
    assert isinstance(stored, SourcePolicy)
    assert isinstance(after, SourcePolicy), readable_sets({"after": after})
    assert after.readable == stored.readable
    assert "T0001" not in after.readable


async def test_a_description_source_left_only_in_history_still_costs_the_fast_path(
    settings: Settings, qa_fixture: None, client_as: Callable[[str], httpx.AsyncClient]
) -> None:
    described = ObjectRecord(
        id="D1",
        type_id="organization",
        name="Described Holdings",
        description=ROOT_WORDS,
        name_source_id="seed-spf",
        description_source_id=ROOT_SOURCE,
    )
    database = Database(settings)
    try:
        # Given ben, whose Team reads SPF and every other source the QA graph's values come from
        async with database.sessions() as session:
            reads = await source_policy.readable_for(session, Identity(id="ben"))
            before = await source_policy.visibility_for(session, Identity(id="ben"))

        # And D1, named by SPF and described by the root Team's source, which his Team does not
        # read
        async with database.sessions.begin() as session:
            await create_objects(session, [described], Cause("test", "setup", "described"))
        async with database.sessions() as session:
            stored = await source_policy.visibility_for(session, Identity(id="ben"))

        # When D1 is deleted, so only its history still holds its description's source
        async with database.sessions.begin() as session:
            await delete_records(session, "object", [described.id], Cause("test", "setup", "gone"))
        async with database.sessions() as session:
            after = await source_policy.visibility_for(session, Identity(id="ben"))
            hidden = await source_policy.hidden_history(session, reads)
    finally:
        await database.close()
    ben = client_as("ben")
    history = await ben.get(f"/api/objects/{described.id}/history")
    unknown = await ben.get("/api/objects/no-such-id/history")

    # Then ben is filtered while D1 is stored and after it is gone; since he reads the name of
    # D1's last version, D1 is not among the deleted records he can't see, and its history
    # answers him with the name and without the description (R16, D-10)
    assert {
        "policies": readable_sets({"before": before, "stored": stored, "after": after}),
        "hidden": described.id in hidden,
        "history": (history.status_code, history.content == unknown.content),
        "name": described.name in history.text,
        "words": ROOT_WORDS in history.text,
    } == {
        "policies": {
            "before": ("AllowAll", None),
            "stored": ("SourcePolicy", reads),
            "after": ("SourcePolicy", reads),
        },
        "hidden": False,
        "history": (200, False),
        "name": True,
        "words": False,
    }
    assert ROOT_SOURCE not in reads


async def test_a_stored_identity_reads_its_users_record(
    settings: Settings, qa_fixture: None
) -> None:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            # Given ana as require_member resolves her
            member = await require_member(session, Identity(id="ana"))

            # When ana is also resolved from her signed id and from her sign-in e-mail, and an
            # unknown id, inactive ida and Team-less zoe are resolved from their ids
            seen = {
                "member": await source_policy.visibility_for(session, member),
                "id": await source_policy.visibility_for(session, Identity(id="ana")),
                "email": await source_policy.visibility_for(
                    session, Identity(id="subject-1", email="ana@example.org", by_email=True)
                ),
            }
            nobody = {
                staff_id: await source_policy.visibility_for(session, Identity(id=staff_id))
                for staff_id in ("no-such-user", "ida", "zoe")
            }
    finally:
        await database.close()

    # Then each of ana's identities reads her users record's set
    assert readable_sets(seen) == dict.fromkeys(seen, ("SourcePolicy", ANA_READS))

    # And the others read nothing
    assert readable_sets(nobody) == dict.fromkeys(nobody, ("SourcePolicy", frozenset()))


async def test_action_access_returns_the_member_it_locked(
    settings: Settings, qa_fixture: None
) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            # Given transaction A, which has resolved ana while her Team still reads SPF
            first = await require_member(session, Identity(id="ana"))

            # When transaction B takes SPF from her Team and commits
            async with database.sessions.begin() as writer:
                access = await org_store.team_access(writer, "T0003")
                assert access is not None
                await org_store.set_team_access(
                    writer,
                    org_fixture.ACTOR,
                    "T0003",
                    access.grants - {"seed-spf"},
                    expected_access_version=access.access_version,
                )

            # And A takes the action lock and asks for the visibility of the member it returned
            _, member = await action_access(session, Identity(id="ana"))
            visibility = await source_policy.visibility_for(session, member)
    finally:
        await database.close()

    # Then the locked member, and so its visibility, no longer reads SPF
    assert "seed-spf" in first.readable
    assert "seed-spf" not in member.readable
    assert visibility.readable is not None
    assert "seed-spf" not in visibility.readable
    assert visibility.readable == frozenset({"T0003", "seed-cnb-surveillance"})


async def test_a_draft_from_an_assistant_answer_is_checked_with_the_member_it_locked(
    settings: Settings, qa_fixture: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    checked: list[Identity] = []

    async def check_answer(
        session: AsyncSession, user: Identity, request: ProposalRequest
    ) -> AssistantOrigin:
        checked.append(user)
        raise HTTPException(404, "Conversation turn not found")

    monkeypatch.setattr(proposal_service, "validate_assistant_origin", check_answer)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            # Given ana as her request resolved her, while her Team still reads SPF
            first = await require_member(session, Identity(id="ana"))

            # When another transaction takes SPF from her Team and commits
            async with database.sessions.begin() as writer:
                access = await org_store.team_access(writer, "T0003")
                assert access is not None
                await org_store.set_team_access(
                    writer,
                    org_fixture.ACTOR,
                    "T0003",
                    access.grants - {"seed-spf"},
                    expected_access_version=access.access_version,
                )

            # And she then drafts a task from one of her assistant answers
            request = ProposalRequest(
                title="Follow up the answer",
                action="create_task",
                expected_version=1,
                idempotency_key="draft-from-an-answer",
                origin=AssistantOriginRequest(kind="assistant", conversation_id="C1", turn_id="R1"),
            )
            with pytest.raises(HTTPException):
                await proposal_service.submit_proposal(session, user=first, request=request)
    finally:
        await database.close()

    # Then the answer is checked once, as the member read after the lock, who no longer reads SPF
    assert len(checked) == 1
    assert isinstance(checked[0], Member)
    assert checked[0].id == "ana"
    assert checked[0].readable == frozenset({"T0003", "seed-cnb-surveillance"})


def test_reader_value_sql_binds_the_property_name() -> None:
    declared = {"nationality", NAME_KEY}
    readable = frozenset({"seed-cnb-surveillance", "seed-spf"})

    # When a declared property's reader value is compiled for a source policy
    sql, params = compiled(reader_value_sql(ObjectRow, "nationality", readable, declared=declared))

    # Then the property name and the readable sources are bound parameters, never SQL text
    assert "nationality" not in sql
    assert "seed-spf" not in sql
    assert "nationality" in params
    assert bound_set(params, readable), params

    # And without a policy it is the expression object sets compared before: payload ->
    # 'properties' -> :p, with the name bound
    before = ObjectRow.payload.op("->")(literal_column("'properties'")).op("->")(
        bindparam(None, "nationality", type_=String)
    )
    assert compiled(reader_value_sql(ObjectRow, "nationality", None, declared=declared)) == (
        compiled(before)
    )

    # And an undeclared property, or the object's name, is refused for every reader
    for chosen in (readable, None):
        with pytest.raises(UnknownProperty, match="^religion is not a property of these types$"):
            reader_value_sql(ObjectRow, "religion", chosen, declared=declared)
        with pytest.raises(UnknownProperty, match=f"^{NAME_KEY} is not a property of these types$"):
            reader_value_sql(ObjectRow, NAME_KEY, chosen, declared=declared)


def test_allow_all_leaves_statements_unchanged() -> None:
    # Given a statement on each filtered table
    tables = {
        "objects": ObjectRow,
        "links": LinkRow,
        "assertions": AssertionRow,
        "evidence": EvidenceRow,
        "uploads": DatasetUploadRow,
    }
    for name, table in tables.items():
        statement = select(table.id).where(table.id == "x")

        # When ALLOW_ALL filters it, with and without the table named
        method = getattr(ALLOW_ALL, name)

        # Then the statement is unchanged
        assert str(method(statement)) == str(statement), name
        assert str(method(statement, table)) == str(statement), name

    # And ALLOW_ALL reads every source
    assert ALLOW_ALL.readable is None
    assert ALLOW_ALL.reads("seed-ica")
    assert ALLOW_ALL.allows(["seed-ica", "T0004"])


def test_the_displayed_value_is_the_readable_pin_then_the_primary_then_the_latest_readable() -> (
    None
):
    # Given SPF (2025), CNB (2026) and ICA (mid 2025) values, with ICA pinned
    spf = candidate("c-spf", "Singaporean", "seed-spf", date(2025, 1, 1))
    cnb = candidate("c-cnb", "Malaysian", "seed-cnb-surveillance", date(2026, 1, 1))
    ica = candidate("c-ica", "Indonesian", "seed-ica", date(2025, 6, 1))
    values = [spf, cnb, ica]
    pinned = {"nationality": "c-ica"}

    # Then the pin is the primary and the value of every reader who reads it
    assert primary(values, pinned) == ica
    assert displayed(values, pinned, ICA_READER) == ica
    assert displayed(values, pinned, ALLOW_ALL) == ica

    # And ana, who cannot read ICA, sees the latest value she can read
    assert displayed(values, pinned, ANA) == cnb

    # And a reader of none of the sources sees nothing
    assert displayed(values, pinned, SourcePolicy(frozenset())) is None

    # And unpinned, the latest dated value is the primary
    assert primary(values, {}) == cnb
    assert displayed(values, {}, ICA_READER) == ica

    # And an undated value comes last, however late it was recorded
    undated = candidate("c-undated", "Thai", "seed-spf", recorded="2026-12-31T00:00:00+00:00")
    assert primary([undated, spf], {}) == spf
    later = candidate("c-later", "Thai", "seed-spf", recorded="2027-01-01T00:00:00+00:00")
    assert primary([later, undated], {}) == later

    # And values of one date go by the latest recorded, then by the greatest id
    day = date(2026, 1, 1)
    early = candidate("c-a", "A", "seed-spf", day, recorded="2026-02-01T00:00:00+00:00")
    late = candidate("c-b", "B", "seed-spf", day, recorded="2026-03-01T00:00:00+00:00")
    twin = candidate("c-c", "C", "seed-spf", day, recorded="2026-03-01T00:00:00+00:00")
    assert primary([late, early], {}) == late
    assert primary([twin, late], {}) == primary([late, twin], {}) == twin

    # And a source policy reads exactly its sources
    assert ANA.reads("seed-spf") and not ANA.reads("seed-ica") and not ANA.reads(None)
    assert ANA.allows([]) and ANA.allows(["seed-spf", "T0003"])
    assert not ANA.allows(["seed-spf", "seed-ica"])


def test_an_object_without_a_readable_name_projects_to_none() -> None:
    # Given Blue Line Shipping, named and described only by ICA
    record = ObjectRecord(
        id="O2",
        type_id="organization",
        name="Blue Line Shipping",
        description="Shipping company",
        properties={"country": "Malaysia"},
        name_source_id="seed-ica",
        property_sources={"country": "seed-ica"},
        description_source_id="seed-ica",
    )
    values = [
        candidate("O2-name", "Blue Line Shipping", "seed-ica", key=NAME_KEY, object_id="O2"),
        candidate("O2-country", "Malaysia", "seed-ica", key="country", object_id="O2"),
    ]

    # When ana's view of it is projected, then there is none
    assert project_object(record, values, ANA, evidence=frozenset()) is None

    # And an alias she can read makes it visible under that name, without ICA's values or ICA's
    # description
    alias = candidate("O2-name-spf", "Blue Line", "seed-spf", key=NAME_KEY, object_id="O2")
    seen = project_object(record, [*values, alias], ANA, evidence=frozenset())
    assert seen is not None
    assert (seen.name, seen.name_source_id, seen.description) == ("Blue Line", "seed-spf", "")
    assert (seen.properties, seen.property_sources) == ({}, {})


def test_a_description_shows_only_to_readers_of_its_own_source() -> None:
    # Given Quiet Secret Corp, named now by SPF, whose description came with its ICA record
    record = ObjectRecord(
        id="Q9",
        type_id="organization",
        name="Quiet Public Name",
        description="secret description words",
        name_source_id="seed-spf",
        description_source_id="seed-ica",
    )
    names = [
        candidate("Q9-name-spf", "Quiet Public Name", "seed-spf", key=NAME_KEY, object_id="Q9")
    ]
    both = SourcePolicy(frozenset({"seed-spf", "seed-ica"}))

    # When ana, a reader of SPF and ICA, and a reader of every source project it
    seen = project_object(record, names, ANA, evidence=frozenset())
    read = project_object(record, names, both, evidence=frozenset())

    # Then ana reads it by its SPF name, without the description or its source
    assert seen is not None
    assert (seen.name, seen.description, seen.description_source_id) == (
        "Quiet Public Name",
        "",
        "",
    )

    # And a reader of ICA reads the description with its source, whoever named the object
    assert read is not None
    assert (read.description, read.description_source_id) == (
        "secret description words",
        "seed-ica",
    )
    assert project_object(record, names, ALLOW_ALL, evidence=None) == record

    # And a recorded version of it names the description's source among its sources
    assert source_policy.payload_sources(record.model_dump(mode="json")) == {
        "seed-spf",
        "seed-ica",
    }


def test_a_projection_drops_unreadable_proofs_lineage_and_evidence_ids() -> None:
    readable = frozenset({"E1"})
    lineage = {
        "raw_source": {"evidence_id": "E3"},
        "join": {"raw_source": {"evidence_id": "E1"}},
    }
    joined = {"raw_source": {"evidence_id": "E1"}, "join": {"raw_source": {"evidence_id": "E3"}}}

    # Given an object, values and a link that cite E1, which ana reads, and E3, which she does not
    record = ObjectRecord(
        id="P1",
        type_id="person",
        name="Ada Lim",
        properties={"nationality": "Singaporean"},
        source=proof("E3"),
        name_source_id="seed-spf",
        property_sources={"nationality": "seed-spf"},
    )
    name = candidate("P1-name", "Ada Lim", "seed-spf", key=NAME_KEY, proof=proof("E1"))
    hidden_proof = candidate("P1-a", "Singaporean", "seed-spf", proof=proof("E3"))
    hidden_lineage = candidate(
        "P1-b",
        "Singaporean",
        "seed-spf",
        proof=proof("E1"),
        metadata={"transformation": lineage, "note": "kept"},
    )
    hidden_join = candidate(
        "P1-c", "Singaporean", "seed-spf", proof=proof("E1"), metadata={"transformation": joined}
    )
    link = LinkRecord(
        id="L1",
        type_id="employed_by",
        source_id="P1",
        target_id="O1",
        evidence_ids=["E1", "E3"],
        source=proof("E3"),
        metadata={"sourceDate": "2026-01-05"},
        data_source_id="seed-spf",
    )

    # When they are projected for ana
    seen = project_object(record, [name, hidden_proof], ANA, evidence=readable)
    shown = {c.id: project_candidate(c, ANA, evidence=readable) for c in [hidden_proof, name]}
    shown_lineage = project_candidate(hidden_lineage, ANA, evidence=readable)
    shown_join = project_candidate(hidden_join, ANA, evidence=readable)
    shown_link = project_link(link, ANA, evidence=readable)

    # Then the object keeps its readable values but loses its unreadable proof
    assert seen is not None
    assert (seen.name, seen.properties) == ("Ada Lim", {"nationality": "Singaporean"})
    assert seen.source is None

    # And a value keeps itself and a readable proof, and loses an unreadable proof
    assert shown == {
        "P1-a": hidden_proof.model_copy(update={"source": None}),
        "P1-name": name,
    }

    # And lineage that cites unreadable evidence goes, with the rest of the metadata kept
    assert shown_lineage == hidden_lineage.model_copy(update={"metadata": {"note": "kept"}})
    assert shown_join == hidden_join.model_copy(update={"metadata": {}})

    # And a link lists only readable evidence and loses its unreadable proof
    assert shown_link == link.model_copy(update={"evidence_ids": ["E1"], "source": None})

    # And ALLOW_ALL projects each record to itself
    assert project_object(record, [name, hidden_proof], ALLOW_ALL, evidence=None) == record
    assert project_candidate(hidden_proof, ALLOW_ALL, evidence=None) == hidden_proof
    assert project_link(link, ALLOW_ALL, evidence=None) == link

    # And a source policy needs the readable evidence to project an object
    with pytest.raises(ValueError):
        project_object(record, [name], ANA, evidence=None)


async def test_python_and_sql_pick_the_same_values_for_every_reader(
    settings: Settings, qa_fixture: None
) -> None:
    database = Database(settings)
    views: dict[str, dict[str, Any]] = {}
    try:
        async with database.sessions() as session:
            # Given every stored object and value of the QA graph
            workspace = await load_workspace(session)
            assert workspace.ontology is not None
            types = {t.id: t for t in workspace.ontology.object_types}
            evidence_ids = [e.id for e in workspace.evidence]
            for staff_id in ("ana", "cara", "ben", "vic"):
                policy = await source_policy.visibility_for(session, Identity(id=staff_id))
                readable = policy.readable
                evidence = await readable_evidence_ids(session, policy, evidence_ids)
                python: dict[str, Any] = {}
                sql: dict[str, Any] = {}
                for record in workspace.ontology.objects:
                    declared = [p.name for p in types[record.type_id].properties]
                    candidates = [
                        c for c in workspace.ontology.assertions if c.object_id == record.id
                    ]

                    # When Python projects the object for the reader
                    seen = project_object(record, candidates, policy, evidence=evidence)
                    python[record.id] = (
                        None
                        if seen is None
                        else (seen.name, {key: seen.properties.get(key) for key in declared})
                    )

                    # And SQL computes the reader's name, values and visibility
                    row = (
                        await session.execute(
                            select(
                                visible_name_sql(ObjectRow, readable),
                                reader_name_sql(ObjectRow, readable),
                                *(
                                    type_coerce(
                                        reader_value_sql(
                                            ObjectRow, key, readable, declared=declared
                                        ),
                                        JSONB,
                                    )
                                    for key in declared
                                ),
                            ).where(ObjectRow.id == record.id)
                        )
                    ).one()
                    visible, name, *values = row
                    sql[record.id] = (
                        (name, dict(zip(declared, values, strict=True))) if visible else None
                    )
                    if not visible:
                        assert name is None, (staff_id, record.id)

                # Then both agree for every object and property
                assert sql == python, staff_id

                # And the policy's own object filter finds exactly the visible objects
                found = set(await session.scalars(policy.objects(select(ObjectRow.id))))
                assert found == {object_id for object_id, view in python.items() if view}
                views[staff_id] = python
    finally:
        await database.close()

    # And the readers do differ: ana sees SPF's nationality, cara the ICA primary, vic nothing
    assert views["ana"]["P1"] == ("Ada Lim", {"nationality": "Singaporean"})
    assert views["cara"]["P1"] == ("Ada Lim", {"nationality": "Indonesian"})
    assert views["ana"]["O2"] is None
    assert not any(views["vic"].values())


async def test_evidence_entity_ids_name_only_visible_objects(
    settings: Settings, qa_fixture: None
) -> None:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            # Given E3 (ICA) and E4 (CNB Surveillance), which names O1 and ICA's O2
            items = {e.id: e for e in (await load_workspace(session, ontology=False)).evidence}
            ana = await source_policy.visibility_for(session, Identity(id="ana"))
            cara = await source_policy.visibility_for(session, Identity(id="cara"))

            # When they are projected for ana and for cara
            for_ana = await project_evidence(session, ana, [items["E3"], items["E4"]])
            for_cara = await project_evidence(session, cara, [items["E3"], items["E4"]])
    finally:
        await database.close()

    # Then ana gets E4 alone, naming O1 but not the O2 she cannot see
    assert [(e.id, e.entity_ids) for e in for_ana] == [("E4", ["O1"])]

    # And cara gets both, as stored
    assert for_cara == [items["E3"], items["E4"]]


def test_the_marking_family_is_gone_from_src() -> None:
    # When the marking modules and the deleted seam are looked for under src
    left = sorted(path.name for path in (APP / "src" / "harbor").glob("marking_*.py"))

    # Then no marking module remains, nothing names a deleted module, and the old visibility seam
    # no longer exists
    assert left == []
    assert naming_the_family(APP / "src") == []
    assert importlib.util.find_spec("harbor.object_visibility") is None


def test_no_test_module_names_the_marking_family() -> None:
    # When every Python file under tests and src is searched with the acceptance pattern
    # Then none names a deleted marking module, the quarantined canary included
    assert naming_the_family(APP / "tests", APP / "src") == []


def test_source_datasets_loads_through_source_policy() -> None:
    # When source_datasets is loaded, then its upload check is source_policy's
    assert source_datasets.upload_visible is source_policy.upload_visible
