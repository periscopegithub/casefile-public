GUARDED = ("ontology_object_types", "ontology_link_types")

REFUSE_CHANGE = """
CREATE OR REPLACE FUNCTION refuse_type_version_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Type versions are immutable; create a new version'
        USING ERRCODE = 'integrity_constraint_violation',
              TABLE = TG_TABLE_NAME,
              DETAIL = CASE WHEN TG_LEVEL = 'ROW'
                  THEN format('%s refused for %s version %s', TG_OP, OLD.id, OLD.version)
                  ELSE format('%s refused', TG_OP) END;
END
$$
"""
