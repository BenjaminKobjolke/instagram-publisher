"""Builders shared by the unit and integration tests."""

import json
from pathlib import Path

from instagram_publisher.models import Post
from instagram_publisher.settings import Settings

NOW = 1_800_000_000
SETTINGS = Settings("http://waha.test", "secret", "test", Path("unused"))


def make_post(message_id: str = "AAA", sha256: str = "hash", posted_at: int = NOW, session: str = "test") -> Post:
    return Post(message_id=message_id, session=session, file_path="01.jpg", sha256=sha256, posted_at=posted_at)


def make_files(folder: Path, *names: str) -> None:
    for name in names:
        (folder / name).write_bytes(name.encode())


def reaction_event(message_id: str = "AAA", text: str = "💚", sender: str = "1@c.us") -> str:
    return json.dumps(
        {
            "event": "message.reaction",
            "session": "test",
            "payload": {
                "id": "false_status@broadcast_R1_1@c.us",
                "from": sender,
                "participant": sender,
                "timestamp": NOW + 0.548,  # WAHA sends fractional seconds
                "reaction": {"text": text, "messageId": f"true_status@broadcast_{message_id}_9@lid"},
            },
        }
    )


def reply_event(message_id: str = "AAA", text: str = "😂", reply_id: str = "R1", sender: str = "1@lid") -> str:
    return json.dumps(
        {
            "event": "message",
            "session": "test",
            "payload": {
                "id": f"false_{sender}_{reply_id}",
                "from": sender,
                "timestamp": NOW,
                "body": text,
                "replyTo": {"id": message_id, "body": "thumbnail"},  # the bare ID, unlike in a reaction
            },
        }
    )
