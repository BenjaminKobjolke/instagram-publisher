import json

import pytest
from pydantic import ValidationError

from instagram_publisher.models import (
    MessageResponse,
    Reaction,
    Reply,
    SentMessage,
    View,
    parse_event,
    parse_message_id,
)
from tests.helpers import NOW, reaction_event, reply_event


@pytest.mark.parametrize(
    "raw",
    [
        "AAA",
        "true_status@broadcast_AAA",
        "true_status@broadcast_AAA_9@lid",
        "true_status@broadcast_AAA_49123@c.us",
        {"fromMe": True, "remote": "status@broadcast", "id": "AAA", "_serialized": "true_status@broadcast_AAA_9@lid"},
    ],
)
def test_parse_message_id_ignores_participant_format(raw: object) -> None:
    assert parse_message_id(raw) == "AAA"
    assert SentMessage.model_validate({"id": raw}).id == "AAA"


@pytest.mark.parametrize("raw", [None, "", {}, 5, "true_status@broadcast"])
def test_sent_message_without_usable_id_is_rejected(raw: object) -> None:
    with pytest.raises(ValidationError):
        SentMessage.model_validate({"id": raw})


def test_views_accept_string_and_object_ids() -> None:
    read = [{"id": "1@c.us", "t": NOW}, {"id": {"user": "2", "_serialized": "2@lid"}, "t": NOW + 1}]
    response = MessageResponse.model_validate({"_data": {"receipts": {"read": read}}})
    assert response.views("AAA") == [View("AAA", "1@c.us", NOW), View("AAA", "2@lid", NOW + 1)]


@pytest.mark.parametrize("receipts", [{}, {"read": None}, {"read": []}])
def test_no_viewers(receipts: object) -> None:
    assert MessageResponse.model_validate({"_data": {"receipts": receipts}}).views("AAA") == []


def test_failed_receipt_lookup_is_not_zero_views() -> None:
    assert MessageResponse.model_validate({"_data": {"receipts": None}}).views("AAA") is None
    assert MessageResponse.model_validate({"_data": {}}).views("AAA") is None


def test_parse_reaction() -> None:
    assert parse_event(reaction_event()) == Reaction("AAA", "1@c.us", "💚", NOW)


def test_parse_reply() -> None:
    assert parse_event(reply_event()) == Reply("R1", "AAA", "1@lid", "😂", NOW)


@pytest.mark.parametrize("quote", [{}, {"replyTo": None}, {"replyTo": {"body": "x"}}, {"replyTo": {"id": None}}])
def test_parse_event_ignores_messages_that_quote_nothing(quote: dict[str, object]) -> None:
    payload = {"id": "false_1@lid_R1", "from": "1@lid", "timestamp": NOW, "body": "hello", **quote}
    assert parse_event(json.dumps({"event": "message", "payload": payload})) is None


@pytest.mark.parametrize("message", ['{"event": "message", "payload": {"body": "private"}}', '{"body": "private'])
def test_parse_errors_do_not_show_the_text(message: str) -> None:
    with pytest.raises(ValidationError) as error:
        parse_event(message)
    assert "private" not in str(error.value)


def test_parse_event_ignores_other_events() -> None:
    assert parse_event('{"event": "session.status", "payload": {}}') is None


def test_parse_reaction_rejects_malformed_payload() -> None:
    with pytest.raises(ValidationError):
        parse_event('{"event": "message.reaction", "payload": {}}')
