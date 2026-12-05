import json
from datetime import UTC, datetime
import pytest
from app.core.memory import (
    FSRS_CODEC_VERSION,
    create_initial_card_state,
    datetime_to_us,
    derive_ui_state,
    schedule_card_review,
)


def test_fsrs_initial_and_review_cycle() -> None:
    now = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
    card_json, due_us = create_initial_card_state(card_pk=42, now=now)
    card_data = json.loads(card_json)

    assert card_data["card_id"] == 42
    assert due_us == datetime_to_us(now)
    assert derive_ui_state(card_json, last_review_at_us=None) == "New"

    for rating_value in (1, 2, 3, 4):
        outcome = schedule_card_review(card_json, rating_value, reviewed_at=now)
        updated_data = json.loads(outcome.fsrs_card_json)
        log_data = json.loads(outcome.fsrs_log_json)

        assert outcome.fsrs_codec_version == FSRS_CODEC_VERSION
        assert log_data["card_id"] == 42
        assert log_data["rating"] == rating_value
        assert outcome.reviewed_at_us == datetime_to_us(now)
        assert outcome.fsrs_due_at_us >= outcome.reviewed_at_us
        assert updated_data["last_review"] is not None
        assert derive_ui_state(outcome.fsrs_card_json, outcome.reviewed_at_us) in {
            "Learning",
            "Review",
        }


def test_fsrs_invalid_inputs_fail_fast() -> None:
    with pytest.raises(ValueError):
        create_initial_card_state(0)

    card_json, _ = create_initial_card_state(1)
    with pytest.raises(ValueError):
        schedule_card_review(card_json, 5)
