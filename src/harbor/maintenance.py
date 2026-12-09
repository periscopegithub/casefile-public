import json
import re
from base64 import b64decode
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Final

from pydantic import Field, JsonValue, ValidationError, model_validator
from sqlalchemy import select

from harbor import (
    ai_events,
    analytical_backup,
    assistant_backup,
    dashboard_backup,
    org_store,
    plugin_switch_backup,
    stamping,
    summary_backup,
)
from harbor.action_backup import (
    ActionTypeArchive,
    export_action_types,
    has_action_types,
    restore_action_types,
    validate_action_types,
)
from harbor.change_feed import changes_off, restart_feeds
from harbor.chat_contracts import BackupChatTurn, BackupConversation
from harbor.chat_records import conversation_contract
from harbor.chat_rows import ChatTurnRow, ConversationRow
from harbor.config import Settings
from harbor.database import (
    WORKSPACE_ID,
    Database,
    JobRow,
    UsageRow,
    WorkspaceMetaRow,
)
from harbor.dataset_backup import DatasetArchive, dataset_files, export_datasets, restore_datasets
from harbor.dataset_backup_validation import validate_dataset_jobs, validate_datasets
from harbor.evidence_files import write_payload
from harbor.graph_contracts import BackupGraphView
from harbor.graph_views import GraphViewRow, view_contract
from harbor.import_backup import (
    ImportArchive,
    MaintenanceError,
    backup_files,
    export_imports,
    restore_imports,
    validate_imports,
)
from harbor.maintenance_contracts import (
    NOT_ONTOGRAPH,
    BackupAdminEvent,
    BackupDataSource,
    BackupGrant,
    BackupJob,
    BackupTeam,
    BackupUser,
    Envelope,
    OrgArchive,
)
from harbor.object_set_backup import (
    SavedObjectSetArchive,
    export_saved_sets,
    restore_saved_sets,
    validate_saved_sets,
)
from harbor.ontology_history_backup import (
    RecordVersionArchive,
    export_record_versions,
    history_stamped,
    restore_record_versions,
    validate_record_versions,
)
from harbor.ontology_writes import replace_ontology, stamped
from harbor.org_rows import DataSourceRow, OrgEventRow, TeamRow, TeamSourceAccessRow, UserRow
from harbor.org_rules import TEAM_FIELDS, TEAM_ID
from harbor.pipeline_backup_validation import validate_pipeline_format
from harbor.plugin_switch_rows import PluginSwitchRow
from harbor.quality_backup import export_quality, restore_quality
from harbor.quality_backup_validation import validate_quality_format, validate_quality_jobs
from harbor.schemas import Workspace
from harbor.source_policy import payload_sources
from harbor.store import load_workspace, save_workspace
from harbor.summary_backup_validation import validate_summaries
from harbor.trigger_backup import (
    TriggerArchive,
    export_triggers,
    has_triggers,
    restore_triggers,
    validate_triggers,
)
from harbor.type_backup import (
    TypeSchemaArchive,
    export_type_states,
    needs_format,
    restore_type_states,
    validate_type_schema,
)

SOURCES_MALFORMED: Final = "Backup data sources must be distinct and well formed"
SOURCE_MISSING: Final = "A backed-up value names a data source the backup does not hold"
ORG_MALFORMED: Final = "Backup Teams must form one tree under an active root"
USERS_MALFORMED: Final = "Backup users need distinct, well-formed staff ids and e-mails"
GRANTS_MALFORMED: Final = "Backup grants must name backed-up Teams and data sources"
# The shapes the teams and data_sources tables accept: an export always passes, and a restore
# never fails on a source row.
TEAM_SOURCE: Final = re.compile(r"T[0-9]{4,}")
SEED_SOURCE: Final = re.compile(r"seed-[a-z0-9]+(-[a-z0-9]+)*")
LABEL_MAX: Final = 300
SOURCE_ID_MAX: Final = 100
TEAM_ID_MAX: Final = 20
EVENT_TEXT_MAX: Final = 100
INT4_MAX: Final = 2**31 - 1
INT8_MAX: Final = 2**63 - 1


class Backup(
    ImportArchive,
    DatasetArchive,
    summary_backup.SummaryArchive,
    dashboard_backup.DashboardArchive,
    analytical_backup.AnalyticalArchive,
    ai_events.AdminEventArchive,
    plugin_switch_backup.PluginSwitchArchive,
    RecordVersionArchive,
    ActionTypeArchive,
    SavedObjectSetArchive,
    TypeSchemaArchive,
    TriggerArchive,
):
    version: int = Field(default=21, ge=2, le=27)
    graph_views: list[BackupGraphView] = Field(default_factory=list)
    conversations: list[BackupConversation] = Field(default_factory=list)
    chat_turns: list[BackupChatTurn] = Field(default_factory=list)
    workspaces: list[Workspace]
    teams: list[BackupTeam] = Field(default_factory=list, exclude_if=lambda v: not v)
    users: list[BackupUser] = Field(default_factory=list, exclude_if=lambda v: not v)
    data_sources: list[BackupDataSource] = Field(default_factory=list)
    team_source_access: list[BackupGrant] = Field(default_factory=list, exclude_if=lambda v: not v)
    admin_events: list[BackupAdminEvent] = Field(default_factory=list, exclude_if=lambda v: not v)
    jobs: list[BackupJob]
    files: dict[str, str]
    model_usage: dict[str, int]

    @model_validator(mode="after")
    def check_pipeline_format(self) -> "Backup":
        from harbor.admin_test_backup import validate_admin_tests

        if len(self.workspaces) > 1:
            raise MaintenanceError("A backup holds at most one workspace")
        if self.teams or self.users or self.team_source_access or self.admin_events:
            validate_org(self)
        validate_admin_tests(self.jobs, self.version)
        validate_pipeline_format(self, self.version, self.jobs)
        validate_quality_format(self, self.version, self.jobs)
        summary_backup.validate_summary_format(self, self.version, self.jobs)
        dashboard_backup.validate_dashboard_format(self, self.version)
        analytical_backup.validate_analytical(self, self.version, self.jobs)
        ai_events.validate_events(self, self.version)
        plugin_switch_backup.validate_switches(self, self.version)
        validate_record_versions(self, self.version, self.workspaces)
        validate_action_types(self, self.version, self.workspaces, self.record_versions)
        validate_saved_sets(
            self, self.version, self.workspaces, {user.staff_id for user in self.users}
        )
        validate_sources(self)
        validate_type_schema(self, self.version, self.workspaces)
        validate_triggers(self, self.version, self.workspaces)
        assistant_backup.require_format(self)
        assistant_backup.validate(self)
        return self


def timestamp(value: str | None) -> bool:
    """Whether a restore can store `value` in a timestamp column (None stores the default)."""
    if value is None:
        return True
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def team_malformed(team: BackupTeam) -> bool:
    fields = {name: getattr(team, name) for name in TEAM_FIELDS}
    return (
        TEAM_ID.fullmatch(team.id) is None
        or len(team.id) > TEAM_ID_MAX
        or int(team.id[1:]) > INT8_MAX
        or max(team.version, team.access_version) > INT4_MAX
        or not timestamp(team.created_at)
        or not timestamp(team.removed_at)
        or org_store.team_problem({**fields, "function": team.function}) is not None
        or any(value != value.strip() for value in fields.values())
    )


def user_malformed(user: BackupUser, teams: set[str]) -> bool:
    name = user.display_name
    email = user.sign_in_email
    return (
        org_store.staff_id_problem(user.staff_id) is not None
        or name != name.strip()
        or not 1 <= len(name) <= org_store.DISPLAY_NAME_MAX
        or org_store.has_control(name)
        or (
            email is not None
            and (
                email != email.strip().lower()
                or not 3 <= len(email) <= org_store.EMAIL_MAX
                or org_store.EMAIL.fullmatch(email) is None
                or org_store.has_control(email)
            )
        )
        or (user.team_id is not None and user.team_id not in teams)
        or user.version > INT4_MAX
        or not timestamp(user.created_at)
    )


def unstorable(value: JsonValue) -> bool:
    """PostgreSQL text and jsonb refuse NUL, and a lone surrogate can't be encoded."""
    if isinstance(value, str):
        return any(char == "\x00" or "\ud800" <= char <= "\udfff" for char in value)
    if isinstance(value, dict):
        return any(unstorable(key) or unstorable(item) for key, item in value.items())
    if isinstance(value, list):
        return any(map(unstorable, value))
    return False


def events_malformed(events: list[BackupAdminEvent]) -> bool:
    ids = [event.id for event in events]
    return len(set(ids)) != len(ids) or any(
        event.id > INT8_MAX
        or len(event.actor) > EVENT_TEXT_MAX
        or len(event.target) > EVENT_TEXT_MAX
        or not timestamp(event.recorded_at)
        or unstorable([event.actor, event.target, event.payload])
        for event in events
    )


def validate_org(snapshot: Backup) -> None:
    teams = {team.id: team for team in snapshot.teams}
    roots = [team for team in snapshot.teams if team.parent_id is None]
    # The other org sections need the tree, so they never come without it.
    if (
        not teams
        or len(teams) != len(snapshot.teams)
        or any(map(team_malformed, snapshot.teams))
        or len(roots) != 1
        or roots[0].id != stamping.ROOT_SOURCE
        or roots[0].removed_at is not None
        or any(
            team.parent_id is not None
            and (team.parent_id == team.id or team.parent_id not in teams)
            for team in snapshot.teams
        )
        or events_malformed(snapshot.admin_events)
    ):
        raise MaintenanceError(ORG_MALFORMED)
    for team in snapshot.teams:
        seen = {team.id}
        parent = team.parent_id
        while parent is not None:
            if parent in seen:
                raise MaintenanceError(ORG_MALFORMED)
            seen.add(parent)
            parent = teams[parent].parent_id
    staff = [user.staff_id.casefold() for user in snapshot.users]
    emails = [user.sign_in_email for user in snapshot.users if user.sign_in_email is not None]
    if (
        len(set(staff)) != len(staff)
        or len(set(emails)) != len(emails)
        or any(user_malformed(user, set(teams)) for user in snapshot.users)
    ):
        raise MaintenanceError(USERS_MALFORMED)
    # An org without users is valid: a Supabase-mode init creates none.
    if snapshot.users and not any(user.active and user.is_admin for user in snapshot.users):
        raise MaintenanceError(org_store.LAST_ADMIN)


def require_org(snapshot: Backup) -> None:
    if not snapshot.teams:
        raise MaintenanceError(ORG_MALFORMED)


def cited_sources(snapshot: Backup) -> set[str]:
    # History outlives its records and restores verbatim, so its sources count as much as theirs.
    cited = {upload.data_source_id for upload in snapshot.dataset_uploads}
    for workspace in snapshot.workspaces:
        cited |= {item.data_source_id for item in workspace.evidence}
        # Any proposal's recorded Team stamps it when approved or names it in the record.
        cited |= {p.proposer_team_id for p in workspace.proposals if p.proposer_team_id}
        cited |= {note.data_source_id for note in workspace.notes}
        cited |= {hypothesis.data_source_id for hypothesis in workspace.hypotheses}
        cited |= {task.data_source_id for task in workspace.tasks}
        ontology = workspace.ontology
        if ontology is None:
            continue
        for obj in ontology.objects:
            cited |= {obj.name_source_id, obj.description_source_id, *obj.property_sources.values()}
        cited |= {candidate.data_source_id for candidate in ontology.assertions}
        cited |= {link.data_source_id for link in ontology.links}
    cited |= {dashboard.data_source_id for dashboard in snapshot.dashboards}
    for firing in snapshot.trigger_firings:
        cited |= set(firing.read_sources or ())
    for entry in snapshot.record_versions:
        cited |= payload_sources(entry.payload or {})
    # A blank source is the root's once the org is backed up; model-only archives have none.
    if "" in cited and snapshot.teams:
        cited.add(stamping.ROOT_SOURCE)
    return cited - {""}


def well_formed(source: BackupDataSource) -> bool:
    if source.label != source.label.strip() or not 1 <= len(source.label) <= LABEL_MAX:
        return False
    if len(source.id) > SOURCE_ID_MAX or unstorable(source.label):
        return False
    if not timestamp(source.created_at):
        return False
    if source.kind == "team":
        return TEAM_SOURCE.fullmatch(source.id) is not None and source.team_id == source.id
    return SEED_SOURCE.fullmatch(source.id) is not None and source.team_id is None


def validate_sources(snapshot: Backup) -> None:
    listed = [source.id for source in snapshot.data_sources]
    if len(set(listed)) != len(listed) or not all(map(well_formed, snapshot.data_sources)):
        raise MaintenanceError(SOURCES_MALFORMED)
    teams = {team.id for team in snapshot.teams}
    if teams and teams != {s.id for s in snapshot.data_sources if s.kind == "team"}:
        raise MaintenanceError(SOURCES_MALFORMED)
    grants = [(grant.team_id, grant.source_id) for grant in snapshot.team_source_access]
    if len(set(grants)) != len(grants) or any(
        team_id not in teams or source_id not in listed or source_id == team_id
        for team_id, source_id in grants
    ):
        raise MaintenanceError(GRANTS_MALFORMED)
    if not cited_sources(snapshot) <= {*listed, stamping.ROOT_SOURCE}:
        raise MaintenanceError(SOURCE_MISSING)


def restorable(snapshot: Backup) -> None:
    """Refuse, before any database work, an archive this build cannot restore as it was."""
    if snapshot.version >= 20 and (
        any(
            workspace.ontology is not None and not stamped(workspace.ontology)
            for workspace in snapshot.workspaces
        )
        or not history_stamped(snapshot)
    ):
        raise MaintenanceError(SOURCE_MISSING)


async def export_backup(settings: Settings, destination: Path) -> None:
    if destination.exists():
        raise MaintenanceError("Backup destination already exists")
    database = Database(settings)
    try:
        async with database.sessions() as session:
            await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            jobs = list(await session.scalars(select(JobRow)))
            if any(j.status in {"queued", "running"} for j in jobs):
                raise MaintenanceError("Finish or cancel jobs and stop the worker before backup")
            workspaces = (
                [await load_workspace(session)]
                if await session.get(WorkspaceMetaRow, WORKSPACE_ID) is not None
                else []
            )
            org = await org_store.export_org(session)
            imported = await export_imports(session)
            datasets = await export_datasets(session)
            quality = await export_quality(session)
            summaries = await summary_backup.export_summaries(session)
            dashboards = await dashboard_backup.export_dashboards(session)
            record_versions = await export_record_versions(session)
            action_types_present = await has_action_types(session)
            action_types = await export_action_types(session)
            saved_sets = await export_saved_sets(session)
            type_states = await export_type_states(session)
            triggers = await export_triggers(session)
            analytical_traces = await analytical_backup.export_analytical(session)
            chat_turns = [
                BackupChatTurn.model_validate(row, from_attributes=True)
                for row in await session.scalars(select(ChatTurnRow))
            ]
            snapshot = Backup(
                analytical_traces=analytical_traces,
                ai_admin_events=await ai_events.export_events(session),
                plugin_switches=await plugin_switch_backup.export_switches(session),
                record_versions=record_versions or [],
                **action_types.model_dump(),
                saved_object_sets=saved_sets,
                type_states=type_states,
                **triggers.model_dump(),
                version=27
                if analytical_backup.needs_format(analytical_traces)
                else 26
                if assistant_backup.needs_format(chat_turns, workspaces)
                else 25
                if has_triggers(triggers)
                else 24
                if needs_format(type_states, workspaces)
                else 22
                if saved_sets
                else 21
                if action_types_present
                else 20
                if record_versions is not None
                else 19,
                **(
                    datasets.model_dump()
                    | quality.model_dump()
                    | summaries.model_dump()
                    | dashboards.model_dump()
                ),
                imports=imported.imports,
                external_identities=imported.external_identities,
                conversations=[
                    BackupConversation(
                        **conversation_contract(row).model_dump(), user_id=row.user_id
                    )
                    for row in await session.scalars(select(ConversationRow))
                ],
                chat_turns=chat_turns,
                graph_views=[
                    BackupGraphView(**view_contract(row).model_dump(), user_id=row.user_id)
                    for row in await session.scalars(select(GraphViewRow))
                ],
                workspaces=workspaces,
                **org.model_dump(),
                files={
                    **backup_files(settings, workspaces, imported.imports),
                    **dataset_files(settings, datasets),
                },
                model_usage={row.day: row.calls for row in await session.scalars(select(UsageRow))},
                jobs=[
                    BackupJob(
                        id=j.id,
                        user_id=j.user_id,
                        kind=j.kind,
                        status=j.status,
                        payload_json=j.payload_json,
                        created_at=j.created_at.isoformat(),
                        attempts=j.attempts,
                        error=j.error,
                        deduplication_key=j.deduplication_key,
                    )
                    for j in jobs
                ],
            )
        payload = snapshot.model_dump_json()
        envelope = Envelope(payload=payload, sha256=sha256(payload.encode()).hexdigest())
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("x", encoding="utf-8") as output:
            output.write(envelope.model_dump_json())
        destination.chmod(0o600)
    finally:
        await database.close()


async def import_backup(settings: Settings, source: Path) -> None:
    from datetime import datetime

    try:
        raw = json.loads(source.read_text())
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise MaintenanceError(NOT_ONTOGRAPH) from None
    if (
        not isinstance(raw, dict)
        or raw.get("format") != "ontograph-backup"
        or type(raw.get("version")) is not int
        or raw["version"] != 2
    ):
        raise MaintenanceError(NOT_ONTOGRAPH)
    try:
        envelope = Envelope.model_validate(raw)
    except ValidationError:
        raise MaintenanceError(NOT_ONTOGRAPH) from None
    if sha256(envelope.payload.encode()).hexdigest() != envelope.sha256:
        raise MaintenanceError("Backup checksum mismatch")
    snapshot = Backup.model_validate_json(envelope.payload)
    files = {
        digest: b64decode(encoded, validate=True) for digest, encoded in snapshot.files.items()
    }
    if any(sha256(payload).hexdigest() != digest for digest, payload in files.items()):
        raise MaintenanceError("Original source checksum mismatch")
    if any(not workspace.meta.synthetic for workspace in snapshot.workspaces):
        raise MaintenanceError("Only synthetic workspaces are supported")
    for workspace in snapshot.workspaces:
        for item in workspace.evidence:
            if sha256(item.content.encode()).hexdigest() != item.sha256:
                raise MaintenanceError("Source checksum mismatch")
            if item.file_sha256 not in files:
                raise MaintenanceError("Original source missing from backup")
    validate_imports(snapshot, snapshot.workspaces, files)
    validate_datasets(snapshot, snapshot.workspaces, files)
    validate_dataset_jobs(snapshot, snapshot.jobs)
    validate_quality_jobs(snapshot, snapshot.jobs)
    validate_summaries(snapshot, files)
    dashboard_backup.validate_dashboards(snapshot)
    require_org(snapshot)
    restorable(snapshot)
    database = Database(settings)
    try:
        await database.initialize()
        async with database.sessions.begin() as session:
            if (
                await session.scalar(select(WorkspaceMetaRow.id).limit(1))
                or await session.scalar(select(TeamRow.id).limit(1))
                or await session.scalar(select(UserRow.staff_id).limit(1))
                or await session.scalar(select(DataSourceRow.id).limit(1))
                or await session.scalar(select(TeamSourceAccessRow.team_id).limit(1))
                or await session.scalar(select(OrgEventRow.id).limit(1))
                or await session.scalar(select(ai_events.AdminEventRow.id).limit(1))
                or await session.scalar(select(JobRow.id).limit(1))
                or await session.scalar(select(PluginSwitchRow.scope).limit(1))
            ):
                raise MaintenanceError(
                    "Restore requires an empty database; existing data was not changed"
                )
            await changes_off(session)
            await org_store.restore_org(
                session,
                OrgArchive(
                    teams=snapshot.teams,
                    users=snapshot.users,
                    data_sources=snapshot.data_sources,
                    team_source_access=snapshot.team_source_access,
                    admin_events=snapshot.admin_events,
                ),
            )
            for workspace in snapshot.workspaces:
                await save_workspace(session, workspace)
                await replace_ontology(
                    session, workspace, stamping.restore_cause(source.name), history=False
                )
                for item in workspace.evidence:
                    write_payload(settings.data_dir, files[item.file_sha256])
            await session.flush()
            await restore_record_versions(
                session, snapshot, snapshot.version, snapshot.workspaces, source.name
            )
            await restore_action_types(session, snapshot)
            await restore_imports(session, snapshot, settings)
            await restore_datasets(session, snapshot)
            await restore_quality(session, snapshot)
            for upload in snapshot.dataset_uploads:
                write_payload(settings.data_dir, files[upload.source_sha256])
            for view in snapshot.graph_views:
                session.add(
                    GraphViewRow(
                        user_id=view.user_id,
                        id=view.id,
                        name=view.name,
                        version=view.version,
                        payload=view.state.model_dump(mode="json"),
                    )
                )
            await session.flush()
            await restore_type_states(session, snapshot)
            await restore_triggers(session, snapshot)
            restore_saved_sets(session, snapshot)
            for day, calls in snapshot.model_usage.items():
                await session.merge(UsageRow(day=day, calls=calls))
            for job in snapshot.jobs:
                data = job.model_dump(exclude={"created_at"})
                session.add(JobRow(**data, created_at=datetime.fromisoformat(job.created_at)))
            await session.flush()
            await summary_backup.restore_summaries(session, snapshot)
            await dashboard_backup.restore_dashboards(session, snapshot)
            await analytical_backup.restore_analytical(session, snapshot)
            await ai_events.restore_events(session, snapshot)
            await plugin_switch_backup.restore_switches(session, snapshot)
            for conversation in snapshot.conversations:
                session.add(
                    ConversationRow(
                        **conversation.model_dump(exclude={"created_at", "updated_at"}),
                        created_at=datetime.fromisoformat(conversation.created_at),
                        updated_at=datetime.fromisoformat(conversation.updated_at),
                    )
                )
            await session.flush()
            for turn in sorted(snapshot.chat_turns, key=lambda t: (t.conversation_id, t.sequence)):
                session.add(ChatTurnRow(**turn.model_dump()))
            await session.flush()
            await restart_feeds(session)
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        (settings.data_dir / "personal-reconnect-required").touch(mode=0o600)
    finally:
        await database.close()
