"""protops-service: the API-side half of the runner/server split.

Everything here may use the DB and storage; runner-side code may not (the K8 rule, checked by
`tests/protops_runner/test_k8_boundaries.py`). Today it holds the two pieces that only the
process owning the DB should run:

- `page_writer.write_page`: a model's result page into catalog rows and structure files.
- `report.render_report`: the live HTML report of a run.

Later PRs add the runner service, the routers and the tokens next to them.
"""
