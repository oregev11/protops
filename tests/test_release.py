"""The release script refuses bad input before touching anything, and the workflow publishes only the platform image."""

import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def release(*args):
    return subprocess.run([str(ROOT / "scripts/release.sh"), *args], capture_output=True, text=True, cwd=ROOT)


def test_a_version_that_is_not_x_y_z_is_refused():
    result = release("1.0")
    assert result.returncode == 1 and "is not vX.Y.Z" in result.stderr


def test_an_unknown_flag_is_refused():
    assert "unknown argument" in release("v0.0.1", "--force").stderr


def test_the_workflow_is_triggered_by_a_version_tag_and_pushes_only_the_root_image():
    flow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    assert flow[True]["push"]["tags"] == ["v[0-9]+.[0-9]+.[0-9]+"]   # YAML reads the key `on` as True
    build = [s for s in flow["jobs"]["image"]["steps"] if s.get("uses", "").startswith("docker/build-push-action")][0]["with"]
    assert build["context"] == "." and "file" not in build   # the root Dockerfile: no models/<name>/Dockerfile
    for label in ("image.source", "image.revision", "image.version"):
        assert f"org.opencontainers.{label}" in build["labels"]


def test_the_image_is_built_only_where_the_publish_variable_is_set():
    """The working repo tags too (scripts/release.sh) but must not build the image: the public repo does, from its own tree."""
    flow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    assert flow["jobs"]["image"]["if"] == "${{ vars.PUBLISH_IMAGE == 'true' }}"


def test_every_pull_request_checks_the_tree_that_would_be_published():
    """A fast job exports HEAD and runs the same checker as the publish script; it skips itself where the checker is out-listed."""
    flow = yaml.safe_load((ROOT / ".github/workflows/tests.yml").read_text())
    steps = flow["jobs"]["public-tree"]["steps"]
    commands = " ".join(s.get("run", "") for s in steps)
    assert "git archive HEAD" in commands and "scripts/check_public_tree.py" in commands and "gitleaks detect" in commands
    assert all("steps.has.outputs.yes" in s.get("if", "") for s in steps[2:])
    assert "services" not in flow["jobs"]["public-tree"]   # no database: it must stay cheap (the Actions minutes budget)


def test_notes_must_be_a_file():
    result = release("v9.9.9", "--notes", "/no/such/notes.md")
    assert result.returncode == 1 and "no such file" in result.stderr


def test_the_notes_end_up_in_the_tag_annotation_and_the_publish_workflow_reads_them_back(tmp_path):
    """A throwaway clone on main with a bare origin: release.sh --notes tags it, and `%(contents:body)` (what publish.yml
    copies into the public commit) is exactly the notes, without a repeated subject line."""
    import os
    import shutil
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

    def git(cwd, *args):
        done = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        return done.stdout.strip()

    origin, work = tmp_path / "origin.git", tmp_path / "work"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git(tmp_path, "clone", "-q", str(origin), str(work))
    git(work, "config", "user.name", "dev"); git(work, "config", "user.email", "dev@example.org")
    (work / "scripts").mkdir()
    for name in ("release.sh", "lib.sh"):
        shutil.copy(ROOT / "scripts" / name, work / "scripts" / name)
    git(work, "add", "-A"); git(work, "commit", "-qm", "first"); git(work, "push", "-q", "origin", "HEAD:main")
    git(work, "branch", "--set-upstream-to=origin/main")
    notes = tmp_path / "notes.md"; notes.write_text("First release.\n\nKnown limits\n- no queue\n")
    done = subprocess.run([str(work / "scripts/release.sh"), "v0.1.0", "--notes", str(notes), "--skip-ci-check"],
                          cwd=work, capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr
    assert git(origin, "tag", "-l", "--format=%(contents:subject)", "v0.1.0") == "protops v0.1.0"
    assert git(origin, "tag", "-l", "--format=%(contents:body)", "v0.1.0") == notes.read_text().strip()
