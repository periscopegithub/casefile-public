from datetime import datetime
from typing import Any, Final

import pytest
from sqlalchemy import text
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_trigger_backup import write_backup

from harbor.analytical_contracts import (
    AnalyticalContext,
    AnalyticalResult,
    AnalyticalToolCall,
    AnalyticalToolTrace,
    AnalyticalTrace,
)
from harbor.analytical_rows import AnalyticalTraceRow
from harbor.chat_rows import ChatTurnRow, ConversationRow
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.import_backup import MaintenanceError
from harbor.maintenance import Envelope, export_backup, import_backup
from harbor.schemas import Run

pytestmark = pytest.mark.anyio
OWNER: Final = "local-developer"
CONVERSATION: Final = "graph-tools"
RUN_ID: Final = "0b3f7d2e-5c1a-4e8b-9f60-2d7a4c9e1b05"
REQUEST_ID: Final = "6a2c9e41-7d3b-4f15-8e02-b9c4d1a5f7e3"
TIMESTAMP: Final = datetime.fromisoformat("2026-10-30T09:00:00+00:00")
REFUSED: Final = "Assistant graph tool calls need backup format 27"
GRAPH_CALLS: Final[dict[str, AnalyticalToolCall]] = {
    "other_object_id": AnalyticalToolCall(
        tool="analyze_path", object_id="O001", other_object_id="O002"
    ),
    "max_hops": AnalyticalToolCall(tool="analyze_path", object_id="O001", max_hops=3),
    "follow_direction": AnalyticalToolCall(
        tool="analyze_path", object_id="O001", follow_direction=True
    ),
    "object_ids": AnalyticalToolCall(tool="suggest_graph_view", object_ids=("O001", "O002")),
}
# What the exporter wrote for this seed before format 27, captured on the unmodified code.
LEGACY_FORMAT: Final = 21
LEGACY_TRACE: Final = (
    '{"run_id":"0b3f7d2e-5c1a-4e8b-9f60-2d7a4c9e1b05","user_id":"local-developer",'
    '"model":"scripted-model","reasoning":null,'
    '"context":{"runs":[]},"prompt_version":"personal-analyst-v13","tools":[{"sequence":1,'
    '"call":{"tool":"inspect_object","query":"","object_id":"O001","summary_id":"","run_id":"",'
    '"other_run_id":"","group_index":0,"measure":"","offset":0,"object_set":""},'
    '"output_sha256":"1111111111111111111111111111111111111111111111111111111111111111",'
    '"reference_ids":[],"tool_version":"analytical-tools-v8","outcome":"completed",'
    '"plugin":"harbor/tool-inspect-object","refusal":null}],"usage":[],"dispatches":2,'
    '"outcome":"completed","connection_generation":"test-generation",'
    '"provider":"harbor/model-personal-chatgpt"}'
)


async def seed_trace(settings: Settings, *calls: AnalyticalToolCall) -> None:
    """Stores one completed personal turn whose trace records the given tool calls."""
    run = Run(
        id=RUN_ID,
        question="How is the operating account connected to the logistics firm?",
        status="completed",
        mode="personal",
        created_at=TIMESTAMP.isoformat(),
        model="scripted-model",
        prompt_version="personal-analyst-v13",
        analytical_context=AnalyticalContext(),
        analytical_result=AnalyticalResult(
            interpretation="The workspace does not show a cited connection.",
            claims=(),
            limitations=(),
            abstained=True,
            references=(),
        ),
    )
    trace = AnalyticalTrace(
        run_id=RUN_ID,
        user_id=OWNER,
        model=run.model,
        context=AnalyticalContext(),
        prompt_version="personal-analyst-v13",
        tools=tuple(
            AnalyticalToolTrace(
                sequence=sequence,
                call=call,
                output_sha256=f"{sequence}" * 64,
                reference_ids=(),
                tool_version="analytical-tools-v8",
                plugin="harbor/tool-" + call.tool.replace("_", "-"),
            )
            for sequence, call in enumerate(calls, start=1)
        ),
        dispatches=2,
        outcome="completed",
        connection_generation="test-generation",
        provider="harbor/model-personal-chatgpt",
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            session.add(
                ConversationRow(
                    id=CONVERSATION,
                    user_id=OWNER,
                    title="Graph tools",
                    created_at=TIMESTAMP,
                    updated_at=TIMESTAMP,
                )
            )
            session.add(
                JobRow(
                    id=RUN_ID,
                    user_id=OWNER,
                    kind="chat",
                    status="completed",
                    payload_json=run.model_dump_json(),
                    created_at=TIMESTAMP,
                )
            )
            await session.flush()
            session.add(
                ChatTurnRow(
                    id=RUN_ID,
                    conversation_id=CONVERSATION,
                    sequence=1,
                    request_id=REQUEST_ID,
                    selected_ids=[],
                )
            )
            session.add(
                AnalyticalTraceRow(
                    run_id=RUN_ID, user_id=OWNER, payload_json=trace.model_dump_json()
                )
            )
    finally:
        await database.close()


async def row_counts(settings: Settings) -> dict[str, int]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            tables = list(
                await session.scalars(
                    text(
                        "SELECT table_name FROM information_schema.tables WHERE table_schema = "
                        "current_schema() AND table_type = 'BASE TABLE' ORDER BY table_name"
                    )
                )
            )
            return {
                table: await session.scalar(text(f'SELECT count(*) FROM "{table}"'))  # noqa: S608 - names come from information_schema
                for table in tables
            }
    finally:
        await database.close()


async def test_a_backup_whose_traces_use_no_graph_field_keeps_its_format_and_bytes(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given a personal turn whose trace calls inspect_object without any graph-tool field.
    await seed_trace(settings, AnalyticalToolCall(tool="inspect_object", object_id="O001"))
    # When it is backed up, and backed up again choosing the format as before format 27.
    current = settings.data_dir / "current.json"
    await export_backup(settings, current)
    monkeypatch.setattr("harbor.analytical_backup.needs_format", lambda *_: False)
    before = settings.data_dir / "before.json"
    await export_backup(settings, before)
    payload = Envelope.model_validate_json(current.read_text()).payload
    print(f"{current}: version {read_backup(current).version}, {len(current.read_bytes())} bytes")
    print(f"{before}: version {read_backup(before).version}, {len(before.read_bytes())} bytes")
    # Then both files hold the same bytes, in today's format, with the trace written as before.
    assert current.read_bytes() == before.read_bytes()
    assert read_backup(current).version == LEGACY_FORMAT
    assert f'"analytical_traces":[{LEGACY_TRACE}]' in payload
    for field in GRAPH_CALLS:
        assert f'"{field}"' not in payload


@pytest.mark.parametrize("field", GRAPH_CALLS)
async def test_a_trace_call_with_a_graph_field_selects_format_27(
    settings: Settings, field: str
) -> None:
    # Given a personal turn whose trace has one call that sets one graph-tool field.
    call = GRAPH_CALLS[field]
    await seed_trace(settings, call)
    # When it is backed up.
    archive = settings.data_dir / "graph-call.json"
    await export_backup(settings, archive)
    # Then the backup uses format 27 and keeps the field.
    snapshot = read_backup(archive)
    assert snapshot.version == 27
    assert snapshot.analytical_traces[0].tools[0].call == call
    assert f'"{field}"' in Envelope.model_validate_json(archive.read_text()).payload


@pytest.mark.parametrize(
    ("update", "needed"),
    [({}, False), ({"object_id": "O001", "query": "harbour"}, False)]
    + [(GRAPH_CALLS[field].model_dump(include={field}), True) for field in GRAPH_CALLS],
    ids=["defaults", "older fields", *GRAPH_CALLS],
)
def test_only_a_call_with_a_graph_field_needs_format_27(
    update: dict[str, Any], needed: bool
) -> None:
    from harbor.analytical_backup import needs_format

    # Given a trace with a plain search call and a call that may set a graph-tool field.
    trace = AnalyticalTrace(
        run_id=RUN_ID,
        user_id=OWNER,
        model="scripted-model",
        context=AnalyticalContext(),
        tools=tuple(
            AnalyticalToolTrace(
                sequence=sequence, call=call, output_sha256="0" * 64, reference_ids=()
            )
            for sequence, call in enumerate(
                [
                    AnalyticalToolCall(tool="search_evidence", query="crates"),
                    AnalyticalToolCall(tool="analyze_path", **update),
                ],
                start=1,
            )
        ),
        outcome="completed",
        connection_generation="test-generation",
    )
    # When the writer picks a format, then only a graph-tool field needs format 27.
    assert needs_format([trace]) is needed
    assert needs_format([]) is False


@pytest.mark.parametrize("label", [26, 21, 14])
async def test_a_restore_refuses_graph_tool_calls_labelled_below_format_27(
    settings: Settings, restore_settings: Settings, label: int
) -> None:
    # Given a backup whose trace calls analyze_path with a second object, labelled older.
    await seed_trace(settings, GRAPH_CALLS["other_object_id"])
    archive = settings.data_dir / "graph-call.json"
    await export_backup(settings, archive)
    relabelled = settings.data_dir / f"labelled-{label}.json"
    write_backup(
        relabelled, read_backup(archive).model_copy(update={"version": label}).model_dump_json()
    )
    # And an empty, initialized database to restore into.
    database = Database(restore_settings)
    try:
        await database.initialize()
    finally:
        await database.close()
    before = await row_counts(restore_settings)
    # When the relabelled backup is restored.
    with pytest.raises(MaintenanceError) as refused:
        await import_backup(restore_settings, relabelled)
    # Then the restore says why and writes no row.
    assert str(refused.value) == REFUSED
    assert await row_counts(restore_settings) == before
    assert (before["workspace_meta"], before["jobs"], before["analytical_traces"]) == (0, 0, 0)


async def test_a_format_27_backup_restores_and_backs_up_to_the_same_bytes(
    settings: Settings, restore_settings: Settings
) -> None:
    # Given a backup whose trace sets every graph-tool field across a path and a view call.
    path = AnalyticalToolCall(
        tool="analyze_path",
        object_id="O001",
        other_object_id="O002",
        max_hops=3,
        follow_direction=True,
    )
    await seed_trace(settings, path, GRAPH_CALLS["object_ids"])
    archive = settings.data_dir / "graph-tools.json"
    await export_backup(settings, archive)
    # When it is restored into an empty database and backed up again.
    await import_backup(restore_settings, archive)
    again = restore_settings.data_dir / "again.json"
    await export_backup(restore_settings, again)
    # Then both backups use format 27, hold the same calls and have the same bytes.
    restored = read_backup(again)
    print(f"{archive}: version {read_backup(archive).version}, {len(archive.read_bytes())} bytes")
    print(f"{again}: version {restored.version}, {len(again.read_bytes())} bytes")
    assert (read_backup(archive).version, restored.version) == (27, 27)
    assert [step.call for step in restored.analytical_traces[0].tools] == [
        path,
        GRAPH_CALLS["object_ids"],
    ]
    assert again.read_bytes() == archive.read_bytes()
