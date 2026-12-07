"""CLI command functions with protops-job-maker mocked at its boundary,
and Docker mocked for `models` — no DB."""

import io
import subprocess
import uuid

from types import SimpleNamespace

import pytest

from protops_cli import models as model_images
from protops_cli.main import CliError, Context, main, parse_params, parse_prep, recipe_check

SEQ_IDS = [uuid.UUID(int=1), uuid.UUID(int=2)]
STR_IDS = [uuid.UUID(int=3)]
RUN_ID = uuid.UUID(int=7)


class Recorder:
    """Stands in for `submit()` and the two `sources` resolvers."""

    def __init__(self):
        self.calls, self.resolved = [], []

    def __call__(self, session, storage, **kwargs):
        self.calls.append(kwargs)
        return RUN_ID

    def sequences(self, session, storage, value):
        self.resolved.append(("sequences", value))
        return SEQ_IDS

    def structures(self, session, storage, value):
        self.resolved.append(("structures", value))
        return STR_IDS


def context(fake, out, submit=None):
    return Context(out=out, submit=submit or fake, resolve_sequences=fake.sequences,
                   resolve_structures=fake.structures, run_handle=lambda session, run_id: "RUN-7",
                   next_steps=lambda session, run_id: "queued: 1 shard · gpu none (cpu)",
                   make_session=lambda: "session", make_storage=lambda: "storage")


def run_cli(argv):
    fake, out = Recorder(), io.StringIO()
    code = main(argv, context(fake, out))
    return code, fake, out.getvalue()


BASE = ["run", "submit", "--model-endpoint", "http://localhost:8001", "--task", "score"]


def test_submit_resolves_each_slot_value_and_passes_only_ids():
    code, fake, out = run_cli([*BASE, "--sequences", "variants.fasta", "--structures", "STR-31",
                               "--param", "delay_s=0.5", "--param", "mode=fast"])
    assert code == 0 and out.splitlines() == [f"RUN-7  {RUN_ID}", "queued: 1 shard · gpu none (cpu)"]
    assert fake.resolved == [("sequences", "variants.fasta"), ("structures", "STR-31")]
    [call] = fake.calls
    assert (call["sequence_ids"], call["structure_ids"]) == (SEQ_IDS, STR_IDS)
    assert call["params"] == {"delay_s": 0.5, "mode": "fast"}
    assert (call["model_endpoint"], call["model"], call["task"]) == ("http://localhost:8001", None, "score")


def test_gpu_shards_and_the_arguments_as_typed_are_passed_on():
    _, fake, _ = run_cli([*BASE, "--sequences", "in.fasta", "--gpu", "A10G", "--shards", "4", "--param", "n=2"])
    [call] = fake.calls
    assert (call["gpu"], call["shards"]) == ("A10G", 4)
    assert call["request"] == {"model_endpoint": "http://localhost:8001", "task": "score", "sequences": "in.fasta",
                               "param": ["n=2"], "gpu": "A10G", "shards": 4}


def test_shards_default_to_one_and_an_untyped_flag_is_not_recorded_as_typed():
    _, fake, _ = run_cli([*BASE, "--sequences", "in.fasta"])
    [call] = fake.calls
    assert call["shards"] == 1 and "shards" not in call["request"]


def test_the_hint_names_live_runners_or_the_command_to_start_one():
    from types import SimpleNamespace

    from protops_cli.main import runner_hint

    one = SimpleNamespace(gpu=None, n_shards=1, hid="RUN-7")
    assert runner_hint(one, []).splitlines() == [
        "queued: 1 shard · gpu none (cpu)",
        "start it:  protops runner start --run RUN-7",
    ]
    four = SimpleNamespace(gpu="A10G", n_shards=4, hid="RUN-8")
    assert runner_hint(four, []).splitlines() == [
        "queued: 4 shards · gpu A10G",
        "start it:  protops runner start --run RUN-8 [--n-parallel 4]",
    ]
    assert "runners serving it: RNR-5" in runner_hint(four, [SimpleNamespace(hid="RNR-5")])


def test_an_omitted_slot_is_not_resolved_and_passes_no_ids():
    _, fake, _ = run_cli([*BASE, "--sequences", "SEQ-142"])
    assert fake.resolved == [("sequences", "SEQ-142")]
    assert fake.calls[0]["structure_ids"] == []


def test_no_inputs_is_a_params_only_run():
    _, fake, _ = run_cli(["run", "submit", "--model-endpoint", "http://x", "--task", "generate",
                          "--param", "num_samples=3"])
    assert fake.resolved == [] and fake.calls[0]["sequence_ids"] == [] == fake.calls[0]["structure_ids"]


def test_a_slot_takes_one_value_not_a_list(capsys):
    with pytest.raises(SystemExit) as exit_:
        run_cli([*BASE, "--structures", "a.pdb", "b.pdb"])
    assert exit_.value.code == 2 and "unrecognized arguments: b.pdb" in capsys.readouterr().err


@pytest.mark.parametrize("argv, message", [
    (["run", "submit", "--task", "score"], "one of the arguments --model --model-endpoint is required"),
    ([*BASE, "--model", "img:1"], "not allowed with argument --model-endpoint"),
])
def test_argparse_enforces_exactly_one_model_target(argv, message, capsys):
    with pytest.raises(SystemExit) as exit_:
        run_cli(argv)
    assert exit_.value.code == 2 and message in capsys.readouterr().err


def test_each_leaf_dispatches_to_its_handler():
    from protops_cli import main as cli

    parse = cli.build_parser().parse_args
    assert parse(["run", "submit", "--model", "m:1", "--task", "score"]).func is cli.cmd_run_submit
    assert parse(["run", "status", "RUN-7"]).func is cli.cmd_run_status
    assert parse(["run", "result", "RUN-7"]).func is cli.cmd_run_result
    assert parse(["run", "list"]).func is cli.cmd_run_list
    assert parse(["run", "cancel", "RUN-7"]).func is cli.cmd_run_cancel
    assert parse(["models", "list"]).func is cli.cmd_models_list
    assert parse(["models", "inspect", "img:1"]).func is cli.cmd_models_inspect


@pytest.mark.parametrize("argv, message", [
    ([*BASE, "--sequences", "SEQ-1", "--param", "novalue"], "key=value"),
    (["run", "status", "not-a-run"], "not a run"),
])
def test_bad_usage(argv, message, capsys):
    code, fake, _ = run_cli(argv)
    assert code == 2 and fake.calls == [] and fake.resolved == []
    assert message in capsys.readouterr().err


def test_input_errors_are_reported_not_raised(capsys):
    from protops_job_maker.inputs import InputError

    def wrong_kind(session, storage, value):
        raise InputError(f"{value} is a structure, not a sequence")

    fake = Recorder()
    fake.sequences = wrong_kind
    code = main([*BASE, "--sequences", "STR-31"], context(fake, io.StringIO()))
    assert code == 1 and "STR-31 is a structure, not a sequence" in capsys.readouterr().err
    assert fake.calls == []  # submit never ran


def test_submit_errors_are_reported_not_raised(capsys):
    def failing(session, storage, **kwargs):
        raise RuntimeError("http://localhost:8001 not healthy after 600s")

    code = main([*BASE, "--sequences", "SEQ-1"], context(Recorder(), io.StringIO(), submit=failing))
    assert code == 1 and "not healthy" in capsys.readouterr().err


def test_parse_params_json_values():
    assert parse_params(["n=3", "x=0.5", "flag=true", "name=esm", "list=[1,2]"]) == {
        "n": 3, "x": 0.5, "flag": True, "name": "esm", "list": [1, 2]}
    with pytest.raises(CliError):
        parse_params(["=3"])


def test_a_param_value_with_an_at_sign_is_the_files_text_not_json(tmp_path):
    msa = tmp_path / "x.a3m"
    msa.write_text(">query\nMKT\n>s1\nM-T\n")
    numeric = tmp_path / "n.txt"
    numeric.write_text("3")

    assert parse_params([f"msa=@{msa}", "n=3"]) == {"msa": ">query\nMKT\n>s1\nM-T\n", "n": 3}
    assert parse_params([f"text=@{numeric}"]) == {"text": "3"}  # the file's text stays a string, even when it looks like JSON
    with pytest.raises(CliError, match="cannot read"):
        parse_params([f"msa=@{tmp_path}/missing.a3m"])


class FakeDocker:
    def __init__(self):
        self.calls = []

    def __call__(self, args):
        self.calls.append(args)
        if args[0] == "images":
            return "protops-model-mock-score:latest\nprotops-model-mock-score:abc123\nprotops-model-x:<none>\n"
        if args[0] == "run":
            return "c0ffee\n"
        if args[0] == "port":
            return "127.0.0.1:49153\n"
        return ""


def test_models_list_is_one_line_per_model_with_the_name_to_type(monkeypatch):
    monkeypatch.setattr(model_images, "list_images", lambda: [
        "protops-model-esm-if:3ee27a2", "protops-model-esm-if:latest", "protops-model-esm-if:498996c",
        "protops-model-esm-if:502913e", "protops-model-esm-if:d3d557f", "protops-model-mock-model:latest"])
    out = io.StringIO()
    assert main(["models", "list"], Context(out=out)) == 0
    lines = out.getvalue().splitlines()
    assert lines[0].split() == ["esm-if", "latest,", "3ee27a2,", "498996c", "+2", "more"] and lines[1].split() == ["mock-model", "latest"]
    assert "type the name after --model" in lines[2]
    out = io.StringIO()
    main(["models", "list", "--all"], Context(out=out))
    assert out.getvalue().splitlines()[0] == "protops-model-esm-if:3ee27a2"


class FakeHub:
    url = "http://hub"

    def __init__(self, models):
        self.models, self.paths = models, []

    def get(self, path, **params):
        self.paths.append(path)
        return {"models": self.models}


def test_models_list_with_a_hub_lists_the_hubs_models_and_says_so(monkeypatch):
    monkeypatch.setattr(model_images, "list_images", lambda: ["protops-model-built-here:latest"])
    hub = FakeHub([["esm2", ["latest", "3ee27a2"]], ["mock-model", ["latest"]]])
    out = io.StringIO()

    assert main(["models", "list"], Context(out=out, remote=hub)) == 0

    lines = out.getvalue().splitlines()
    assert hub.paths == ["/api/v1/models"] and lines[0].split() == ["esm2", "latest,", "3ee27a2"] and lines[1].split() == ["mock-model", "latest"]
    assert "built-here" not in out.getvalue() and lines[-1] == "(on the hub; --local: the images built on this machine)"
    out = io.StringIO()
    main(["models", "list", "--all"], Context(out=out, remote=hub))
    assert out.getvalue().splitlines()[:2] == ["protops-model-esm2:latest", "protops-model-esm2:3ee27a2"]


def test_models_list_local_ignores_the_hub(monkeypatch):
    monkeypatch.setattr(model_images, "list_images", lambda: ["protops-model-built-here:latest"])
    hub, out = FakeHub([["esm2", ["latest"]]]), io.StringIO()

    main(["models", "list", "--local"], Context(out=out, remote=hub))

    assert hub.paths == [] and out.getvalue().split()[0] == "built-here"


def test_models_list_with_an_empty_hub_says_how_to_fill_it():
    out = io.StringIO()
    main(["models", "list"], Context(out=out, remote=FakeHub([])))
    assert out.getvalue() == "no models pushed to the hub yet (protops images push <name>)\n"


def test_models_list_filters_protops_images():
    assert model_images.list_images(FakeDocker()) == [
        "protops-model-mock-score:abc123", "protops-model-mock-score:latest"]


def test_models_inspect_runs_waits_reads_metadata_and_stops():
    docker = FakeDocker()

    class Client:
        polls = 0

        def __init__(self, url):
            self.url = url

        def is_healthy(self):
            Client.polls += 1
            return Client.polls > 2

        def metadata(self):
            return {"name": "mock-score", "url": self.url}

    meta = model_images.inspect_image("protops-model-mock-score:latest", run=docker, client_factory=Client,
                                      sleep=lambda s: None)
    assert meta == {"name": "mock-score", "url": "http://127.0.0.1:49153"}
    assert docker.calls[0][:2] == ["run", "-d"] and docker.calls[-1] == ["stop", "c0ffee"]


def test_models_inspect_stops_the_container_even_on_timeout():
    docker = FakeDocker()

    class NeverHealthy:
        def __init__(self, url): ...

        def is_healthy(self):
            return False

    with pytest.raises(TimeoutError):
        model_images.inspect_image("img", run=docker, client_factory=NeverHealthy, timeout_s=1, sleep=lambda s: None)
    assert docker.calls[-1] == ["stop", "c0ffee"]


def test_protops_debug_reraises_instead_of_hiding_the_traceback(monkeypatch):
    def failing(session, storage, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setenv("PROTOPS_DEBUG", "1")
    with pytest.raises(RuntimeError, match="boom"):
        main([*BASE, "--sequences", "SEQ-1"], context(Recorder(), io.StringIO(), submit=failing))


def test_models_inspect_checks_the_recipe_against_the_registered_steps(monkeypatch):
    metadata = {"name": "m", "tasks": ["score"], "prep": [{"step": "strip_gaps"}, {"step": "drop_water"}]}
    monkeypatch.setattr(model_images, "inspect_image", lambda image: metadata)
    monkeypatch.setattr(model_images, "list_images", lambda: ["img:1"])

    code, _, out = run_cli(["models", "inspect", "img:1"])

    assert code == 0 and '"tasks": [' in out and "bleaching recipe: ok (strip_gaps → drop_water)" in out


def test_an_unknown_step_in_a_recipe_is_flagged():
    assert recipe_check([{"step": "polish"}]).startswith("bleaching recipe: INVALID, unknown bleaching step 'polish'")


# --- bleaching: --prep and `run prep` ----------------------------------------


def test_prep_settings_are_parsed_and_passed_to_submit():
    _, fake, _ = run_cli([*BASE, "--sequences", "SEQ-1", "--prep", "keep_chains.chains=B",
                          "--prep", 'drop_hetatm.keep=["HEM"]'])
    assert fake.calls[0]["prep_overrides"] == {"keep_chains": {"chains": "B"}, "drop_hetatm": {"keep": ["HEM"]}}


@pytest.mark.parametrize("bad", ["chains=B", "keep_chains.=B", "keep_chains.chains"])
def test_a_malformed_prep_setting_is_a_usage_error_before_inputs_are_resolved(bad):
    code, fake, _ = run_cli([*BASE, "--sequences", "x.fasta", "--prep", bad])
    assert code == 2 and fake.resolved == []  # nothing imported for a typo


class FakeSession:
    """Just enough session for `run prep`: a savepoint that records its rollback."""

    def __init__(self):
        self.rolled_back = False

    def begin_nested(self):
        session = self

        class Savepoint:
            def rollback(self):
                session.rolled_back = True

        return Savepoint()


def test_run_prep_previews_bleaching_and_keeps_nothing():
    from protops_job_maker.inputs import RunInputs

    fake, out, session = Recorder(), io.StringIO(), FakeSession()
    prep = {"recipe": [{"step": "drop_water"}, {"step": "reject_outside_alphabet"}],
            "notes": {"STR-3": ["drop_water: removed 3 HOH"]},
            "skipped": [{"input": "SEQ-2", "step": "reject_outside_alphabet", "reason": "X at position 6"}]}
    seen = {}

    def preview(session_, storage, **kwargs):
        seen.update(kwargs)
        return RunInputs(items=["one item"], manifest=[], prep=prep)

    ctx = Context(out=out, preview=preview, resolve_sequences=fake.sequences, resolve_structures=fake.structures,
                  make_session=lambda: session, make_storage=lambda: "storage")
    code = main(["run", "prep", "--model-endpoint", "http://m", "--sequences", "x.fasta",
                 "--prep", "drop_water.x=1"], ctx)

    assert code == 0 and session.rolled_back
    assert seen["prep_overrides"] == {"drop_water": {"x": 1}} and seen["sequence_ids"] == SEQ_IDS
    assert out.getvalue().splitlines() == [
        "recipe: drop_water → reject_outside_alphabet; 1 input skipped",
        "  STR-3: drop_water: removed 3 HOH",
        "  SEQ-2 skipped by reject_outside_alphabet: X at position 6",
        "1 of 2 inputs would be sent",
    ]


def test_run_prep_takes_a_model_image_instead_of_an_endpoint():
    from protops_job_maker.inputs import RunInputs

    seen = {}

    def preview(session_, storage, **kwargs):
        seen.update(kwargs)
        return RunInputs(items=[], manifest=[], prep={"recipe": [], "notes": {}, "skipped": []})

    ctx = Context(out=io.StringIO(), preview=preview, resolve_sequences=Recorder().sequences,
                  make_session=lambda: FakeSession(), make_storage=lambda: "storage")
    code = main(["run", "prep", "--model", "protops-model-esm-if:latest", "--sequences", "x.fasta"], ctx)

    assert code == 0 and (seen["model"], seen["model_endpoint"]) == ("protops-model-esm-if:latest", None)


def test_parse_prep_reads_json_values():
    assert parse_prep(["max_length.limit=500"]) == {"max_length": {"limit": 500}}


def test_parse_duration_reads_seconds_minutes_and_hours():
    from protops_cli.main import parse_duration

    assert [parse_duration(d) for d in ("45", "90s", "30m", "2h")] == [45, 90, 1800, 7200]
    with pytest.raises(ValueError, match="bad duration '10 minutes'"):
        parse_duration("10 minutes")


def test_runner_start_passes_the_runs_flags_and_prints_the_runner(monkeypatch):
    from protops_cli import main as cli

    calls, out = [], io.StringIO()
    monkeypatch.setattr(cli, "get_run", lambda session, run_id: SimpleNamespace(hid="RUN-7"))
    monkeypatch.setattr(cli, "format_handle", lambda run: run.hid)
    monkeypatch.setattr(cli, "_run_id", lambda ctx, value: RUN_ID)
    ctx = Context(out=out, make_session=lambda: "session",
                  start_runner=lambda hid, args: (calls.append((hid, args)), ("RNR-5", "local", "c1"))[1])

    code = main(["runner", "start", "--run", "RUN-7", "--n-parallel", "2", "--gpu", "A10G", "--force"], ctx)

    assert code == 0 and out.getvalue() == "RNR-5 started (local, c1)\n"
    assert calls == [("RUN-7", ["--run", "RUN-7", "--gpu", "A10G", "--n-parallel", "2", "--force"])]


def test_the_launcher_flags_are_gone_the_api_decides_where_a_runner_starts(capsys):
    for argv in (["runner", "start", "--run", "RUN-8", "--launcher", "ssh"], ["runner", "start", "--run", "RUN-8", "--ssh", "a@b"],
                 ["run", "submit", "--model", "m", "--task", "score", "--launcher", "ssh"]):
        with pytest.raises(SystemExit):
            main(argv, Context(out=io.StringIO()))
        assert "unrecognized arguments" in capsys.readouterr().err


def test_submit_start_runner_starts_one_for_exactly_that_run():
    fake, out, started = Recorder(), io.StringIO(), []
    ctx = context(fake, out)
    ctx.start_runner = lambda hid, args: (started.append((hid, args)), ("RNR-5", "local", "c1"))[1]

    code = main([*BASE, "--sequences", "x.fasta", "--start-runner", "--n-parallel", "2"], ctx)

    assert code == 0 and started == [("RUN-7", ["--run", "RUN-7", "--n-parallel", "2"])]
    assert out.getvalue().splitlines() == [f"RUN-7  {RUN_ID}", "RNR-5 started (local, c1) for RUN-7"]
    assert fake.calls[0]["request"]["start_runner"] is True # untyped


@pytest.mark.parametrize("argv, shipped, printed", [
    (["images", "push", "esm-if"], "ghcr.io/x/protops-model-esm-if@sha256:ab",
     ["ghcr.io/x/protops-model-esm-if@sha256:ab",
      "submit with: protops run submit --model esm-if …   (the newest push; `--model NAME:<commit>` pins an older one)"]),
    (["images", "push", "esm-if", "--to", "ghcr.io/other"], "ghcr.io/other/protops-model-esm-if@sha256:ab",   # not the hub's registry
     ["ghcr.io/other/protops-model-esm-if@sha256:ab", "submit with: protops run submit --model ghcr.io/other/protops-model-esm-if@sha256:ab …"]),
    (["images", "push", "runner", "--to", "ssh:alice@lab-1"], "ssh:alice@lab-1 protops:latest",
     ["protops:latest loaded on alice@lab-1"]),
    (["images", "push", "runner", "--to", "registry.lab:5000"], "registry.lab:5000/protops@sha256:ab",
     ["registry.lab:5000/protops@sha256:ab", "an API setting, not a terminal one: the API starts runners from it when its own PROTOPS_IMAGE is registry.lab:5000/protops@sha256:ab (by default it uses the image of its own commit)"]),
])
def test_images_push_says_what_to_use_next(monkeypatch, argv, shipped, printed):
    from protops_launchers import images

    seen = []
    monkeypatch.setattr(images, "push", lambda name, to, say: (seen.append((name, to)), say("layer 3f2a1b9c0d4e pushed (1/1)"), shipped)[2])
    out = io.StringIO()

    assert main(argv, Context(out=out)) == 0
    assert out.getvalue().splitlines() == [f"pushing {argv[2]} (this can take minutes)", "  layer 3f2a1b9c0d4e pushed (1/1)", *printed]
    assert seen[0][0] == argv[2]


def test_run_token_prints_just_the_token_from_the_api(monkeypatch):
    import protops_launchers.api as api

    seen = []
    monkeypatch.setenv("PROTOPS_API_URL", "http://localhost:8000")
    monkeypatch.setattr(api, "mint_runner_token", lambda env, run_hid, http=None: seen.append(run_hid) or "prt1.a.b")
    out = io.StringIO()

    assert main(["run", "token", "RUN-7"], Context(out=out)) == 0
    assert out.getvalue() == "prt1.a.b\n" and seen == ["RUN-7"]       # nothing else: it is meant for $(…)


def test_run_token_without_an_api_url_says_what_to_set(monkeypatch, capsys):
    monkeypatch.delenv("PROTOPS_API_URL", raising=False)
    assert main(["run", "token", "RUN-7"], Context(out=io.StringIO())) != 0
    assert "protops login" in capsys.readouterr().err


def test_run_token_reports_a_launcher_error_as_a_cli_error(monkeypatch, capsys):
    import protops_launchers.api as api
    from protops_launchers import LauncherError

    def refuse(env, run_hid, http=None):
        raise LauncherError("the API at http://x has no PROTOPS_TOKEN_SECRET")

    monkeypatch.setenv("PROTOPS_API_URL", "http://x")
    monkeypatch.setattr(api, "mint_runner_token", refuse)
    assert main(["run", "token", "RUN-7"], Context(out=io.StringIO())) != 0
    assert "PROTOPS_TOKEN_SECRET" in capsys.readouterr().err


def test_runner_start_asks_the_api_and_without_an_api_url_says_what_to_set(monkeypatch, capsys):
    import protops_cli.main as cli_main
    import protops_launchers.api as api

    calls = []
    monkeypatch.setattr(api, "start_runner_via_api", lambda env, hid, args, progress=None: calls.append(("api", hid, args, progress)) or ("RNR-5", "local", "ref"))

    monkeypatch.setenv("PROTOPS_API_URL", "http://localhost:8000")
    assert cli_main._default_start_runner("RUN-7", ["--run", "RUN-7"]) == ("RNR-5", "local", "ref")
    calls[0][3]("still starting")   # the progress line goes to stderr, never stdout (scripts capture stdout)
    captured = capsys.readouterr()
    assert captured.err == "still starting\n" and captured.out == ""
    monkeypatch.delenv("PROTOPS_API_URL")
    monkeypatch.setattr(cli_main, "get_run", lambda session, run_id: SimpleNamespace(hid="RUN-7"))
    monkeypatch.setattr(cli_main, "format_handle", lambda run: run.hid)
    monkeypatch.setattr(cli_main, "_run_id", lambda ctx, value: RUN_ID)
    def no_database():
        raise AssertionError("looked in the database before saying what is missing")

    assert main(["runner", "start", "--run", "RUN-7"], Context(out=io.StringIO(), make_session=no_database)) != 0
    assert "protops login" in capsys.readouterr().err
    assert [c[:3] for c in calls] == [("api", "RUN-7", ["--run", "RUN-7"])]


IMAGES = ["protops-model-mock-model:abc123", "protops-model-mock-model:latest"]


def test_resolve_image_takes_short_names_and_full_images():
    assert model_images.resolve_image("mock-model", IMAGES) == "protops-model-mock-model:latest"
    assert model_images.resolve_image("mock-model:abc123", IMAGES) == "protops-model-mock-model:abc123"
    assert model_images.resolve_image("protops-model-mock-model:latest", IMAGES) == "protops-model-mock-model:latest"


def test_resolve_image_without_a_match_points_at_models_list():
    with pytest.raises(LookupError, match="protops models list"):
        model_images.resolve_image("nope", IMAGES)


def test_models_inspect_with_a_short_name_inspects_the_latest_image(monkeypatch):
    seen = []
    monkeypatch.setattr(model_images, "list_images", lambda: IMAGES)
    monkeypatch.setattr(model_images, "inspect_image", lambda image: seen.append(image) or {"prep": []})

    code, _, _ = run_cli(["models", "inspect", "mock-model"])

    assert code == 0 and seen == ["protops-model-mock-model:latest"]


def test_models_inspect_of_an_unknown_name_is_one_line_not_a_traceback(monkeypatch, capsys):
    monkeypatch.setattr(model_images, "list_images", lambda: IMAGES)

    code, _, _ = run_cli(["models", "inspect", "nope"])

    assert code == 1 and "no local image 'nope'" in capsys.readouterr().err


def test_a_docker_failure_to_start_the_image_is_a_runtime_error_with_its_message():
    def failing(args):
        raise subprocess.CalledProcessError(125, ["docker", *args], stderr="pull access denied\n")

    with pytest.raises(RuntimeError, match="pull access denied"):
        model_images.inspect_image("img", run=failing)


def test_runner_start_forwards_spot_and_the_lifetime_cap(monkeypatch):
    """`--spot` and `--max-lifetime` are the runner's flags that the cloud launcher reads: they must reach the API."""
    from protops_cli import main as cli

    calls = []
    monkeypatch.setattr(cli, "get_run", lambda session, run_id: SimpleNamespace(hid="RUN-7"))
    monkeypatch.setattr(cli, "format_handle", lambda run: run.hid)
    monkeypatch.setattr(cli, "_run_id", lambda ctx, value: RUN_ID)
    ctx = Context(out=io.StringIO(), make_session=lambda: "session",
                  start_runner=lambda hid, args: (calls.append(args), ("RNR-5", "aws", "c1"))[1])

    main(["runner", "start", "--run", "RUN-7", "--spot", "--max-lifetime", "4h"], ctx)

    assert calls == [["--run", "RUN-7", "--max-lifetime", "4h", "--spot"]]


def test_runner_start_dry_run_prints_the_spot_prices_and_starts_nothing(monkeypatch):
    from protops_cli import main as cli

    calls, asked, out = [], [], io.StringIO()
    monkeypatch.setattr(cli, "_run_id", lambda ctx, value: RUN_ID)
    remote = SimpleNamespace(url="http://hub:8000", get=lambda path, **params: (asked.append((path, params)),
                                                         {"text": "spot g4dn.xlarge in us-east-1 …", "hid": "RUN-7"})[1])
    ctx = Context(out=out, remote=remote, start_runner=lambda hid, args: calls.append(args))

    code = main(["runner", "start", "--run", "RUN-7", "--spot", "--max-lifetime", "4h", "--dry-run"], ctx)

    assert code == 0 and calls == [] and "spot g4dn.xlarge" in out.getvalue()
    assert asked[-1] == ("/api/v1/runs/RUN-7/spot-prices", {"max_lifetime": "4h"})


@pytest.mark.parametrize("argv, text", [(["--spot-wait", "12h"], "add --spot"), (["--dry-run"], "add --spot")])
def test_spot_wait_and_dry_run_need_spot(argv, text):
    ctx = Context(out=io.StringIO(), start_runner=lambda hid, args: pytest.fail("must not start"))

    assert main(["runner", "start", "--run", "RUN-7", *argv], ctx) != 0


def test_runner_start_forwards_the_spot_wait(monkeypatch):
    from protops_cli import main as cli

    calls = []
    monkeypatch.setattr(cli, "get_run", lambda session, run_id: SimpleNamespace(hid="RUN-7"))
    monkeypatch.setattr(cli, "format_handle", lambda run: run.hid)
    monkeypatch.setattr(cli, "_run_id", lambda ctx, value: RUN_ID)
    ctx = Context(out=io.StringIO(), make_session=lambda: "session",
                  start_runner=lambda hid, args: (calls.append(args), ("RNR-5", "aws", "c1"))[1])

    main(["runner", "start", "--run", "RUN-7", "--spot", "--spot-wait", "12h"], ctx)

    assert calls == [["--run", "RUN-7", "--spot-wait", "12h", "--spot"]]
