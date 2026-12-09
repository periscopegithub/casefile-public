REFUSE_CHANGE = """
CREATE OR REPLACE FUNCTION refuse_record_version_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'History rows are immutable'
        USING ERRCODE = 'integrity_constraint_violation',
              TABLE = TG_TABLE_NAME,
              DETAIL = CASE WHEN TG_LEVEL = 'ROW'
                  THEN format('%s refused for %s %s version %s',
                              TG_OP, OLD.kind, OLD.record_id, OLD.version)
                  ELSE format('%s refused', TG_OP) END;
END
$$
"""
