"""proteinmpnn's task methods with a fake model: no torch, no weights, no Docker (models/README.md).
The real model is exercised by `scripts/smoke_model.sh proteinmpnn`."""

import pytest

from proteinmpnn.adapter import (Design, ProteinmpnnAdapter, chain_ids, chain_numbering, chain_residues, fixed_indices,
                                 parse_fixed, parse_omit, parse_positions)
from protops_core import SequenceRecord
from protops_model_harness.adapter import task_methods


def atom(number, chain="A", residue="ALA", name="CA", code=" "):
    return f"ATOM  {1:5d} {name:<4} {residue} {chain}{number:4d}{code}   {0.0:8.3f}{0.0:8.3f}{0.0:8.3f}  1.00  0.00           C"


# chain A: residues 10, 11, 13 (12 is missing), 13A (an insertion); chain B: 5
PDB = "\n".join([atom(10), atom(11), atom(13), atom(13, code="A"), atom(5, chain="B")])


class FakeProteinmpnn(ProteinmpnnAdapter):
    """Designs "GG…" over upstream's positions (X at gaps) and records how it was called."""

    def __init__(self):
        self.calls = []

    def load(self) -> None:
        pass

    def design(self, pdb_text, chains, fixed, num, temperature, omit, weights, noise):
        self.calls.append(("design", chains, fixed, num, temperature, omit, weights, noise))
        length = sum(len(chain_numbering(pdb_text, chain)) for chain in chains)   # the designed chains one after the other
        return [Design("G" * length, -1.0 - i) for i in range(num)]

    def score_sequence(self, pdb_text, chain, sequence, weights, noise):
        self.calls.append(("score", chain, sequence, weights, noise))
        return -2.0, -2.0 * len(sequence)


def scores(record: SequenceRecord) -> dict[str, float]:
    return {s.metric: s.value for s in record.scores}


def test_the_adapter_declares_generate_and_score():
    assert sorted(task_methods(FakeProteinmpnn())) == ["generate", "score"]


def test_residue_numbers_map_to_upstreams_positions_with_a_gap_for_each_missing_number():
    assert chain_numbering(PDB, "A") == [10, 11, None, 13, 13]  # 12 missing; 13 and its insertion 13A each take a position
    assert chain_numbering(PDB, "B") == [5]
    assert chain_ids(PDB) == ["A", "B"]
    with pytest.raises(ValueError, match="no atoms"):
        chain_numbering(PDB, "Z")


def test_positions_and_omitted_letters_are_parsed_and_bad_ones_rejected():
    assert parse_positions("117-119,186") == {117, 118, 119, 186} and parse_positions(121) == {121}
    assert parse_omit("c, m") == "CM" and parse_omit(None) == ""
    with pytest.raises(ValueError, match="runs backwards"):
        parse_positions("9-3")
    with pytest.raises(ValueError, match="not an amino acid"):
        parse_omit("CB")


def test_generate_yields_new_sequences_linked_to_the_item_without_the_gap_positions():
    out = list(FakeProteinmpnn().generate([SequenceRecord("7", structure=PDB)], {"num_samples": 2}))

    assert [(o.item_id, o.parent_id, o.sequence) for o in out] == [(None, "7", "GGGG")] * 2  # 5 positions, 1 gap dropped
    assert [scores(o)["proteinmpnn_ll"] for o in out] == [-1.0, -2.0]


def test_the_recipe_params_reach_the_model_with_fixed_residue_numbers_turned_into_positions():
    model = FakeProteinmpnn()
    list(model.generate([SequenceRecord("1", structure=PDB)], {
        "num_samples": 3, "temperature": "0.2", "fixed_positions": "10,13", "omit_aas": "CM", "noise": 10, "weights": "soluble"}))

    # residues 10, 13 and 13A are positions 1, 4 and 5 (upstream counts from 1)
    assert model.calls == [("design", ["A"], {"A": {1, 4, 5}}, 3, 0.2, "CM", "soluble", 10)]


def test_the_default_chain_is_the_first_and_a_named_chain_is_used():
    model = FakeProteinmpnn()
    list(model.generate([SequenceRecord("1", structure=PDB)], {}))
    list(model.generate([SequenceRecord("1", structure=PDB)], {"chain": "B"}))

    assert [call[1] for call in model.calls] == [["A"], ["B"]]
    assert model.calls[0][4] == 0.1  # temperature default, the paper's lowest


def test_generate_item_errors_do_not_stop_the_run():
    out = list(FakeProteinmpnn().generate([
        SequenceRecord("1", "MKV"),                                            # no backbone
        SequenceRecord("2", structure=PDB),                                    # fine
        SequenceRecord("3", structure=PDB),
    ], {"fixed_positions": "99"}))                                             # nothing to keep in the chain

    assert [o.status for o in out] == ["error", "error", "error"]
    assert "needs a backbone" in out[0].error and "none of the residue numbers" in out[1].error


def test_score_gives_mean_and_total_and_inserts_X_at_gaps():
    model = FakeProteinmpnn()
    [out] = model.score([SequenceRecord("1", "MKVLA"[:4], structure=PDB)], {})

    assert out.item_id == "1" and scores(out) == {"proteinmpnn_ll": -2.0, "proteinmpnn_ll_total": -10.0}
    assert model.calls == [("score", "A", "MKXVL", "vanilla", 20)]  # the sequence runs over the 4 residues, X at the gap


def test_score_item_errors_do_not_stop_the_run():
    out = list(FakeProteinmpnn().score([
        SequenceRecord("1", None, structure=PDB), SequenceRecord("2", "MKV", structure=PDB),
        SequenceRecord("3", "MKVL"), SequenceRecord("4", "MKVL", structure=PDB),
    ], {}))

    assert [o.status for o in out] == ["error", "error", "error", "ok"]
    assert "no sequence" in out[0].error and "3 residues but chain A has 4" in out[1].error and "needs a backbone" in out[2].error


def test_fixed_positions_name_chains_and_insertion_codes():
    assert parse_fixed("A:1-3,B:5,7,52A") == {"A": {1, 2, 3}, "B": {5}, None: {7, (52, "A")}}
    assert parse_fixed(121) == {None: {121}} and parse_fixed(None) == {}
    with pytest.raises(ValueError, match="no chain before the colon"):
        parse_fixed(":5")
    residues = chain_residues(PDB, "A")   # 10, 11, gap, 13, 13A
    assert residues == [(10, ""), (11, ""), None, (13, ""), (13, "A")]
    assert fixed_indices(residues, {13}) == {4, 5}            # a number fixes every residue with it, the insertion included
    assert fixed_indices(residues, {(13, "A")}) == {5}         # an insertion code names just that residue


def test_several_chains_are_designed_together_with_their_own_fixed_positions():
    model = FakeProteinmpnn()
    # a bare number belongs to the first chain TYPED (B here), and chain B has no residue 10
    [out] = model.generate([SequenceRecord("1", structure=PDB)], {"chain": "B, A", "fixed_positions": "10"})
    assert out.status == "error" and "none of the residue numbers is in chain B" in out.error
    [out] = model.generate([SequenceRecord("1", structure=PDB)], {"chain": "A,B", "fixed_positions": "A:10,13A,B:5"})
    assert model.calls == [("design", ["A", "B"], {"A": {1, 5}, "B": {1}}, 1, 0.1, "", "vanilla", 20)]
    assert out.sequence == "GGGG/G"   # chains in letter order: A without its gap, a slash, B


def test_a_fixed_chain_that_is_not_designed_is_an_item_error_and_score_takes_one_chain():
    [out] = FakeProteinmpnn().generate([SequenceRecord("1", structure=PDB)], {"chain": "A", "fixed_positions": "B:5"})
    assert out.status == "error" and "chain B is not being designed" in out.error
    [out] = FakeProteinmpnn().score([SequenceRecord("1", "MKVL", structure=PDB)], {"chain": "A,B"})
    assert out.status == "error" and "one chain at a time" in out.error
