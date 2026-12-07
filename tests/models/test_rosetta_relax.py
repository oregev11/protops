"""rosetta_relax's task method with a fake model: no PyRosetta, no Docker (models/README.md).

The real model is exercised by `scripts/smoke_model.sh rosetta_relax`, which needs an image built under a Rosetta license.
"""

import pytest

from protops_core import SequenceRecord
from protops_model_harness.adapter import task_methods
from rosetta_relax.adapter import LICENSE_NOTICE, SCOREFXNS, ItemError, Relaxed, RosettaRelaxAdapter, _constrain_to_start, as_bool


class FakeRelax(RosettaRelaxAdapter):
    def __init__(self):
        self.calls = []

    def load(self) -> None:
        pass

    def relax(self, pdb_text, scorefxn, constrain_to_start, max_iter, seed):
        self.calls.append((scorefxn, constrain_to_start, max_iter, seed))
        if pdb_text == "BAD":
            raise ItemError("PyRosetta could not read the structure: boom")
        return Relaxed(f"RELAXED{seed}", -250.5, 0.4)


def item(item_id="1", structure="ATOM …"):
    return SequenceRecord(item_id=item_id, structure=structure)


def test_the_adapter_declares_generate_only():
    assert sorted(task_methods(FakeRelax())) == ["generate"]


def test_a_relaxed_structure_keeps_the_input_item_and_carries_scores_but_no_sequence():
    [out] = FakeRelax().generate([item("7")], {})
    assert (out.item_id, out.parent_id, out.sequence) == ("7", None, None)
    assert (out.structure, out.structure_format, out.status) == ("RELAXED0", "pdb", "ok")
    assert {s.metric: s.value for s in out.scores} == {"rosetta_relax_total_score": -250.5, "rosetta_relax_rmsd_to_input": 0.4}


def test_defaults_and_params_reach_the_model_call():
    fake = FakeRelax()
    list(fake.generate([item()], {}))
    list(fake.generate([item()], {"scorefxn": "ref2015_cart", "constrain_to_start": "false", "max_iter": "50", "seed": 5}))
    assert fake.calls == [("ref2015", True, 200, 0), ("ref2015_cart", False, 50, 5)]


def test_nstruct_yields_that_many_outputs_with_consecutive_seeds():
    outs = list(FakeRelax().generate([item()], {"nstruct": 3, "seed": 10}))
    assert [o.structure for o in outs] == ["RELAXED10", "RELAXED11", "RELAXED12"]


def test_a_bad_item_is_an_error_item_and_the_run_carries_on():
    outs = list(FakeRelax().generate([item("1", "BAD"), item("2")], {"nstruct": 2}))
    assert [(o.item_id, o.status) for o in outs] == [("1", "error"), ("2", "ok"), ("2", "ok")]
    assert "could not read" in outs[0].error


def test_an_item_without_a_structure_is_an_error_item():
    [out] = FakeRelax().generate([SequenceRecord(item_id="1", sequence="MKT")], {})
    assert out.status == "error" and "needs a structure" in out.error


def test_nstruct_below_one_fails_the_run():
    with pytest.raises(ValueError, match="nstruct"):
        list(FakeRelax().generate([item()], {"nstruct": 0}))


@pytest.mark.parametrize("value, expected", [(True, True), ("true", True), ("false", False), ("0", False), (False, False)])
def test_as_bool_reads_param_strings(value, expected):
    assert as_bool(value) is expected


def test_the_license_notice_says_academic_and_non_profit_only():
    assert "academic and non-profit" in LICENSE_NOTICE and "Commercial users need" in LICENSE_NOTICE


def test_the_license_warning_is_in_the_readme_and_dockerfile_and_models_table():
    from pathlib import Path

    models = Path(__file__).resolve().parents[2] / "models"
    for path in (models / "rosetta_relax" / "README.md", models / "rosetta_relax" / "Dockerfile", models / "README.md"):
        text = path.read_text().lower()
        assert "academic" in text and "non-profit" in text and "commercial" in text, path


_worker_state = {}


def _fake_init():
    _worker_state["initialised"] = True


def _fake_relax(*_args):
    import os
    import threading

    return Relaxed(f"{os.getpid()} {threading.current_thread() is threading.main_thread()} {_worker_state.get('initialised')}", -1.0, 0.1)


def test_pyrosetta_init_and_every_relax_run_on_the_main_thread_of_one_separate_worker_process():
    """Found on the real image: PyRosetta state is per thread (init here, relax there segfaults) and FastRelax holds the GIL
    (in-process, /health freezes for the whole relax). One worker process fixes both."""
    import os

    class Forked(RosettaRelaxAdapter):
        start_method = "fork"  # the fakes live in this module; the image uses spawn
        worker_init = staticmethod(_fake_init)
        worker_relax = staticmethod(_fake_relax)

    adapter = Forked()
    adapter.load()
    first, second = (adapter.relax("x", "ref2015", True, 1, 0).pdb.split() for _ in range(2))
    assert first == second                              # one worker, same process every time
    assert first[0] != str(os.getpid())                 # not the server's process
    assert first[1:] == ["True", "True"]                # on its main thread, after init


def _crashing_relax(pdb_text, *_args):
    import os

    if pdb_text == "crash":
        os._exit(1)  # what a segfault in Rosetta looks like to the pool: the process dies without an exception
    return Relaxed(pdb_text, -1.0, 0.1)


def test_a_worker_crash_fails_that_item_only_and_the_next_items_run_on_a_fresh_worker():
    """Review finding: a segfault left the pool broken for good, so every later item failed until the container restarted."""
    class Crashy(RosettaRelaxAdapter):
        start_method = "fork"
        worker_init = staticmethod(_fake_init)
        worker_relax = staticmethod(_crashing_relax)

    adapter = Crashy()
    adapter.load()
    out = list(adapter.generate([item("a"), SequenceRecord("b", structure="crash"), SequenceRecord("c", structure="ok")], {}))
    assert [(o.item_id, o.status) for o in out] == [("a", "ok"), ("b", "error"), ("c", "ok")]
    assert "crashed" in out[1].error


def test_relax_before_load_says_to_call_load_first():
    with pytest.raises(RuntimeError, match="load"):
        RosettaRelaxAdapter().relax("x", "ref2015", True, 1, 0)


def test_constrain_to_start_switches_the_global_rosetta_option_not_the_inert_fastrelax_setter(monkeypatch):
    """Found on the real image: FastRelax.constrain_relax_to_start_coords() changes nothing; the option does."""
    import sys
    import types

    calls = []
    options = types.ModuleType("pyrosetta.rosetta.basic.options")
    options.set_boolean_option = lambda name, value: calls.append((name, value))
    for name in ("pyrosetta", "pyrosetta.rosetta", "pyrosetta.rosetta.basic"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "pyrosetta.rosetta.basic.options", options)

    _constrain_to_start(True)
    _constrain_to_start(False)
    assert calls == [("relax:constrain_relax_to_start_coords", True), ("relax:constrain_relax_to_start_coords", False)]


@pytest.mark.parametrize("params, message", [({"scorefxn": "talaris2014"}, "scorefxn must be one of"),
                                              ({"nstruct": 0}, "nstruct must be at least 1"),
                                              ({"max_iter": 0}, "max_iter must be at least 1")])
def test_a_bad_param_fails_the_run_up_front_with_a_message_that_says_what_to_use(params, message):
    with pytest.raises(ValueError, match=message):
        list(FakeRelax().generate([item()], params))


def test_every_listed_scorefxn_is_accepted():
    for name in SCOREFXNS:
        assert [o.status for o in FakeRelax().generate([item()], {"scorefxn": name})] == ["ok"]
