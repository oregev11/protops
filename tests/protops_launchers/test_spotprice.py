"""The spot price preview against fake EC2 / Service Quotas clients: no AWS is touched."""

from datetime import datetime, timedelta, timezone

import pytest

from protops_launchers.spotprice import (SPOT_QUOTA_CODE, AwsSpotPrices, PriceUnavailable, SpotPreview, format_preview,
                                         get_spot_prices)

NOW = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)


class FakeEc2:
    def __init__(self, history=None, error=None):
        self.history, self.error, self.calls = history or [], error, []

    def get_paginator(self, name):
        assert name == "describe_spot_price_history"
        return self

    def paginate(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return [{"SpotPriceHistory": self.history}]


class FakeQuotas:
    def __init__(self, value=None, error=None):
        self.value, self.error, self.calls = value, error, []

    def get_service_quota(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return {"Quota": {"Value": self.value}}


def entry(zone, price, minutes_ago=5):
    return {"AvailabilityZone": zone, "SpotPrice": str(price), "Timestamp": NOW - timedelta(minutes=minutes_ago)}


def prices(ec2, quotas, region="us-east-1"):
    return AwsSpotPrices(ec2, quotas, region=region, clock=lambda: NOW)


def test_newest_price_per_zone_cheapest_first_and_the_query_is_one_instance_type():
    ec2 = FakeEc2([entry("us-east-1a", 0.30, 50), entry("us-east-1a", 0.16, 5), entry("us-east-1c", 0.21)])

    preview = prices(ec2, FakeQuotas(8)).preview("T4:1")

    assert (preview.instance_type, preview.vcpus, preview.on_demand) == ("g4dn.xlarge", 4, 0.526)
    assert list(preview.zone_prices.items()) == [("us-east-1a", 0.16), ("us-east-1c", 0.21)]
    assert ec2.calls[0]["InstanceTypes"] == ["g4dn.xlarge"] and ec2.calls[0]["StartTime"] == NOW - timedelta(days=1)


def test_the_quota_is_read_from_the_spot_vcpu_code():
    quotas = FakeQuotas(0)

    preview = prices(FakeEc2([entry("a", 0.2)]), quotas).preview("A10G")

    assert preview.quota_vcpus == 0 and quotas.calls == [{"ServiceCode": "ec2", "QuotaCode": SPOT_QUOTA_CODE}]


def test_an_unreadable_quota_keeps_the_prices_and_says_how_to_look():
    preview = prices(FakeEc2([entry("a", 0.2)]), FakeQuotas(error=RuntimeError("AccessDenied"))).preview("T4")

    assert preview.quota_vcpus is None and "AccessDenied" in preview.notes[0] and SPOT_QUOTA_CODE in preview.notes[0]


@pytest.mark.parametrize("gpu, why", [(None, "no --gpu"), ("A100:4", "no preview for A100:4"), ("T4:2", "no preview for T4:2")])
def test_gpus_without_one_obvious_instance_say_so(gpu, why):
    with pytest.raises(PriceUnavailable, match=why):
        prices(FakeEc2([entry("a", 0.2)]), FakeQuotas(4)).preview(gpu)


def test_no_price_for_the_type_and_a_refused_query_are_explained():
    with pytest.raises(PriceUnavailable, match="no spot price for g4dn.xlarge"):
        prices(FakeEc2([]), FakeQuotas(4)).preview("T4")
    with pytest.raises(PriceUnavailable, match="ec2:DescribeSpotPriceHistory"):
        prices(FakeEc2(error=RuntimeError("UnauthorizedOperation")), FakeQuotas(4)).preview("T4")


def test_the_cloud_and_region_come_from_the_infra_setting():
    assert get_spot_prices("aws/eu-west-1").region == "eu-west-1"
    assert get_spot_prices(None, ec2=FakeEc2(), quotas=FakeQuotas()).region
    with pytest.raises(PriceUnavailable, match="no spot price preview for 'gcp'"):
        get_spot_prices("gcp/us-central1")


def test_the_text_shows_discount_cost_and_a_too_low_quota():
    preview = SpotPreview("g4dn.xlarge", "us-east-1", {"us-east-1a": 0.1578, "us-east-1c": 0.263}, 0.526, 4, 0.0)

    text = format_preview(preview, hours=2)

    assert "us-east-1a" in text and "70% below on-demand" in text
    assert "one VM for 2h: $0.32 – $0.53" in text
    assert "spot vCPU quota: 0 · this run needs 4 → TOO LOW" in text and SPOT_QUOTA_CODE in text
    assert "jobs controller" in text   # waiting is not free


def test_the_on_demand_line_names_the_table_region_and_warns_for_other_regions():
    us_east_1 = format_preview(SpotPreview("g4dn.xlarge", "us-east-1", {"z": 0.2}, 0.526, 4, 8.0))
    us_east_2 = format_preview(SpotPreview("g4dn.xlarge", "us-east-2", {"z": 0.2}, 0.526, 4, 8.0))

    assert "on-demand (us-east-1 list price):" in us_east_1
    assert "on-demand (us-east-1 list price, us-east-2 can differ a little):" in us_east_2


def test_enough_quota_is_called_enough():
    text = format_preview(SpotPreview("g4dn.xlarge", "us-east-1", {"z": 0.2}, 0.526, 4, 8.0))

    assert "→ enough" in text and "one VM for" not in text
