import pytest
from test_objects import scenario_evidence, scenario_ontology

from harbor.ontology import OntologyError, validate_snapshot
from harbor.schemas import Workspace, WorkspaceMeta


def test_assertion_rejects_fabricated_source_and_disallowed_endpoints() -> None:
    evidence = scenario_evidence()
    snapshot = scenario_ontology(evidence)
    workspace = Workspace(meta=WorkspaceMeta(title="Harbor Ledger"), evidence=evidence)
    assertion = snapshot.assertions[0]
    invalid = assertion.model_copy(
        update={
            "source": assertion.source.model_copy(
                update={"sha256": "0" * 64},
            )
        }
    )
    with pytest.raises(OntologyError, match="source reference"):
        validate_snapshot(snapshot.model_copy(update={"assertions": [invalid]}), workspace)
    with pytest.raises(OntologyError, match="endpoint types"):
        validate_snapshot(
            snapshot.model_copy(
                update={
                    "link_types": [
                        snapshot.link_types[0].model_copy(update={"allowed_pairs": []}),
                    ]
                }
            ),
            workspace,
        )
