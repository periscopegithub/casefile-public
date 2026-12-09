from datetime import datetime

from pydantic import JsonValue
from sqlalchemy import (
    ARRAY,
    BigInteger,
    CheckConstraint,
    DateTime,
    SmallInteger,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from harbor.database import Base


class ChangeHeadRow(Base):
    __tablename__ = "change_heads"
    __table_args__ = (CheckConstraint("id = 1", name="change_heads_singleton"),)
    id: Mapped[int] = mapped_column(
        SmallInteger, primary_key=True, autoincrement=False, server_default=text("1")
    )
    seq: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    epoch: Mapped[str] = mapped_column(String(36))
    cipher_key: Mapped[str] = mapped_column(String(64))


class ChangeSetRow(Base):
    __tablename__ = "change_sets"
    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    topics: Mapped[list[str]] = mapped_column(ARRAY(String(20)))
    refs: Mapped[dict[str, JsonValue]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    actor: Mapped[str] = mapped_column(String(200))
    cause_kind: Mapped[str] = mapped_column(String(40))
    cause_id: Mapped[str] = mapped_column(String(200))
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


# One change set per transaction. The workspace row is locked before the head, so writers that
# already hold the workspace keep their order, and the head's row lock lasts until commit:
# seq order is commit order. The transaction-local setting remembers the seq for later calls.
CIPHER_KEY = """
CREATE OR REPLACE FUNCTION harbor_cipher_key() RETURNS text LANGUAGE sql AS $$
    SELECT replace(gen_random_uuid()::text, '-', '') || replace(gen_random_uuid()::text, '-', '')
$$
"""
NEXT_CHANGE = """
CREATE OR REPLACE FUNCTION harbor_next_change(
    p_topic text, p_actor text, p_kind text, p_id text, p_refs jsonb
) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
    held text := current_setting('harbor.change', true);
    assigned bigint;
    key text;
BEGIN
    IF current_setting('harbor.changes_off', true) = 'on' THEN
        RETURN NULL;
    END IF;
    IF held IS NULL OR held = '' THEN
        PERFORM 1 FROM workspace_meta WHERE id = 1 FOR UPDATE;
        INSERT INTO change_heads (id, seq, epoch, cipher_key)
            VALUES (1, 0, gen_random_uuid()::text, harbor_cipher_key())
            ON CONFLICT DO NOTHING;
        UPDATE change_heads SET seq = seq + 1 WHERE id = 1 RETURNING seq INTO assigned;
        INSERT INTO change_sets (seq, topics, refs, actor, cause_kind, cause_id)
            VALUES (assigned, ARRAY[p_topic], coalesce(p_refs, '{}'::jsonb),
                    p_actor, p_kind, p_id);
        PERFORM set_config('harbor.change', assigned::text, true);
        RETURN assigned;
    END IF;
    assigned := held::bigint;
    UPDATE change_sets SET topics = topics || p_topic
        WHERE seq = assigned AND NOT p_topic = ANY(topics);
    IF p_refs IS NOT NULL AND p_refs <> '{}'::jsonb THEN
        FOR key IN SELECT jsonb_object_keys(p_refs) LOOP
            UPDATE change_sets
                SET refs = jsonb_set(refs, ARRAY[key],
                                     coalesce(refs -> key, '[]'::jsonb) || (p_refs -> key))
                WHERE seq = assigned;
        END LOOP;
    END IF;
    RETURN assigned;
END
$$
"""

# Every history row joins its transaction's change set, whichever code path inserted it. After the
# first row the set already carries the records topic, so later rows only read the seq back.
STAMP_HISTORY = """
CREATE OR REPLACE FUNCTION harbor_stamp_history() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    held text := current_setting('harbor.records', true);
BEGIN
    IF held IS NOT NULL AND held <> '' THEN
        NEW.change_seq := held::bigint;
        RETURN NEW;
    END IF;
    NEW.change_seq := harbor_next_change('records', NEW.actor, NEW.cause_kind, NEW.cause_id, NULL);
    IF NEW.change_seq IS NOT NULL THEN
        PERFORM set_config('harbor.records', NEW.change_seq::text, true);
    END IF;
    RETURN NEW;
END
$$
"""
STAMP_JOB = """
CREATE OR REPLACE FUNCTION harbor_stamp_job() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF current_setting('harbor.jobs_quiet', true) = 'on' THEN
        RETURN NEW;
    END IF;
    PERFORM harbor_next_change('jobs', NEW.user_id, 'job', NEW.id,
                               jsonb_build_object('jobs', jsonb_build_array(NEW.id)));
    RETURN NEW;
END
$$
"""
# The jobs that join the feed: chat, investigate and admin-test jobs are private.
PRIVATE_JOBS = "NEW.kind NOT IN ('chat', 'investigate', 'admin_test')"
