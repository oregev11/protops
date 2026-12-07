# Contributing to protops

Thanks for helping. This page takes you from a fork to a passing mock-model run, then to adding a model of your own.
How it fits together: [docs/how-it-works.md](docs/how-it-works.md). Licence: [MIT](LICENSE) (model code and weights keep their own, see
[docs/model-licences.md](docs/model-licences.md)).

## 1. From a fork to a passing mock-model run

You need Docker, `git`, `pyenv` and `pipenv`.

```bash
git clone https://github.com/<you>/protops && cd protops       # your fork
pyenv install -s 3.11.7 && pyenv local 3.11.7
pipenv install --dev
pipenv run pre-commit install                                   # the fast unit suite runs on every commit
pipenv run pytest -q -m "not integration"                       # the unit suite: no Docker, no database

echo "export PATH=\"$PWD/bin:\$PATH\"" >> ~/.bashrc && exec bash   # the `protops` command, from any folder
protops up && protops seed                                      # Postgres + the API on this machine
protops build mock_model                                        # a fake model: no GPU, no weights
protops login --url http://localhost:8000
protops run submit --model mock-model --task generate --sequences tests/fixtures/example.fasta --start-runner
protops run wait RUN-3                                          # use the number submit printed
```

The full suite (unit + integration) needs a Postgres it can **create a database on**. It creates its
own `protops_test_*` database for each run and drops it afterwards, so it cannot touch a database you
care about — not even the compose one (see [Testing](docs/development.md#testing)):

```bash
docker run -d --rm --name protops-test-pg -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:5599:5432 postgres:16
pipenv run pytest -q   # about 10 min; finds the throwaway on 5599 by itself
```

Port 5599 is the default, so no `DATABASE_URL` is needed. To use a different cluster, point
`PROTOPS_TEST_POSTGRES_URL` at it — the database named in a URL is ignored, only its host, port and
credentials are used.

## 2. Adding a model (on a branch or fork)

A model is a folder `models/<name>/` (adapter, `main.py`, Dockerfile, README) behind the model container's HTTP contract ([models/README.md](models/README.md)). You never change protops itself.

```bash
git switch -c add-my-model
pipenv run python scripts/new_model.py my_model --source <hf-id|repo-url|image> --source-type huggingface --task score   # scaffold
$EDITOR models/my_model/adapter.py                              # the TODO(create-model-wrapper) markers
pipenv run pytest -q tests/models/test_my_model.py              # the task methods, with a fake model: no weights, no Docker
protops build my_model                                          # the image, labelled with your commit and repo
scripts/smoke_model.sh my_model                                 # start it and call it
protops run submit --model my-model --task score --sequences tests/fixtures/example.fasta --start-runner
```

(With Claude Code, `/create-model-wrapper` does the scaffold and the wrapper for you.) Every model README must give a
copy-paste run for each mode it serves, as the existing ones do.

## 3. Sending it upstream, or keeping it private

- **Upstream:** open a PR from your branch with the model folder, its tests and its README. State the licence of the code and
  the weights in the PR; it goes into [docs/model-licences.md](docs/model-licences.md). Never commit weights or credentials.
- **Private:** keep the branch in your fork and use your own registry: `PROTOPS_REGISTRY=<your registry> protops images push my_model`. A run records the commit **and the repo it was built from**, so it stays reproducible from your fork.
  Publish a weight-bearing image only if the weights' licence allows redistribution.

## Checks that run on every pull request

Cheap checks keep secrets and private details out of a repository whose history is public. Run them before you push:

```bash
pipenv run pre-commit install                    # once: runs the fast suite and gitleaks on every commit
pipenv run pytest tests/test_repo_hygiene.py tests/test_docs_links.py -q      # the guard and the docs link check
```

- **No secrets.** gitleaks scans the tree and the commits of the PR (`.gitleaks.toml` allow-lists one placeholder a test uses).
- **No private references.** A file must not contain a tracker ticket id, a `[[wiki link]]`, or a pointer to a document that is
  not in this repository: write the reason in place, or link a public doc.
- **No personal data.** Examples use `alice`, `/home/alice`, `203.0.113.x` and the account id `123456789012`.
- **Links resolve.** A relative link in a markdown file must point to a file that exists.

## Conventions

- One branch per ticket/change, a PR per branch, merge commits (no squash): history checks rely on real ancestry.
- pytest only; new code comes with its `tests/<module>/test_*.py` in the same commit.
- All config is environment variables (see [docs/config-audit.md](docs/config-audit.md)); nothing machine-specific or secret in the tree.
- After a change to `src/protops_db/models.py`: `PYTHONPATH=src pipenv run python -m protops_db.schema_doc` and commit `docs/db-tables.md`.
