"""The task registry: what each task accepts and produces."""

import pytest

from protops_core.tasks import INPUT_SHAPES, TaskSpec, UnknownTaskError, get_task, register_task, task_names


def test_generate_and_score_are_registered():
    assert task_names() == ["generate", "score"]


def test_generate_takes_every_shape_and_is_open_ended():
    generate = get_task("generate")
    assert generate.accepts == frozenset(INPUT_SHAPES)
    assert (generate.output, generate.one_output_per_item) == ("sequences", False)


def test_score_needs_inputs_and_gives_one_output_each():
    score = get_task("score")
    assert "none" not in score.accepts and {"structures", "n_by_1"} <= score.accepts
    assert (score.output, score.one_output_per_item) == ("scores", True)


def test_an_unknown_task_names_the_registered_ones():
    with pytest.raises(UnknownTaskError, match="unknown task 'fold'; registered: generate, score"):
        get_task("fold")


def test_a_task_name_is_registered_once():
    with pytest.raises(ValueError, match="already registered"):
        register_task(get_task("score"))


def test_a_task_must_name_known_input_shapes():
    spec = TaskSpec(name="fold", description="", accepts=frozenset({"sequence_pairs"}), output="sequences",
                    one_output_per_item=True)
    with pytest.raises(ValueError, match="unknown input shapes"):
        register_task(spec)
    assert "fold" not in task_names()  # nothing half-registered
