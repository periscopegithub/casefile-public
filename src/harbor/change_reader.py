import hashlib
import hmac
import re
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import source_policy
from harbor.auth import Identity, Member, require_member
from harbor.change_contracts import FeedCause, FeedEntry, FeedHistoryPage, FeedPage, FeedRecord
from harbor.change_rows import ChangeHeadRow, ChangeSetRow
from harbor.database import EvidenceRow, JobRow
from harbor.ontology_rows import RecordVersionRow
from harbor.schemas import Proposal, Workspace
from harbor.source_policy import ALLOW_ALL, Visibility, shown_versions
from harbor.store import load_workspace
from harbor.viewer_workspace import (
    Lineage,
    hidden_audit_targets,
    hypothesis_view,
    lineage,
    note_visible,
    proposal_visible,
    run_visible,
    visible_jobs,
)

SCAN = 1000
BATCH = 200
SHOWN_RECORDS = 50
RECORD_CHUNK = 500
QUIET_SECONDS = 60
CURSOR = re.compile(r"^([0-9a-f-]{36}):([0-9a-f]{16})$")
EDITOR_TOPICS = frozenset({"actions", "triggers"})
SHARED = frozenset({"notes", "hypotheses", "runs", "merges"})
HIDDEN_CAUSES = frozenset({"dataset_revision", "import", "import_rollback"})


def names(refs: Mapping[str, Any], key: str) -> list[str]:
    value = refs.get(key)
    return [str(item) for item in value] if isinstance(value, list) else []


class FeedRestarted(Exception):
    pass


class BadCursor(Exception):
    pass


# Cursors are a 64-bit block (40-bit seq, 24 random bits) under a 4-round Feistel cipher keyed by
# the feed head. No two cursors are equal, so their values reveal neither how many change sets a
# reader skipped nor whether the position moved; a restore replaces the epoch and the key.
def _round(key: bytes, step: int, half: int) -> int:
    digest = hmac.new(key, bytes([step]) + half.to_bytes(4, "big"), hashlib.sha256).digest()
    return int.from_bytes(digest[:4], "big")


def seal(key: str, seq: int) -> str:
    block = (seq << 24) | secrets.randbits(24)
    left, right = block >> 32, block & 0xFFFFFFFF
    secret = bytes.fromhex(key)
    for step in range(4):
        left, right = right, left ^ _round(secret, step, right)
    return ((left << 32) | right).to_bytes(8, "big").hex()


def unseal(key: str, token: str) -> int:
    block = int(token, 16)
    left, right = block >> 32, block & 0xFFFFFFFF
    secret = bytes.fromhex(key)
    for step in reversed(range(4)):
        left, right = right ^ _round(secret, step, left), left
    return ((left << 32) | right) >> 24


@dataclass
class Head:
    seq: int
    epoch: str
    key: str

    def cursor(self, seq: int) -> str:
        return f"{self.epoch}:{seal(self.key, seq)}"

    def position(self, cursor: str) -> int:
        match = CURSOR.match(cursor)
        if match is None:
            raise BadCursor("This cursor is not valid")
        if match.group(1) != self.epoch:
            raise FeedRestarted("The change feed restarted; reload")
        seq = unseal(self.key, match.group(2))
        if seq > self.seq:
            raise BadCursor("This cursor is not valid")
        return seq


async def load_head(session: AsyncSession) -> Head:
    row = await session.get(ChangeHeadRow, 1)
    if row is None:
        await session.execute(
            text(
                "INSERT INTO change_heads (id, seq, epoch, cipher_key) "
                "VALUES (1, 0, gen_random_uuid()::text, harbor_cipher_key()) "
                "ON CONFLICT DO NOTHING"
            )
        )
        row = await session.get(ChangeHeadRow, 1)
    if row is None:
        raise HTTPException(404, "Not found")
    return Head(seq=row.seq, epoch=row.epoch, key=row.cipher_key)


@dataclass
class Reader:
    session: AsyncSession
    user_id: str
    visibility: Visibility
    member: Member
    workspace: Workspace | None = None
    proposals: dict[str, Proposal] = field(default_factory=dict)
    seen: Lineage | None = None
    jobs: dict[str, bool] = field(default_factory=dict)

    @property
    def restricted(self) -> bool:
        return self.visibility is not ALLOW_ALL

    async def stored(self) -> Workspace:
        if self.workspace is None:
            self.workspace = await load_workspace(self.session, ontology=False)
            self.proposals = {p.id: p for p in self.workspace.proposals}
        return self.workspace

    async def reader_lineage(self) -> Lineage:
        if self.seen is None:
            self.seen = await lineage(self.session, self.visibility, self.member)
        return self.seen

    async def proposal_shown(self, proposal_id: str) -> bool:
        await self.stored()
        proposal = self.proposals.get(proposal_id)
        if proposal is None:
            return False
        if not self.restricted:
            return True
        return proposal_visible(proposal, await self.reader_lineage())

    async def field_shown(self, name: str, ids: Sequence[str]) -> bool:
        """A field change shows only while one of the records it changed is visible to her, for
        every reader alike, so reading all sources reads the feed a full reader reads."""
        if name not in SHARED or not ids:
            return False
        if not self.restricted:
            return True
        workspace, seen = await self.stored(), await self.reader_lineage()
        wanted = set(ids)
        if name == "notes":
            return any(n.id in wanted and note_visible(n, seen) for n in workspace.notes)
        if name == "hypotheses":
            return any(
                h.id in wanted and hypothesis_view(h, seen) is not None
                for h in workspace.hypotheses
            )
        if name == "runs":
            return any(r.id in wanted and run_visible(r, seen) for r in workspace.runs)
        return any(
            seen.allows_records({merged, workspace.merges.get(merged, merged)}) for merged in wanted
        )

    async def evidence_shown(self, ids: Sequence[str]) -> list[str]:
        if not self.restricted or not ids:
            return list(ids)
        statement = select(EvidenceRow.id).where(EvidenceRow.id.in_(ids))
        return list(await self.session.scalars(self.visibility.evidence(statement, EvidenceRow)))

    async def jobs_shown(self, ids: Sequence[str]) -> list[str]:
        missing = {i for i in ids if i not in self.jobs}
        if missing:
            rows = list(await self.session.scalars(select(JobRow).where(JobRow.id.in_(missing))))
            shown = {row.id for row in await visible_jobs(self.session, self.visibility, rows)}
            self.jobs.update({job_id: job_id in shown for job_id in missing})
        return [i for i in ids if self.jobs[i]]

    async def records(self, seq: int) -> tuple[list[FeedRecord], bool]:
        shown: list[RecordVersionRow] = []
        offset = 0
        while len(shown) <= SHOWN_RECORDS:
            rows = list(
                await self.session.scalars(
                    select(RecordVersionRow)
                    .where(RecordVersionRow.change_seq == seq)
                    .order_by(RecordVersionRow.id)
                    .offset(offset)
                    .limit(RECORD_CHUNK)
                )
            )
            if not rows:
                break
            offset += len(rows)
            shown += [v.row for v in await shown_versions(self.session, self.visibility, rows)]
        return (
            [
                FeedRecord(kind=r.kind, id=r.record_id, operation=r.operation)  # type: ignore[arg-type]
                for r in shown[:SHOWN_RECORDS]
            ],
            len(shown) > SHOWN_RECORDS,
        )

    async def cause(self, row: ChangeSetRow) -> FeedCause:
        shown = row.cause_id
        if row.cause_kind == "proposal" and not await self.proposal_shown(row.cause_id):
            shown = None
        elif row.cause_kind == "job" and not await self.jobs_shown([row.cause_id]):
            shown = None
        elif row.cause_kind in HIDDEN_CAUSES and self.restricted:
            hidden = await hidden_audit_targets(
                self.session, self.visibility, {row.cause_id}, reader_id=self.user_id
            )
            shown = None if hidden else row.cause_id
        return FeedCause(kind=row.cause_kind, id=shown)

    async def entry(self, row: ChangeSetRow) -> FeedEntry | None:
        refs = row.refs or {}
        topics: list[str] = []
        records: list[FeedRecord] = []
        more = False
        proposals: list[str] = []
        jobs: list[str] = []
        if "records" in row.topics:
            records, more = await self.records(row.seq)
            if records:
                topics.append("records")
        if "workspace" in row.topics:
            proposals = [p for p in names(refs, "proposals") if await self.proposal_shown(p)]
            evidence = await self.evidence_shown(names(refs, "evidence"))
            fields = set(names(refs, "fields"))
            shown_fields = {f for f in fields if await self.field_shown(f, names(refs, f))}
            if proposals or evidence or shown_fields:
                topics.append("workspace")
        if "jobs" in row.topics:
            jobs = await self.jobs_shown(names(refs, "jobs"))
            if jobs:
                topics.append("jobs")
        if "types" in row.topics:
            topics.append("types")
        topics += [t for t in row.topics if t in EDITOR_TOPICS]
        if not topics:
            return None
        return FeedEntry(
            at=row.recorded_at.isoformat(),
            actor=row.actor,
            cause=await self.cause(row),
            topics=topics,  # type: ignore[arg-type]
            records=records,
            more_records=more,
            proposals=proposals,
            jobs=jobs,
        )


async def reader(session: AsyncSession, user: Identity) -> Reader:
    member = await require_member(session, user)
    return Reader(
        session=session,
        user_id=user.id,
        visibility=await source_policy.visibility_for(session, member),
        member=member,
    )


async def sets(
    session: AsyncSession, *, after: int | None = None, before: int | None = None
) -> list[ChangeSetRow]:
    statement = select(ChangeSetRow)
    if after is not None:
        statement = statement.where(ChangeSetRow.seq > after).order_by(ChangeSetRow.seq)
    if before is not None:
        statement = statement.where(ChangeSetRow.seq < before).order_by(ChangeSetRow.seq.desc())
    return list(await session.scalars(statement.limit(BATCH)))


async def quiet_since(session: AsyncSession) -> object:
    return await session.scalar(text(f"SELECT now() - interval '{QUIET_SECONDS} seconds'"))


async def read_after(
    session: AsyncSession, user: Identity, after: str | None, limit: int
) -> FeedPage:
    """Visible change sets after a cursor, oldest first.

    The cursor stops at the last visible entry. Change sets after it that the reader cannot see
    are passed over only once they are a minute old, so an immediate re-read returns the same
    entries whether or not something hidden just happened.
    """
    view = await reader(session, user)
    head = await load_head(session)
    if after is None:
        return FeedPage(entries=[], cursor=head.cursor(head.seq))
    position = head.position(after)
    entries: list[FeedEntry] = []
    hidden_tail: list[ChangeSetRow] = []
    scanned = 0
    scan_from = position
    while scanned < SCAN and len(entries) < limit:
        batch = await sets(session, after=scan_from)
        if not batch:
            break
        for row in batch:
            scanned += 1
            scan_from = row.seq
            entry = await view.entry(row)
            if entry is None:
                hidden_tail.append(row)
                continue
            entries.append(entry)
            position = row.seq
            hidden_tail = []
            if len(entries) == limit:
                break
        if len(batch) < BATCH:
            break
    more = len(entries) == limit
    if not more and hidden_tail:
        quiet = await quiet_since(session)
        for row in hidden_tail:
            if row.recorded_at > quiet:  # type: ignore[operator]
                break
            position = row.seq
    return FeedPage(entries=entries, cursor=head.cursor(position), more=more)


async def read_before(
    session: AsyncSession, user: Identity, before: str, limit: int
) -> FeedHistoryPage:
    view = await reader(session, user)
    head = await load_head(session)
    position = head.seq + 1 if before == "head" else head.position(before)
    entries: list[FeedEntry] = []
    scanned = 0
    while scanned < SCAN and len(entries) < limit and position > 1:
        batch = await sets(session, before=position)
        if not batch:
            position = 1
            break
        for row in batch:
            scanned += 1
            position = row.seq
            entry = await view.entry(row)
            if entry is not None:
                entries.append(entry)
                if len(entries) == limit:
                    break
    older = head.cursor(position) if position > 1 else None
    return FeedHistoryPage(entries=entries, older=older)


def refuse(exc: Exception) -> HTTPException:
    if isinstance(exc, FeedRestarted):
        return HTTPException(410, str(exc))
    return HTTPException(422, str(exc))
