"""Contract: the JSON this tool submits matches the whatsappSubmitRun request schema."""

import json
from pathlib import Path

import pytest
from statistics_api_supplier.testing import validate_against_contract

from tests.helpers import NOW, make_post
from instagram_publisher.models import Reaction, Reply, View
from instagram_publisher.store import StatusStore
from instagram_publisher.submitter import build_run

OPENAPI = Path(__file__).parents[2] / "contract" / "openapi.json"


@pytest.mark.skipif(not OPENAPI.exists(), reason="contract/ is not checked out")
def test_submitted_run_matches_the_contract(store: StatusStore) -> None:
    store.add_post(make_post())
    store.save_views([View("AAA", "1", NOW)])
    store.save_reaction(Reaction("AAA", "1", "💚", NOW))
    store.save_reply(Reply("R1", "AAA", "1", "😂", NOW))
    run = build_run(store, "test", "2027-01-15T10:00:00+00:00")
    assert run.posts and run.daily
    validate_against_contract(json.loads(run.to_json()), OPENAPI, "whatsappSubmitRun")
