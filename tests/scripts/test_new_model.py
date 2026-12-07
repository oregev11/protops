"""scripts/new_model.py: the boilerplate half of /create-model-wrapper writes a folder that
follows the model conventions and fails loudly until its TODOs are filled in."""

import importlib
import importlib.util
import sys
from pathlib import Path

import pytest

from protops_core import SequenceRecord
from protops_model_harness.adapter import task_methods
from protops_prep.dev_doc import RECIPE_END, RECIPE_START, render_recipe
from protops_prep.recipe import validate

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "new_model.py"
spec = importlib.util.spec_from_file_location("new_model", SCRIPT)
new_model = importlib.util.module_from_spec(spec)
spec.loader.exec_module(new_model)

HARNESS_LINES = ["COPY src/protops_core", "COPY src/protops_model_harness",
                 "protops_model_harness/requirements.txt"]


@pytest.fixture
def load_package(tmp_path, monkeypatch):
    """Import a scaffolded `models/<name>` package from tmp_path, as a model image would."""
    monkeypatch.syspath_prepend(str(tmp_path / "models"))

    def load(name: str):
        return importlib.import_module(f"{name}.main"), importlib.import_module(f"{name}.adapter")

    yield load
    for module in [m for m in sys.modules if m.startswith("scaffolded_")]:
        del sys.modules[module]


@pytest.mark.parametrize("source_type", new_model.SOURCE_TYPES)
def test_scaffold_writes_the_model_folder_and_a_test_stub(tmp_path, source_type):
    written = new_model.scaffold("scaffolded_a", "org/model", source_type, ["score"], root=tmp_path)

    assert [p.relative_to(tmp_path).as_posix() for p in written] == [
        "models/scaffolded_a/__init__.py", "models/scaffolded_a/adapter.py", "models/scaffolded_a/main.py",
        "models/scaffolded_a/Dockerfile", "models/scaffolded_a/README.md", "tests/models/test_scaffolded_a.py",
    ]
    for path in written:
        if path.suffix == ".py":
            compile(path.read_text(), str(path), "exec")


def test_the_adapter_declares_each_task_and_fails_loudly_until_written(tmp_path, load_package):
    new_model.scaffold("scaffolded_b", "org/model", "huggingface", ["generate", "score"], root=tmp_path)
    main, adapter = load_package("scaffolded_b")

    methods = task_methods(adapter.ScaffoldedBAdapter())
    assert sorted(methods) == ["generate", "score"]
    with pytest.raises(NotImplementedError, match="score: not written yet"):
        next(methods["score"]([SequenceRecord("1", "MKT")], {}))
    assert main.INFO.name == "scaffolded-b" and main.INFO.version == "v1"


@pytest.mark.parametrize("structures, first_step", [(False, "strip_gaps"), (True, "keep_chains")])
def test_main_declares_a_valid_recipe(tmp_path, load_package, structures, first_step):
    name = f"scaffolded_c{int(structures)}"
    new_model.scaffold(name, "org/model", "huggingface", ["score"], structures=structures, root=tmp_path)
    main, _ = load_package(name)

    validate(list(main.INFO.prep))
    assert main.INFO.prep[0]["step"] == first_step
    readme = (tmp_path / "models" / name / "README.md").read_text()
    assert render_recipe(list(main.INFO.prep)) in readme  # what protops_prep.dev_doc would write: not stale
    assert RECIPE_START in readme and RECIPE_END in readme


@pytest.mark.parametrize("source_type, base, cmd", [
    ("huggingface", "FROM protops-hf-base", '"python", "-m", "scaffolded_d.main"'),
    ("standalone-repo", "FROM python:3.11.7-slim@sha256:53d6284a40eae6b625f22870f5faba6c54f2a28db9027408f4dee111f1e885a2", '"python", "-m", "scaffolded_d.main"'),
    ("prebuilt-image", "FROM ghcr.io/org/model:1.0", '"/opt/harness-venv/bin/python", "-m", "scaffolded_d.main"'),
])
def test_dockerfile_follows_the_option_and_always_copies_the_harness(tmp_path, source_type, base, cmd):
    source = "ghcr.io/org/model:1.0" if source_type == "prebuilt-image" else "org/model"
    new_model.scaffold("scaffolded_d", source, source_type, ["score"], root=tmp_path)
    text = (tmp_path / "models/scaffolded_d/Dockerfile").read_text()

    assert base in text.splitlines()
    assert all(line in text for line in HARNESS_LINES)
    assert text.index("COPY src/protops_model_harness") > text.index(base)  # harness after the model's layers
    assert f"CMD [{cmd}]" in text


def test_huggingface_dockerfile_bakes_the_weights_and_stays_offline(tmp_path):
    new_model.scaffold("scaffolded_e", "facebook/esm2_t6_8M_UR50D", "huggingface", ["score"], root=tmp_path)
    text = (tmp_path / "models/scaffolded_e/Dockerfile").read_text()
    assert "snapshot_download('facebook/esm2_t6_8M_UR50D', " in text and "ENV HF_HUB_OFFLINE=1" in text


@pytest.mark.parametrize("name, tasks, source_type, message", [
    ("Bad-Name", ["score"], "huggingface", "lowercase letters"),
    ("ok", ["fold"], "huggingface", "unknown task 'fold'"),
    ("ok", [], "huggingface", "at least one"),
    ("ok", ["score", "score"], "huggingface", "each task once"),
    ("ok", ["score"], "pip", "source type 'pip'"),
])
def test_bad_input_is_refused(tmp_path, name, tasks, source_type, message):
    with pytest.raises(ValueError, match=message):
        new_model.scaffold(name, "org/model", source_type, tasks, root=tmp_path)
    assert not (tmp_path / "models").exists()  # nothing half-written


def test_an_existing_model_is_never_overwritten(tmp_path):
    new_model.scaffold("scaffolded_f", "org/model", "huggingface", ["score"], root=tmp_path)
    with pytest.raises(ValueError, match="already exists"):
        new_model.scaffold("scaffolded_f", "org/other", "huggingface", ["score"], root=tmp_path)


def test_cli_rejects_an_unregistered_task(capsys):
    with pytest.raises(SystemExit):
        new_model.main(["x", "--source", "org/model", "--source-type", "huggingface", "--task", "fold"])
    assert "invalid choice: 'fold'" in capsys.readouterr().err


def test_readme_has_an_example_per_task_marked_todo(tmp_path):
    new_model.scaffold("scaffolded_d", "org/model", "huggingface", ["generate", "score"], root=tmp_path)
    readme = (tmp_path / "models" / "scaffolded_d" / "README.md").read_text()

    assert "## Example" in readme
    for task in ("generate", "score"):
        line = next(l for l in readme.splitlines() if f"--task {task} " in l)
        assert "--model scaffolded-d" in line and "TODO(create-model-wrapper)" in line
