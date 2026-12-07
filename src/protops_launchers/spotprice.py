"""What spot costs right now, before you rent anything. Read-only: it only asks AWS for prices and your quota.

Spot is not a bid. You pay the *going rate* of the instance type in the zone SkyPilot picks, it moves slowly, and
AWS never charges more than the on-demand price. Whether you get a VM at all depends on free capacity and on your
spot vCPU quota (a new account has 0). `protops runner start --run RUN-n --spot --dry-run` prints this preview:

    spot T4 → g4dn.xlarge in us-east-1 (current going rate, per zone)
      us-east-1a   $0.1580/h   70% below on-demand
      us-east-1c   $0.2110/h   60% below on-demand
    on-demand (us-east-1 list price): $0.526/h
    spot vCPU quota: 0 · this run needs 4 → quota too low: the start would wait for ever (request L-3819A6DF)

AWS only for now: a cloud is a `SpotPrices` registered by name in `SPOT_PRICES` (Azure / GCP are a follow-up).
The clients are injected so tests never touch AWS. **Unverified against real AWS**.
"""

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Protocol

from protops_core.gpus import gpu_count

SPOT_QUOTA_CODE = "L-3819A6DF"   # "All G and VT Spot Instance Requests", in vCPUs (docs/setup.md, C.0)
DEFAULT_REGION = "us-east-1"
# Re-check the prices on https://aws.amazon.com/ec2/pricing/on-demand/ (us-east-1, Linux) when they drift.
# One VM per GPU type for a one-GPU run: (instance type, vCPUs, on-demand $/h, us-east-1 list price). A bigger count has
# no single obvious instance: the preview says so instead of guessing.
AWS_INSTANCES = {"T4": ("g4dn.xlarge", 4, 0.526), "A10G": ("g5.xlarge", 4, 1.006), "L4": ("g6.xlarge", 4, 0.8048)}


class PriceUnavailable(Exception):
    """The preview can't be made (a cloud we don't price, a GPU without a known instance, AWS refused): the message says why."""


@dataclass
class SpotPreview:
    instance_type: str
    region: str
    zone_prices: dict[str, float]    # zone → current spot $/h, cheapest first
    on_demand: float                 # $/h list price
    vcpus: int                       # what the run needs
    quota_vcpus: float | None        # the account's spot vCPU quota; None = could not be read
    notes: list[str] = field(default_factory=list)


class SpotPrices(Protocol):
    def preview(self, accelerators: str | None) -> SpotPreview:
        """The current spot prices (and quota) for a run that asks SkyPilot for `accelerators` (e.g. `'T4:1'`)."""
        ...


class AwsSpotPrices:
    """`SpotPrices` over EC2 `DescribeSpotPriceHistory` and Service Quotas.

    Example:
        >>> AwsSpotPrices(ec2, quotas, region="us-east-1").preview("T4:1").instance_type
        'g4dn.xlarge'
    """

    def __init__(self, ec2=None, quotas=None, *, region: str | None = None, clock: Callable[[], datetime] | None = None):
        self.region = region or os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or DEFAULT_REGION
        self._ec2, self._quotas = ec2, quotas
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def preview(self, accelerators: str | None) -> SpotPreview:
        instance, vcpus, on_demand = self._instance(accelerators)
        prices = self._zone_prices(instance)
        if not prices:
            raise PriceUnavailable(f"AWS lists no spot price for {instance} in {self.region} in the last day: "
                                   "the type may not be offered there")
        quota, notes = self._quota()
        return SpotPreview(instance, self.region, dict(sorted(prices.items(), key=lambda item: item[1])), on_demand, vcpus, quota, notes)

    @staticmethod
    def _instance(accelerators: str | None) -> tuple[str, int, float]:
        if accelerators is None:
            raise PriceUnavailable("a run with no --gpu rents a small CPU VM: its price depends on the size SkyPilot picks, "
                                   "so there is no preview for it")
        kind = accelerators.split(":")[0].upper()
        if gpu_count(accelerators) != 1 or kind not in AWS_INSTANCES:
            raise PriceUnavailable(f"no preview for {accelerators}: it covers one {'/'.join(AWS_INSTANCES)} per VM "
                                   "(SkyPilot picks the instance for the others)")
        return AWS_INSTANCES[kind]

    def _zone_prices(self, instance: str) -> dict[str, float]:
        """The newest price of each zone. The history holds only price *changes*, so a stable price needs a wide window."""
        try:
            pages = self.ec2.get_paginator("describe_spot_price_history").paginate(
                InstanceTypes=[instance], ProductDescriptions=["Linux/UNIX"], StartTime=self._clock() - timedelta(days=1))
            newest: dict[str, tuple[datetime, float]] = {}
            for page in pages:
                for entry in page["SpotPriceHistory"]:
                    zone, stamp = entry["AvailabilityZone"], entry["Timestamp"]
                    if zone not in newest or stamp > newest[zone][0]:
                        newest[zone] = (stamp, float(entry["SpotPrice"]))
        except PriceUnavailable:
            raise
        except Exception as exc:
            raise PriceUnavailable(f"AWS refused the price query ({exc}); the API host needs ec2:DescribeSpotPriceHistory") from exc
        return {zone: price for zone, (_, price) in newest.items()}

    def _quota(self) -> tuple[float | None, list[str]]:
        try:
            value = self.quotas.get_service_quota(ServiceCode="ec2", QuotaCode=SPOT_QUOTA_CODE)["Quota"]["Value"]
            return float(value), []
        except Exception as exc:   # a missing permission must not hide the prices
            return None, [f"could not read the spot vCPU quota ({exc}); look: aws service-quotas get-service-quota "
                          f"--service-code ec2 --quota-code {SPOT_QUOTA_CODE} --region {self.region}"]

    @property
    def ec2(self):
        if self._ec2 is None:
            import boto3
            self._ec2 = boto3.client("ec2", region_name=self.region)
        return self._ec2

    @property
    def quotas(self):
        if self._quotas is None:
            import boto3
            self._quotas = boto3.client("service-quotas", region_name=self.region)
        return self._quotas


SPOT_PRICES: dict[str, Callable[..., SpotPrices]] = {"aws": AwsSpotPrices}


def get_spot_prices(infra: str | None = None, **options) -> SpotPrices:
    """The price source for `PROTOPS_SKY_INFRA` (`aws`, `aws/us-east-2`; empty = AWS, SkyPilot's default here).

    Example:
        >>> get_spot_prices("aws/eu-west-1").region
        'eu-west-1'
    """
    cloud, _, region = (infra or "aws").partition("/")
    if cloud.lower() not in SPOT_PRICES:
        raise PriceUnavailable(f"no spot price preview for {cloud!r} yet: only {', '.join(SPOT_PRICES)}")
    return SPOT_PRICES[cloud.lower()](region=region or None, **options)


def format_preview(preview: SpotPreview, hours: float | None = None) -> str:
    """The text `--dry-run` prints. `hours` (the run's `--max-lifetime`) adds an upper estimate for one VM.

    Example:
        >>> print(format_preview(preview, hours=2).splitlines()[0])
        spot g4dn.xlarge in us-east-1: the going rate now, per zone (SkyPilot picks the zone)
    """
    lines = [f"spot {preview.instance_type} in {preview.region}: the going rate now, per zone (SkyPilot picks the zone)"]
    for zone, price in preview.zone_prices.items():
        lines.append(f"  {zone:<14} ${price:.4f}/h   {100 * (1 - price / preview.on_demand):.0f}% below on-demand")
    other = f", {preview.region} can differ a little" if preview.region != DEFAULT_REGION else ""
    lines.append(f"on-demand (us-east-1 list price{other}): ${preview.on_demand:.3f}/h. You never pay more than that; the rate can move while you run.")
    if hours is not None:
        worst = max(preview.zone_prices.values())
        lines.append(f"one VM for {hours:g}h: ${min(preview.zone_prices.values()) * hours:.2f} – ${worst * hours:.2f} at today's rates")
    if preview.quota_vcpus is not None:
        verdict = "enough" if preview.quota_vcpus >= preview.vcpus else \
            f"TOO LOW: the start would wait for ever, request an increase ({SPOT_QUOTA_CODE}, docs/setup.md C.0)"
        lines.append(f"spot vCPU quota: {preview.quota_vcpus:g} · this run needs {preview.vcpus} → {verdict}")
    lines += [f"note: {note}" for note in preview.notes]
    lines.append("Waiting for spot rents no GPU, but SkyPilot's jobs controller VM (~$0.08/h) runs until the start or the deadline.")
    return "\n".join(lines)
