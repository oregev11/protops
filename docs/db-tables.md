# DB tables

[← back to the protops README](../README.md)

## DB tables

Every table's columns, generated from `src/protops_db/models.py`; don't
edit by hand. After changing a model, regenerate (a unit test fails while
it's stale):

```bash
# regenerate the DB tables below
PYTHONPATH=src pipenv run python -m protops_db.schema_doc
```

<!-- schema:start -->
### `compute_hosts`

| column | type | nullable | notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `handle` | INTEGER | no | auto-numbered, unique |
| `hid` | VARCHAR | no | generated: `'HST-' \|\| handle` |
| `name` | VARCHAR | no |  |
| `launcher` | VARCHAR | no |  |
| `launch_ref` | VARCHAR | yes |  |
| `instance_type` | VARCHAR | yes |  |
| `spot` | BOOLEAN | no |  |
| `devices` | VARCHAR[] | no |  |
| `gpu_type` | VARCHAR | yes |  |
| `status` | VARCHAR | no |  |
| `usd_per_hour` | FLOAT | yes |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | no |  |
| `last_seen_at` | TIMESTAMP WITH TIME ZONE | no |  |
| `terminated_at` | TIMESTAMP WITH TIME ZONE | yes |  |

### `runs`

| column | type | nullable | notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `handle` | INTEGER | no | auto-numbered, unique |
| `hid` | VARCHAR | no | generated: `'RUN-' \|\| handle` |
| `model_name` | VARCHAR | no |  |
| `model_version` | VARCHAR | no |  |
| `git_sha` | VARCHAR | yes |  |
| `task` | VARCHAR | no |  |
| `params` | JSONB | no |  |
| `prep` | JSONB | yes |  |
| `status` | VARCHAR | no |  |
| `model_endpoint` | VARCHAR | yes |  |
| `processed_count` | INTEGER | no |  |
| `produced_count` | INTEGER | no |  |
| `total_expected` | INTEGER | yes |  |
| `error_summary` | VARCHAR | yes |  |
| `spot_wait_until` | TIMESTAMP WITH TIME ZONE | yes |  |
| `cleared_at` | TIMESTAMP WITH TIME ZONE | yes |  |
| `log_uri` | VARCHAR | yes |  |
| `report_uri` | VARCHAR | yes |  |
| `gpu` | VARCHAR | yes |  |
| `n_shards` | INTEGER | no |  |
| `submitted_by` | VARCHAR | yes |  |
| `model_image` | VARCHAR | yes |  |
| `model_image_pinned` | BOOLEAN | no |  |
| `model_pin` | JSONB | yes |  |
| `build_record` | JSONB | yes |  |
| `request` | JSONB | yes |  |
| `reproduced_from` | UUID | yes | FK → `runs.id` |
| `input_cursor` | INTEGER | yes |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | yes |  |
| `finished_at` | TIMESTAMP WITH TIME ZONE | yes |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no |  |

### `run_inputs`

| column | type | nullable | notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `handle` | INTEGER | no | auto-numbered, unique |
| `hid` | VARCHAR | no | generated: `'IPT-' \|\| handle` |
| `run_id` | UUID | no | FK → `runs.id` |
| `item` | VARCHAR | no |  |

### `runners`

| column | type | nullable | notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `handle` | INTEGER | no | auto-numbered, unique |
| `hid` | VARCHAR | no | generated: `'RNR-' \|\| handle` |
| `host_id` | UUID | no | FK → `compute_hosts.id` |
| `run_id` | UUID | yes | FK → `runs.id` |
| `parent_id` | UUID | yes | FK → `runners.id` |
| `started_by` | VARCHAR | yes |  |
| `git_sha` | VARCHAR | yes |  |
| `image` | VARCHAR | yes |  |
| `launcher` | VARCHAR | no |  |
| `launch_ref` | VARCHAR | yes |  |
| `status` | VARCHAR | no |  |
| `shards_claimed` | INTEGER | no |  |
| `shards_finished` | INTEGER | no |  |
| `active_shards` | INTEGER | no |  |
| `last_error` | VARCHAR | yes |  |
| `exit_reason` | VARCHAR | yes |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | no |  |
| `heartbeat_at` | TIMESTAMP WITH TIME ZONE | no |  |
| `stopped_at` | TIMESTAMP WITH TIME ZONE | yes |  |
| `holding_until` | TIMESTAMP WITH TIME ZONE | yes |  |

### `run_input_parts`

| column | type | nullable | notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `input_id` | UUID | no | FK → `run_inputs.id` |
| `input_type` | VARCHAR | no |  |
| `ref_id` | UUID | no |  |

### `run_shards`

| column | type | nullable | notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `handle` | INTEGER | no | auto-numbered, unique |
| `hid` | VARCHAR | no | generated: `'SHD-' \|\| handle` |
| `run_id` | UUID | no | FK → `runs.id` |
| `shard_index` | INTEGER | no |  |
| `item_from` | INTEGER | yes |  |
| `item_to` | INTEGER | yes |  |
| `count` | INTEGER | yes |  |
| `seed` | INTEGER | yes |  |
| `status` | VARCHAR | no |  |
| `runner_id` | UUID | yes | FK → `runners.id` |
| `model_endpoint` | VARCHAR | yes |  |
| `result_cursor` | VARCHAR | yes |  |
| `processed_count` | INTEGER | no |  |
| `produced_count` | INTEGER | no |  |
| `total_expected` | INTEGER | yes |  |
| `attempt` | INTEGER | no |  |
| `error_summary` | VARCHAR | yes |  |
| `model_log_uri` | VARCHAR | yes |  |
| `prep` | JSONB | yes |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | yes |  |
| `finished_at` | TIMESTAMP WITH TIME ZONE | yes |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no |  |

### `sequences`

| column | type | nullable | notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `handle` | INTEGER | no | auto-numbered, unique |
| `hid` | VARCHAR | no | generated: `'SEQ-' \|\| handle` |
| `run_id` | UUID | yes | FK → `runs.id` |
| `input_item_id` | UUID | yes | FK → `run_inputs.id` |
| `source` | VARCHAR | yes |  |
| `organism` | VARCHAR | yes |  |
| `annotations` | JSONB | yes |  |
| `sequence` | TEXT | no |  |

### `compute_leases`

| column | type | nullable | notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `host_id` | UUID | no | FK → `compute_hosts.id` |
| `device` | VARCHAR | no |  |
| `runner_id` | UUID | no | FK → `runners.id` |
| `shard_id` | UUID | yes | FK → `run_shards.id` |
| `leased_at` | TIMESTAMP WITH TIME ZONE | no |  |
| `heartbeat_at` | TIMESTAMP WITH TIME ZONE | no |  |
| `released_at` | TIMESTAMP WITH TIME ZONE | yes |  |

### `runner_claims`

| column | type | nullable | notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `runner_id` | UUID | no | FK → `runners.id` |
| `shard_id` | UUID | no | FK → `run_shards.id` |
| `claimed_at` | TIMESTAMP WITH TIME ZONE | no |  |
| `released_at` | TIMESTAMP WITH TIME ZONE | yes |  |
| `outcome` | VARCHAR | yes |  |

### `structures`

| column | type | nullable | notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `handle` | INTEGER | no | auto-numbered, unique |
| `hid` | VARCHAR | no | generated: `'STR-' \|\| handle` |
| `sequence_id` | UUID | yes | FK → `sequences.id` |
| `run_id` | UUID | yes | FK → `runs.id` |
| `input_item_id` | UUID | yes | FK → `run_inputs.id` |
| `storage_uri` | VARCHAR | no |  |
| `format` | VARCHAR | no |  |
| `content_hash` | VARCHAR | yes |  |

### `scores`

| column | type | nullable | notes |
|---|---|---|---|
| `id` | UUID | no | PK |
| `run_id` | UUID | no | FK → `runs.id` |
| `input_item_id` | UUID | yes | FK → `run_inputs.id` |
| `sequence_id` | UUID | yes | FK → `sequences.id` |
| `structure_id` | UUID | yes | FK → `structures.id` |
| `metric` | VARCHAR | no |  |
| `value` | FLOAT | no |  |
<!-- schema:end -->

