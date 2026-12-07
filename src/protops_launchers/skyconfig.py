"""SkyPilot's own config (`~/.sky/config.yaml`), written from env so the API container needs no hand-made file.

SkyPilot defaults to the account's default VPC, creates its own security group and its own all-powerful IAM role
(`AmazonEC2FullAccess`). The cloud hub (`infra/aws`) owns all three, so this pins SkyPilot to them:

    PROTOPS_SKY_VPC_NAME            the hub's VPC (its Name tag)
    PROTOPS_SKY_SECURITY_GROUP      the group every SkyPilot VM joins (its rules are Terraform's; SkyPilot leaves them alone)
    PROTOPS_SKY_NODE_PROFILE        instance profile of the GPU VMs (ECR pull only)
    PROTOPS_SKY_CONTROLLER_PROFILE  instance profile of the jobs controller VM (may launch the GPU VMs, hand them only the node profile)
    PROTOPS_SKY_INFRA               `aws/us-east-2`: pins the region (the IAM policies only allow the hub's region)

With none of them set nothing is written (a laptop that uses SkyPilot directly keeps its own config).

Example:
    >>> render({"PROTOPS_SKY_VPC_NAME": "protops", "PROTOPS_SKY_SECURITY_GROUP": "protops-gpu-vm", "PROTOPS_SKY_NODE_PROFILE": "n", "PROTOPS_SKY_CONTROLLER_PROFILE": "c", "PROTOPS_SKY_INFRA": "aws/us-east-2"})["aws"]["remote_identity"]
    [{'sky-jobs-controller-*': 'c'}, {'*': 'n'}]
"""

import os
from pathlib import Path

import yaml

CONTROLLER_CLUSTERS = "sky-jobs-controller-*"   # SkyPilot's name for the jobs controller VM (`sky.utils.common.JOB_CONTROLLER_PREFIX`)
DEFAULT_PATH = "~/.sky/config.yaml"


def render(env: dict[str, str]) -> dict:
    """The SkyPilot config the env describes; `{}` when it describes none."""
    vpc, group = env.get("PROTOPS_SKY_VPC_NAME"), env.get("PROTOPS_SKY_SECURITY_GROUP")
    node, controller, infra = env.get("PROTOPS_SKY_NODE_PROFILE"), env.get("PROTOPS_SKY_CONTROLLER_PROFILE"), env.get("PROTOPS_SKY_INFRA")
    config: dict = {}
    aws = {key: value for key, value in (("vpc_name", vpc), ("security_group_name", group)) if value}
    if node:   # first match wins: the controller gets its own profile, every other cluster the node one
        aws["remote_identity"] = ([{CONTROLLER_CLUSTERS: controller}] if controller else []) + [{"*": node}]
    if aws:
        config["aws"] = aws
    if infra:   # a small controller that only babysits jobs, and is terminated (not just stopped: a stopped VM still bills its disk) after 10 idle minutes
        config["jobs"] = {"controller": {"resources": {"infra": infra, "cpus": "2+", "memory": "4+"},
                                         "autostop": {"idle_minutes": 10, "down": True}}}
    return config


def write(env: dict[str, str] | None = None, path: str | None = None) -> Path | None:
    """Write the config to `path` (default `$SKYPILOT_CONFIG` or ~/.sky/config.yaml); None when the env has none."""
    env = dict(os.environ) if env is None else env
    config = render(env)
    if not config:
        return None
    target = Path(path or env.get("SKYPILOT_CONFIG") or DEFAULT_PATH).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(yaml.safe_dump(config, sort_keys=False))
    return target
