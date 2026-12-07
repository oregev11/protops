"""What the API says about runs and runners, as text.

`status.format_status`, `results.format_results`, `runners.format_runners` build the text `protops run status`,
`run result` and `runners list` print. They live next to the data they read (the DB), so the CLI can ask the API
for the finished text instead of reading the database itself. Moved here from `protops_cli`, unchanged.
"""
