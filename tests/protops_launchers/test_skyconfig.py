"""SkyPilot's config file is rendered from env: the hub's VPC, group and profiles, never SkyPilot's defaults."""

import yaml

from protops_launchers import skyconfig

HUB = {
    "PROTOPS_SKY_VPC_NAME": "protops",
    "PROTOPS_SKY_SECURITY_GROUP": "protops-gpu-vm",
    "PROTOPS_SKY_NODE_PROFILE": "protops-gpu-vm",
    "PROTOPS_SKY_CONTROLLER_PROFILE": "protops-sky-controller",
    "PROTOPS_SKY_INFRA": "aws/us-east-2",
}


def test_the_hub_env_pins_network_identities_and_region():
    config = skyconfig.render(HUB)
    assert config["aws"] == {
        "vpc_name": "protops",
        "security_group_name": "protops-gpu-vm",
        "remote_identity": [{"sky-jobs-controller-*": "protops-sky-controller"}, {"*": "protops-gpu-vm"}],   # first match wins
    }
    assert config["jobs"]["controller"]["resources"]["infra"] == "aws/us-east-2"
    assert config["jobs"]["controller"]["autostop"] == {"idle_minutes": 10, "down": True}   # terminated when idle: a stopped VM still bills its disk


def test_without_a_controller_profile_every_cluster_gets_the_node_profile():
    env = {k: v for k, v in HUB.items() if k != "PROTOPS_SKY_CONTROLLER_PROFILE"}
    assert skyconfig.render(env)["aws"]["remote_identity"] == [{"*": "protops-gpu-vm"}]


def test_no_env_means_no_config():
    assert skyconfig.render({}) == {}


def test_write_creates_the_file_and_leaves_a_laptop_alone(tmp_path):
    path = skyconfig.write(HUB, str(tmp_path / "sub" / "config.yaml"))
    assert yaml.safe_load(path.read_text()) == skyconfig.render(HUB)
    assert skyconfig.write({}, str(tmp_path / "none.yaml")) is None and not (tmp_path / "none.yaml").exists()
