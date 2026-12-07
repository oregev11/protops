"""The wire models round-trip through JSON, reject what they should, and the port has the shape the plan says."""

import inspect
import uuid
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from protops_core import ScoreValue, SequenceRecord
from protops_wire import PROTOCOL_VERSION, MIN_PROTOCOL_VERSION, RunnerPort
from protops_wire import dto

ID = uuid.uuid4()


def run_info(**changes) -> dto.RunInfo:
    fields = dict(id=ID, hid="RUN-7", status="running", task="score", params={}, gpu="A10G", n_shards=2,
                  model_image="protops-model-mock@sha256:abc", model_endpoint=None, model_name="mock",
                  model_version="1", model_pin=None, prep={"overrides": {"strip_gaps": {}}, "recipe": [{"step": "strip_gaps"}]},
                  produced_count=0,
                  shards=[dto.ShardBrief(id=ID, hid="SHD-0", shard_index=0, status="queued")])
    return dto.RunInfo(**{**fields, **changes})


def round_trip(model):
    return type(model).model_validate_json(model.model_dump_json())


def test_a_claimed_shard_round_trips_with_its_run():
    claim = dto.ClaimedShard(id=ID, hid="SHD-0", shard_index=0, status="queued", devices=["0"], result_cursor=None,
                             processed_count=0, model_endpoint=None, item_from=1, item_to=250,
                             prep={"notes": {}, "skipped": [], "sent": 3}, run=run_info())
    assert round_trip(dto.ClaimReply(kind="claimed", claim=claim)) == dto.ClaimReply(kind="claimed", claim=claim)


def test_a_page_carries_sequence_records_with_their_scores():
    page = dto.PageReq(runner_id=ID, from_cursor="0", next_cursor="2", done=False, produced_count=2, total_expected=5,
                       log_uri="runs/RUN-7/log.txt",
                       items=[SequenceRecord(item_id="1", sequence="MKT", scores=[ScoreValue("plddt", 91.5)]),
                              SequenceRecord(item_id="2", structure="ATOM", structure_format="pdb", parent_id="1")])
    back = round_trip(page)
    assert back == page and back.items[0].scores == [ScoreValue("plddt", 91.5)]


def test_the_run_prep_is_kept_whole_and_its_two_parts_are_read_from_it():
    info = run_info()
    assert info.prep_overrides == {"strip_gaps": {}} and info.prep_recipe == [{"step": "strip_gaps"}]
    bare = run_info(prep=None)
    assert bare.prep_overrides == {} and bare.prep_recipe is None
    assert round_trip(info) == info


def test_an_ack_status_outside_the_three_is_rejected():
    ok = dict(written=1, shard_status="running", run_status="running", processed_count=1)
    assert round_trip(dto.PageAck(status="duplicate", **ok)).status == "duplicate"
    with pytest.raises(ValidationError):
        dto.PageAck(status="maybe", **ok)


def test_a_newer_server_may_add_fields_an_older_runner_ignores():
    body = dto.Beat(status="running", lost=False).model_dump()
    assert dto.Beat.model_validate({**body, "added_later": 1}).status == "running"


def test_a_hold_has_a_timezone_aware_deadline():
    hold = dto.HoldReply(until=datetime(2026, 10, 15, 12, tzinfo=timezone.utc), run_hid="RUN-7", shard_index=1)
    assert round_trip(hold).until.tzinfo is not None


def test_the_protocol_versions_are_ordered():
    assert 1 <= MIN_PROTOCOL_VERSION <= PROTOCOL_VERSION


PORT_METHODS = {
    "ping", "get_run", "prepare", "gpu_status", "register_runner", "claimable_count", "heartbeat", "runner_stopped",
    "drain_children", "shard_error", "claim", "shard_state", "close_shard", "begin_hold", "hold_status", "end_hold",
    "start_inputs", "started", "start_failed", "restart_shard", "mark_cancelled", "set_model_log", "accept_page",
    "finish_shard", "refresh_report",
}


def test_the_port_has_exactly_the_planned_methods_and_every_one_is_typed():
    methods = {name for name, _ in inspect.getmembers(RunnerPort, inspect.isfunction) if not name.startswith("_")}
    assert methods == PORT_METHODS
    for name in PORT_METHODS:
        signature = inspect.signature(getattr(RunnerPort, name))
        assert signature.return_annotation is not inspect.Signature.empty, name


def test_a_class_with_those_methods_is_a_runner_port():
    fake = type("Fake", (), {name: (lambda self, *a, **k: None) for name in PORT_METHODS})()
    assert isinstance(fake, RunnerPort)
