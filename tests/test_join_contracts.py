from uuid import uuid4

import pytest
from pydantic import ValidationError

from harbor.pipeline_contracts import SavePipelineVersion


def test_join_version_accepts_explicit_reference_and_outputs() -> None:
    # Given
    step = {
        "op": "join",
        "field": "bank_id",
        "mode": "left",
        "reference": {"dataset_id": "banks", "revision_id": "approved-1"},
        "outputs": {"name": "institution"},
    }
    # When
    result = SavePipelineVersion.model_validate({"steps": [step], "request_id": uuid4()})
    # Then
    assert result.steps[0].op == "join"


def test_join_version_rejects_duplicate_outputs() -> None:
    # Given
    step = {
        "op": "join",
        "field": "bank_id",
        "mode": "left",
        "reference": {"dataset_id": "banks", "revision_id": "approved-1"},
        "outputs": {"name": "same", "$display_name": "same"},
    }
    # When / Then
    with pytest.raises(ValidationError):
        SavePipelineVersion.model_validate({"steps": [step], "request_id": uuid4()})
