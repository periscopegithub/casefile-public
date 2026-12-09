from uuid import uuid4

from harbor.personal_auth_types import ErrorCode, PersonalAuthError, SavedState
from harbor.personal_reasoning import Effort, default_effort, supported_efforts


def selected_effort(state: SavedState) -> Effort:
    default = default_effort(state.selected_model)
    if state.registration is None or state.selected_model is None:
        return default
    return state.effort_preferences.get(state.registration.subject, {}).get(
        state.selected_model, default
    )


def save_effort(state: SavedState, model: str, effort: Effort) -> SavedState:
    if state.registration is None or state.selected_model != model:
        raise PersonalAuthError(ErrorCode.SESSION_CHANGED)
    if effort not in supported_efforts(model):
        raise PersonalAuthError(ErrorCode.INVALID_INPUT)
    if selected_effort(state) == effort:
        return state
    subject = state.registration.subject
    return state.model_copy(
        update={
            "effort_preferences": {
                **state.effort_preferences,
                subject: {**state.effort_preferences.get(subject, {}), model: effort},
            },
            "tested_model": None,
            "tested_reasoning": None,
            "tested_subject": None,
            "generation": str(uuid4()),
            "last_test_usage": None,
        }
    )
