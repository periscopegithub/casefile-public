from sqlalchemy import ForeignKeyConstraint


def test_rows_keep_dataset_and_version_in_foreign_keys() -> None:
    from harbor.quality_rows import (
        QualityPolicyActivationRow,
        QualityPolicyRow,
        QualityPolicyStateRow,
    )

    assert list(
        QualityPolicyRow.metadata.tables["quality_policies"].primary_key.columns.keys()
    ) == [
        "dataset_id",
        "version",
    ]
    for model in (QualityPolicyStateRow, QualityPolicyActivationRow):
        table = model.metadata.tables[model.__tablename__]
        constraints = [c for c in table.constraints if isinstance(c, ForeignKeyConstraint)]
        assert any(
            [e.target_fullname for e in c.elements]
            == [
                "quality_policies.dataset_id",
                "quality_policies.version",
            ]
            for c in constraints
        )
