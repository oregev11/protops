"""Cost guards: every refusal, the spend estimate, and the lifetime every rented runner gets."""

from datetime import datetime, timedelta, timezone

import pytest

from protops_config.config import LaunchConfig
from protops_db.workloads import register_host
from protops_service.guards import StartSlots, cap_hold, check_launch, month_spend_usd, with_max_lifetime
from protops_wire.errors import Conflict, TooBusy

NOW = datetime(2026, 10, 15, 12, 0, tzinfo=timezone.utc)


def test_the_caps_come_from_the_api_environment_with_safe_defaults():
    assert (LaunchConfig.from_env({}).max_nodes, LaunchConfig.from_env({}).monthly_budget_usd,
            LaunchConfig.from_env({}).max_lifetime, LaunchConfig.from_env({}).max_concurrent_starts) == (4, None, "6h", 3)
    assert LaunchConfig.from_env({"PROTOPS_MAX_CONCURRENT_STARTS": "5"}).max_concurrent_starts == 5
    config = LaunchConfig.from_env({"PROTOPS_MAX_NODES": "2", "PROTOPS_MONTHLY_BUDGET_USD": "50", "PROTOPS_MAX_LIFETIME": "90m"})
    assert (config.max_nodes, config.monthly_budget_usd, config.max_lifetime) == (2, 50.0, "90m")


def test_more_vms_than_allowed_is_refused_before_anything_else():
    with pytest.raises(Conflict, match="--n-parallel 8 asks for 8 VMs; PROTOPS_MAX_NODES allows 4"):
        check_launch(None, LaunchConfig(max_nodes=4), ["--run", "RUN-9", "--n-parallel", "8"])


def test_every_rented_runner_gets_a_lifetime_unless_you_gave_one():
    launch = LaunchConfig(max_lifetime="2h")
    assert with_max_lifetime(["--run", "RUN-9"], launch) == ["--run", "RUN-9", "--max-lifetime", "7200s"]
    assert with_max_lifetime(["--run", "RUN-9", "--max-lifetime", "30m"], launch) == ["--run", "RUN-9", "--max-lifetime", "30m"]


@pytest.mark.integration
def test_the_months_spend_is_host_hours_times_price(db_session):
    def host(name, started, ended, usd, terminated=True):
        row = register_host(db_session, name=name, devices=[], usd_per_hour=usd, spot=True)
        row.started_at, row.last_seen_at = started, ended
        row.terminated_at = ended if terminated else None

    host("a", NOW - timedelta(hours=4), NOW - timedelta(hours=2), 0.5)                  # 2 h × 0.5 = 1.00
    host("b", datetime(2026, 9, 30, 22, 0, tzinfo=timezone.utc), datetime(2026, 10, 1, 2, 0, tzinfo=timezone.utc), 1.0)  # last month's hours don't count: 2 h
    host("c", NOW - timedelta(hours=1), NOW, 2.0, terminated=False)                      # still seen now: 1 h × 2 = 2.00
    register_host(db_session, name="laptop", devices=[])                                 # unpriced: free
    db_session.flush()

    assert month_spend_usd(db_session, NOW) == pytest.approx(1.0 + 2.0 + 2.0)


@pytest.mark.integration
def test_a_launch_over_the_budget_is_refused_and_says_by_how_much(db_session):
    row = register_host(db_session, name="cloud-1", devices=[], usd_per_hour=10.0, spot=True)
    row.started_at, row.last_seen_at = datetime.now(timezone.utc) - timedelta(hours=3), datetime.now(timezone.utc)
    db_session.flush()

    with pytest.raises(Conflict, match=r"estimated spend \$30\.\d+ is over the \$20\.00 budget .* by \$10\.\d+: no new VMs"):
        check_launch(db_session, LaunchConfig(monthly_budget_usd=20.0), ["--run", "RUN-9"])
    check_launch(db_session, LaunchConfig(monthly_budget_usd=100.0), ["--run", "RUN-9"])
    check_launch(db_session, LaunchConfig(), ["--run", "RUN-9"])   # no budget set: not checked


def test_a_hold_cannot_outlast_the_vm():
    launch = LaunchConfig(max_lifetime="2h")
    assert cap_hold(["--run", "RUN-9", "--hold-on-failure", "30m"], launch) == (["--run", "RUN-9", "--hold-on-failure", "30m"], [])
    args, notices = cap_hold(["--run", "RUN-9", "--hold-on-failure", "10h"], launch)
    assert args == ["--run", "RUN-9", "--hold-on-failure", "7200s"]
    assert notices == ["--hold-on-failure 10h is longer than the 2h max lifetime: cut to 2h"]
    args, _ = cap_hold(["--hold-on-failure=3h", "--max-lifetime", "1h"], launch)   # the flag's own lifetime counts
    assert args == ["--hold-on-failure=3600s", "--max-lifetime", "1h"]
    assert cap_hold(["--run", "RUN-9"], launch) == (["--run", "RUN-9"], [])


def test_only_so_many_starts_run_at_once_and_a_slot_comes_back_even_after_an_error():
    slots = StartSlots()
    with slots.take(limit=2), slots.take(limit=2):
        with pytest.raises(TooBusy, match="2 runner start.s. already in progress .PROTOPS_MAX_CONCURRENT_STARTS=2.") as busy:
            with slots.take(limit=2):
                pass
        assert busy.value.retry_after_s == 30
    with pytest.raises(RuntimeError), slots.take(limit=1):
        raise RuntimeError("the launcher failed")
    with slots.take(limit=1):   # the failed start did not keep its slot
        pass
