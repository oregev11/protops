"""`protops structures get`: bulk download through the API, against a fake hub."""

import io

import httpx
import pytest

from protops_cli.main import Context, main
from protops_cli.remote import Remote

ROWS = {"STR-1": "pdb", "STR-2": "cif", "STR-3": "pdb"}   # the hub's structures; RUN-5 made STR-1 and STR-2
RUN_5 = ["STR-1", "STR-2"]


def hub(broken: tuple = ()):
    """A fake hub answering the two routes; `broken` handles answer 500 on their file."""
    seen = []

    def handler(request):
        seen.append(request.url)
        if request.url.path == "/api/v1/structures":
            run, ids = request.url.params.get("run"), [i for i in request.url.params.get("ids", "").split(",") if i]
            if run not in (None, "RUN-5", "RUN-6"):
                return httpx.Response(404, json={"detail": f"no run {run}"})
            wanted = {i: ROWS[i] for i in (RUN_5 if run == "RUN-5" else []) + [i for i in ids if i in ROWS]}
            rows = [{"hid": h, "format": f, "run": run, "sequence": None} for h, f in sorted(wanted.items())]
            return httpx.Response(200, json={"structures": rows, "missing": [i for i in ids if i not in ROWS]})
        hid = request.url.path.rsplit("/", 1)[1]
        return httpx.Response(500, text="boom") if hid in broken else httpx.Response(200, content=f"data of {hid}".encode())

    return Remote("http://api", None, http=httpx.Client(transport=httpx.MockTransport(handler))), seen


def get(argv, remote):
    out = io.StringIO()
    return main(["structures", "get", *argv], Context(out=out, remote=remote)), out.getvalue()


def files(folder):
    return sorted(p.name for p in folder.iterdir())


def test_ids_only_are_saved_by_handle_with_their_own_format(tmp_path):
    remote, _ = hub()
    code, out = get(["STR-2", "STR-3", "--out", str(tmp_path / "new")], remote)   # the folder is created
    assert code == 0 and files(tmp_path / "new") == ["STR-2.cif", "STR-3.pdb"]
    assert (tmp_path / "new" / "STR-2.cif").read_text() == "data of STR-2"
    assert "[1/2]" in out and "[2/2]" in out


def test_a_run_alone_downloads_all_its_structures(tmp_path):
    code, _ = get(["--run", "RUN-5", "--out", str(tmp_path)], hub()[0])
    assert code == 0 and files(tmp_path) == ["STR-1.pdb", "STR-2.cif"]


def test_ids_and_run_together_are_the_union_without_duplicates(tmp_path):
    code, out = get(["STR-1", "STR-3", "--run", "RUN-5", "--out", str(tmp_path)], hub()[0])
    assert code == 0 and files(tmp_path) == ["STR-1.pdb", "STR-2.cif", "STR-3.pdb"] and out.count("STR-1.pdb") == 1


def test_an_unknown_id_is_named_the_rest_still_download_and_the_exit_is_1(tmp_path):
    code, out = get(["STR-1", "STR-99", "--out", str(tmp_path)], hub()[0])
    assert code == 1 and files(tmp_path) == ["STR-1.pdb"]
    assert "STR-99: no such structure" in out and "1 of 2 not downloaded: STR-99" in out


def test_a_file_that_fails_is_reported_and_the_others_continue(tmp_path):
    code, out = get(["--run", "RUN-5", "--out", str(tmp_path)], hub(broken=("STR-1",))[0])
    assert code == 1 and files(tmp_path) == ["STR-2.cif"] and "STR-1.pdb  FAILED" in out


def test_an_empty_run_says_so_and_succeeds(tmp_path):
    code, out = get(["--run", "RUN-6", "--out", str(tmp_path)], hub()[0])
    assert code == 0 and "RUN-6: no structures" in out and files(tmp_path) == []


def test_an_unknown_run_is_an_error(tmp_path, capsys):
    assert get(["--run", "RUN-99", "--out", str(tmp_path)], hub()[0])[0] == 1
    assert "no run RUN-99" in capsys.readouterr().err


def test_an_existing_file_is_skipped_unless_overwrite(tmp_path):
    (tmp_path / "STR-1.pdb").write_text("mine")
    remote, seen = hub()
    code, out = get(["STR-1", "--out", str(tmp_path)], remote)
    assert code == 0 and (tmp_path / "STR-1.pdb").read_text() == "mine" and "skipped" in out
    assert get(["STR-1", "--out", str(tmp_path), "--overwrite"], remote)[0] == 0
    assert (tmp_path / "STR-1.pdb").read_text() == "data of STR-1"


def test_nothing_to_ask_for_is_a_usage_error(tmp_path, capsys):
    assert get(["--out", str(tmp_path)], hub()[0])[0] == 2
    assert "STR-n ids and/or --run" in capsys.readouterr().err


def test_without_a_hub_it_says_to_log_in(tmp_path, capsys):
    assert get(["STR-1", "--out", str(tmp_path)], None)[0] == 2
    assert "protops login" in capsys.readouterr().err


def test_out_is_required(capsys):
    with pytest.raises(SystemExit):
        get(["STR-1"], hub()[0])
