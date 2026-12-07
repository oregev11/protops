"""The cloud hub's Terraform (infra/aws) and its scripts, checked at $0: formatting and
validity without credentials or a backend, and the safety rules we promise (nothing open to the world, everything tagged).
No `plan`, no `apply`: those need an AWS account and cost money."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
INFRA = REPO / "infra" / "aws"
SCRIPTS = sorted((REPO / "scripts" / "cloud").glob("*.sh"))
TF_FILES = sorted(INFRA.glob("*.tf"))


def terraform(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["terraform", f"-chdir={INFRA}", *args], capture_output=True, text=True, timeout=300)


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_every_cloud_script_is_valid_bash_and_verbose(script):
    assert subprocess.run(["bash", "-n", str(script)], capture_output=True).returncode == 0
    if script.name != "lib.sh":
        text = script.read_text()
        assert "set -euo pipefail" in text and 'source "$(dirname "$0")/lib.sh"' in text and "step " in text   # scripts are verbose


def test_the_api_container_runs_under_an_init_that_reaps_zombies():
    """SkyPilot's child processes were never reaped under uvicorn as PID 1 (4,473 zombies in 17 h, then 'can't start new thread')."""
    boot = (INFRA / "apihost_user_data.sh.tftpl").read_text()
    assert re.search(r"docker run -d --init\b[^\n]*--name protops-api", boot)


def test_security_group_descriptions_use_only_the_characters_aws_accepts():
    """AWS rejects a description with e.g. an apostrophe, and only at apply time ("Invalid rule description")."""
    allowed = re.compile(r"[a-zA-Z0-9. _\-:/()#,@\[\]+=&;{}!$*]*")
    for tf in TF_FILES:
        if tf.name not in ("networking.tf", "apihost.tf"):
            continue
        for line_no, line in enumerate(tf.read_text().splitlines(), 1):
            match = re.match(r'\s*description\s*=\s*"(.*)"', line)
            assert not match or allowed.fullmatch(match[1]), f"{tf.name}:{line_no}: {match[1]!r}"


def test_only_the_apis_https_is_open_to_the_internet_inbound():
    """Only egress rules may say 0.0.0.0/0, except the API host's 443 (rented VMs have changing addresses) and the
    certificate challenge on 80; every other ingress rule names allowed_cidrs or a security group."""
    open_rules = []
    for path in TF_FILES:
        text = path.read_text()
        for name, body in re.findall(r'resource "aws_vpc_security_group_ingress_rule" "(\w+)" (\{.*?\n\})\n', text, re.S):
            if "0.0.0.0/0" in body:
                open_rules.append((name, re.search(r"from_port\s*=\s*(\d+)", body).group(1)))
        assert not re.search(r'ingress\s*\{[^}]*0\.0\.0\.0/0', text, re.S), f"{path.name}: inline ingress open to the world"
    assert sorted(open_rules) == [("api_host_acme", "80"), ("api_host_https", "443")]   # port 22 of the VM group is a for_each over var.vm_ssh_cidrs, checked below


def test_the_provider_tags_everything_as_protops():
    """destroy.sh checks nothing tagged project=protops is left: the default tags must say so."""
    assert 'project = "protops"' in (INFRA / "main.tf").read_text()
    assert "default_tags" in (INFRA / "versions.tf").read_text()


@pytest.mark.skipif(shutil.which("terraform") is None, reason="needs terraform")
def test_terraform_files_are_formatted():
    result = terraform("fmt", "-check", "-recursive", "-diff")
    assert result.returncode == 0, f"run `terraform -chdir=infra/aws fmt`:\n{result.stdout}"


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("terraform") is None, reason="needs terraform")
def test_terraform_configuration_is_valid_without_credentials_or_a_backend():
    """`init -backend=false` downloads the AWS provider (network, no account); `validate` never calls AWS."""
    init = terraform("init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    result = terraform("validate", "-json")
    assert result.returncode == 0, result.stdout


def iam_actions() -> list[str]:
    """Every IAM action named in infra/aws/iam.tf (the `actions = [...]` lists)."""
    text = (INFRA / "iam.tf").read_text()
    return [action for block in re.findall(r"actions\s*=\s*\[(.*?)\]", text, re.S) for action in re.findall(r'"([^"]+)"', block)]


def test_iam_never_grants_a_service_wide_wildcard():
    """Least privilege. `ec2:Describe*` is fine (read-only); `*`, `ec2:*`, `s3:*`, `iam:*` are not."""
    actions = iam_actions()
    assert actions, "no actions found: the test's parser is broken"
    assert [a for a in actions if a == "*" or a.endswith(":*")] == []


def test_a_gpu_vm_can_only_pull_images():
    """K8: the GPU VM role has no SSM, no S3, no EC2, no IAM. It reaches data only through the API."""
    text = (INFRA / "iam.tf").read_text()
    vm = text.split('data "aws_iam_policy_document" "gpu_vm"')[1].split("resource ")[0]
    services = {a.split(":")[0] for a in re.findall(r'"([a-z0-9]+:[A-Za-z*]+)"', vm)}
    assert services == {"ecr"}


def test_only_the_api_host_may_start_vms_and_it_may_pass_only_the_vm_role():
    text = (INFRA / "iam.tf").read_text()
    launch = text.split('data "aws_iam_policy_document" "launch_gpu_vms"')[1].split("resource ")[0]
    api = text.split('data "aws_iam_policy_document" "api_host"')[1].split("resource ")[0]
    pusher = text.split('data "aws_iam_policy_document" "image_pusher"')[1].split("resource ")[0]
    assert "ec2:RunInstances" in launch and "launch_gpu_vms" in api and "ec2:" not in pusher and "ssm:" not in pusher and "s3:" not in pusher


def test_the_sky_controller_launches_vms_through_the_shared_statements_and_holds_nothing_else():
    """The jobs controller VM launches the nodes. It gets exactly the API host's EC2 rights (and PassRole of the VM
    role only), no SSM, no bucket, no ECR; the API host may hand it its role."""
    text = (INFRA / "iam.tf").read_text()
    controller = text.split('resource "aws_iam_role_policy" "sky_controller"')[1].split("resource ")[0]
    assert "launch_gpu_vms" in controller and "ssm" not in controller and "s3" not in controller
    api = text.split('data "aws_iam_policy_document" "api_host"')[1].split("resource ")[0]
    assert "aws_iam_role.sky_controller.arn" in api.split("HandTheControllerItsRole")[1].split("}")[0]


def test_skypilot_is_pinned_to_the_hubs_group_vpc_and_profiles_and_may_ssh_only_from_known_groups():
    settings = (INFRA / "settings.tf").read_text()
    for name in ("PROTOPS_SKY_INFRA", "PROTOPS_SKY_VPC_NAME", "PROTOPS_SKY_SECURITY_GROUP", "PROTOPS_SKY_NODE_PROFILE", "PROTOPS_SKY_CONTROLLER_PROFILE"):
        assert name in settings
    net = (INFRA / "networking.tf").read_text()
    for rule in ("gpu_vm_ssh_from_api_host", "gpu_vm_internal"):
        body = net.split(f'"{rule}"')[1].split("\n}")[0]
        assert "referenced_security_group_id" in body and "0.0.0.0/0" not in body


def test_the_database_accepts_only_the_api_host_not_the_gpu_vms():
    networking = (INFRA / "networking.tf").read_text()
    assert "referenced_security_group_id = aws_security_group.api_host.id" in networking
    assert "aws_security_group.gpu_vm.id" not in networking.split('resource "aws_security_group" "db"')[1]
    assert "publicly_accessible    = length(var.allowed_cidrs) > 0" in (INFRA / "database.tf").read_text()


def test_the_api_host_has_a_name_sets_up_tls_and_a_root_only_env_file():
    host = (INFRA / "apihost.tf").read_text()
    assert 'var.api_domain != "" ? var.api_domain' in host and '.sslip.io"' in host   # no domain given: <ip>.sslip.io
    assert 'resource "aws_eip_association"' in host and "instance = aws_instance" not in host   # the IP exists before the host, or the name could not be derived
    assert 'http_tokens = "required"' in host and "encrypted   = true" in host
    boot = (INFRA / "apihost_user_data.sh.tftpl").read_text()
    assert "-v /var/lib/protops/home:/root" in boot   # SkyPilot's state survives an API restart
    assert "retry $attempt/60" in boot   # the image is pushed after the host starts booting: wait, do not fail once
    assert "chmod 600 /etc/protops/api.env" in boot and "caddy reverse-proxy --from ${api_domain}" in boot and " migrate" in boot
    assert "ssh" not in host.lower().replace("no ssh", "")   # reached by SSM Session Manager only


def test_the_launcher_may_pass_only_the_vm_role():
    text = (INFRA / "iam.tf").read_text()
    pass_role = text.split('sid       = "HandTheVmsOnlyTheirRole"')[1].split("}")[0]
    assert "aws_iam_role.gpu_vm.arn" in pass_role and '"*"' not in pass_role


def test_only_ec2_may_assume_the_vm_role():
    text = (INFRA / "iam.tf").read_text()
    assert 'identifiers = ["ec2.amazonaws.com"]' in text and text.count("principals {") == 1


def test_the_storage_bucket_is_private_encrypted_tls_only_and_never_force_destroyed_by_default():
    storage = (INFRA / "storage.tf").read_text()
    block = storage.split('resource "aws_s3_bucket_public_access_block" "storage"')[1].split("}")[0]
    assert all(re.search(rf"{flag}\s*=\s*true", block) for flag in (
        "block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets"))
    assert "BucketOwnerEnforced" in storage and 'sse_algorithm = "AES256"' in storage
    assert '"aws:SecureTransport"' in storage and 'effect    = "Deny"' in storage
    assert re.search(r'variable "force_destroy_storage" \{.*?default\s*=\s*false', (INFRA / "variables.tf").read_text(), re.S)


def test_the_bucket_name_matches_what_iam_grants():
    """iam.tf grants `local.bucket_name`; storage.tf must create exactly that bucket, or the VMs can't write to it."""
    assert "bucket        = local.bucket_name" in (INFRA / "storage.tf").read_text()
    assert 'bucket_name   = "${var.name}-storage-${local.account_id}"' in (INFRA / "iam.tf").read_text()


def test_the_storage_outputs_follow_the_env_contract():
    """The names `protops_config` reads (STORAGE_TARGET, STORAGE_S3_BUCKET, STORAGE_S3_REGION)."""
    outputs = (INFRA / "outputs.tf").read_text()
    for name in ("STORAGE_TARGET", "STORAGE_S3_BUCKET", "STORAGE_S3_REGION"):
        assert name in outputs and name in (REPO / "src" / "protops_config" / "config.py").read_text()


def test_the_database_is_encrypted_tls_only_backed_up_and_behind_the_security_group():
    db = (INFRA / "database.tf").read_text()
    assert re.search(r"storage_encrypted\s*=\s*true", db) and re.search(r'name\s*=\s*"rds.force_ssl"\s*\n\s*value\s*=\s*"1"', db)
    assert "vpc_security_group_ids = [aws_security_group.db.id]" in db        # the rules of networking.tf, nothing wider
    assert re.search(r'variable "db_backup_days" \{.*?default\s*=\s*7', (INFRA / "variables.tf").read_text(), re.S)
    assert "password = random_password.db.result" in db and not re.search(r'password\s*=\s*"[^"$]', db)   # never a literal


def test_the_database_url_is_where_the_api_hosts_boot_script_reads_it():
    """The API host writes every SSM parameter under /protops/ into its env file: the parameter must be
    /protops/DATABASE_URL, and a URL protops can use (psycopg2 driver, TLS)."""
    db = (INFRA / "database.tf").read_text()
    assert 'name  = "/${var.name}/DATABASE_URL"' in db and "--path /${name}/" in (INFRA / "apihost_user_data.sh.tftpl").read_text()
    assert re.search(r'variable "name" \{.*?default\s*=\s*"protops"', (INFRA / "variables.tf").read_text(), re.S)
    assert 'value = "postgresql+psycopg2://' in db and "?sslmode=require" in db and 'type  = "SecureString"' in db


def test_images_land_where_the_launchers_and_iam_expect():
    """`images push` writes <registry>/protops and <registry>/protops-model-<name>; iam.tf grants `protops*`."""
    variables = (INFRA / "variables.tf").read_text()
    repos = re.search(r'variable "ecr_repositories".*?default\s*=\s*\[(.*?)\]', variables, re.S).group(1)
    names = re.findall(r'"([^"]+)"', repos)
    assert "protops" in names and all(n == "protops" or n.startswith("protops-model-") for n in names)
    assert {"protops-model-mock-model", "protops-model-esm-if", "protops-model-esm2"} <= set(names)   # the models the tutorials push
    assert 'repository/${var.name}*' in (INFRA / "iam.tf").read_text()
    assert "${local.account_id}.dkr.ecr.${var.region}.amazonaws.com" in (INFRA / "outputs.tf").read_text()


def test_the_api_finds_its_settings_next_to_the_database_url():
    """Every name must be one the API reads (config.py / the skypilot launcher), all secure strings under /protops/."""
    settings = (INFRA / "settings.tf").read_text()
    config = "".join(path.read_text() for path in (REPO / "src" / "protops_config").glob("*.py")) + (REPO / "src" / "protops_service" / "tokens.py").read_text()
    for key in ("STORAGE_TARGET", "STORAGE_S3_BUCKET", "STORAGE_S3_REGION", "PROTOPS_TOKEN_SECRET", "PROTOPS_API_KEY",
                "PROTOPS_LAUNCHER", "PROTOPS_RUNNER_API_URL", "PROTOPS_MAX_NODES", "PROTOPS_MAX_LIFETIME", "PROTOPS_MONTHLY_BUDGET_USD",
                "PROTOPS_MAX_CONCURRENT_STARTS"):
        assert key in settings and key in config, key
    assert 'name  = "/${var.name}/${each.key}"' in settings and 'type  = "SecureString"' in settings


def test_no_budget_alarm_without_an_email_and_the_output_says_so():
    budget = (INFRA / "budget.tf").read_text()
    assert 'count        = var.budget_email == "" ? 0 : 1' in budget
    assert "NOT SET" in (INFRA / "outputs.tf").read_text()


def run_script(script: str, *args: str, env: dict, tmp_path: Path) -> subprocess.CompletedProcess:
    import os

    return subprocess.run(["bash", str(REPO / "scripts" / "cloud" / script), *args], capture_output=True, text=True,
                          env={**os.environ, **env}, cwd=tmp_path, timeout=60)


def test_env_sh_writes_how_to_reach_the_hub_from_terraform_outputs_and_hides_the_key(tmp_path):
    """env.sh against a stub `terraform` (no AWS): the file other machines source, mode 600."""
    infra = tmp_path / "infra"
    (infra / ".terraform").mkdir(parents=True)
    (infra / "backend.hcl").write_text("")
    stub = tmp_path / "bin" / "terraform"
    stub.parent.mkdir()
    stub.write_text("""#!/usr/bin/env bash
case "$*" in
  *"output -raw api_url") echo "https://protops.example.org" ;;
  *"output -raw api_key") echo "s3cr3t-key" ;;
  *"output -raw registry") echo "123456789012.dkr.ecr.eu-west-1.amazonaws.com" ;;
  *"output -json storage_env") echo '{"STORAGE_TARGET":"s3","STORAGE_S3_BUCKET":"protops-storage-123456789012","STORAGE_S3_REGION":"eu-west-1"}' ;;
  *) echo "unexpected: $*" >&2; exit 1 ;;
esac
""")
    stub.chmod(0o755)
    out = tmp_path / "protops.env"

    result = run_script("env.sh", "aws", env={"PATH": f"{stub.parent}:/usr/bin:/bin", "INFRA": str(infra), "ENV_FILE": str(out)}, tmp_path=tmp_path)

    assert result.returncode == 0, result.stderr
    lines = dict(line.split("=", 1) for line in out.read_text().splitlines() if "=" in line and not line.startswith("#"))
    assert lines == {"PROTOPS_API_URL": "https://protops.example.org", "PROTOPS_API_KEY": "s3cr3t-key",
                     "PROTOPS_REGISTRY": "123456789012.dkr.ecr.eu-west-1.amazonaws.com", "AWS_REGION": "eu-west-1"}
    assert not any(key in lines for key in ("DATABASE_URL", "STORAGE_TARGET", "STORAGE_S3_BUCKET"))   # K8: a laptop holds none
    assert oct(out.stat().st_mode & 0o777) == "0o600"
    assert "s3cr3t" not in result.stderr and "PROTOPS_API_KEY=****" in result.stderr          # the log never shows the key


def test_bootstrap_dry_run_touches_nothing(tmp_path):
    infra = tmp_path / "infra"
    infra.mkdir()
    stubs = tmp_path / "bin"   # CI has neither aws nor terraform: stubs that fail the test if a dry run ever calls them
    stubs.mkdir()
    for tool in ("aws", "terraform"):
        (stubs / tool).write_text(f'#!/usr/bin/env bash\necho "{tool} was called" >&2\nexit 99\n')
        (stubs / tool).chmod(0o755)
    env = {"DRY_RUN": "1", "INFRA": str(infra), "AWS_REGION": "eu-west-1", "YES": "1", "PATH": f"{stubs}:/usr/bin:/bin"}

    bootstrap = run_script("bootstrap.sh", "aws", env=env, tmp_path=tmp_path)
    assert bootstrap.returncode == 0, bootstrap.stderr
    assert "protops-tfstate-<account>-eu-west-1" in bootstrap.stderr and not (infra / "backend.hcl").exists()



@pytest.mark.parametrize("script, args", [("apply.sh", ["aws"]), ("smoke.sh", ["aws", "--env", "protops_aws.env"]), ("destroy.sh", ["aws"]),
                                          ("bootstrap.sh", ["aws"]), ("env.sh", ["aws"])])
def test_every_dry_run_prints_its_plan_and_calls_nothing_in_the_cloud(tmp_path, script, args):
    """DRY_RUN=1 must never reach AWS, Terraform, Docker or the network: stubs record any call."""
    stubs = tmp_path / "bin"
    stubs.mkdir()
    calls = tmp_path / "calls.log"
    for tool in ("aws", "terraform", "docker", "curl", "sky"):
        stub = stubs / tool
        stub.write_text(f'#!/usr/bin/env bash\necho "{tool} $*" >> {calls}\n')
        stub.chmod(0o755)
    infra = tmp_path / "infra"
    infra.mkdir()

    result = run_script(script, *args, env={"DRY_RUN": "1", "YES": "1", "API_DOMAIN": "protops.example.org", "INFRA": str(infra), "PATH": f"{stubs}:/usr/bin:/bin",
                                            "AWS_REGION": "us-east-2", "ENV_FILE": str(tmp_path / "protops.env")}, tmp_path=tmp_path)

    assert result.returncode == 0, result.stderr
    assert "DRY_RUN" in result.stderr
    assert not calls.exists(), f"a dry run called out: {calls.read_text()}"


def _destroy_dry_run(tmp_path, hub_region, **env):
    """destroy.sh against a hub whose state lives in `hub_region` (backend.hcl), with `_dry_run`'s stub aws/terraform on PATH
: without them `need aws terraform` dies on a machine with no terraform, before any region check is reached."""
    infra = tmp_path / "infra"
    infra.mkdir(exist_ok=True)
    (infra / "backend.hcl").write_text(f'bucket = "b"\nregion       = "{hub_region}"\nencrypt = true\n')
    env.setdefault("AWS_REGION", hub_region)          # the hub's own region unless a test says otherwise
    env.setdefault("AWS_DEFAULT_REGION", "")          # _dry_run's us-east-1 must not leak in: nothing is guessed
    return _dry_run("destroy.sh", tmp_path, "aws", **env)


def test_destroy_never_guesses_the_region_even_with_a_backend_hcl(tmp_path):
    """An unset region once meant us-east-1 while the hub lived in us-east-2; now nothing is guessed."""
    result = _destroy_dry_run(tmp_path, "us-east-2", AWS_REGION="")

    assert result.returncode != 0
    assert "which AWS region?" in result.stderr and "--region" in result.stderr


def test_destroy_refuses_an_aws_region_that_is_not_the_hubs(tmp_path):
    result = _destroy_dry_run(tmp_path, "us-east-2", AWS_REGION="us-east-1")

    assert result.returncode != 0
    assert "state lives in us-east-2" in result.stderr and "use --region us-east-2" in result.stderr


def test_destroy_cleans_up_skypilot_through_the_api_host_and_waits_for_its_vms(tmp_path):
    """SkyPilot's state is inside the API container, so the laptop's `sky` sees nothing. Measured on the real hub: `sky down -a`
    skips the jobs controller, `sky down` wants the controller's exact name and a typed 'delete', and tearing the controller down while
    a GPU VM was still being cancelled left that VM running: the GPU VMs must be gone first. Terraform must not destroy the VPC
    while a SkyPilot VM is up."""
    result = _destroy_dry_run(tmp_path, "us-east-2")

    assert result.returncode == 0, result.stderr
    err = result.stderr
    assert "sky jobs cancel -a -y; sky down -a -y" in err and "echo delete | sky down" in err and "sky-jobs-controller-" in err
    assert err.index("sky jobs cancel") < err.index("wait up to 300s for the GPU VMs") < err.index("echo delete | sky down")   # jobs, GPU VMs gone, controller
    script = (REPO / "scripts" / "cloud" / "destroy.sh").read_text()
    assert "pipenv run sky" not in script                                           # the laptop's SkyPilot is no longer asked
    assert script.index('log "no SkyPilot VM left"') < script.index("tf destroy")  # the wait comes before the destroy


def test_the_destroy_filters_tell_the_gpu_vms_from_the_controller_on_describe_instances_output():
    """The controller is torn down only after the GPU VMs are gone, so a filter that matched nothing would let the script
    delete the controller around a live T4. Run the script's own JMESPath on output shaped like `aws ec2 describe-instances`."""
    import jmespath

    expression = re.search(r"^SKY_IS_CONTROLLER='(.+?)'", (REPO / "scripts" / "cloud" / "destroy.sh").read_text(), re.M).group(1)

    def instance(iid, cluster):
        return {"InstanceId": iid, "Tags": [{"Key": "Name", "Value": "x"}] + ([{"Key": "skypilot-cluster-name", "Value": cluster}] if cluster else [])}

    described = {"Reservations": [{"Instances": [instance("i-gpu", "protops-run-15-1191b2-1-3037f0eb"),
                                                 instance("i-ctl", "sky-jobs-controller-3037f0eb-3037f0eb")]},
                                  {"Instances": [instance("i-api", None)]}]}

    def found(test):
        return sorted(i for group in jmespath.search(f"Reservations[].Instances[?{test}].InstanceId", described) for i in group)

    assert found(expression) == ["i-ctl"]
    assert found(f"!{expression}") == ["i-api", "i-gpu"]   # (the real query is also filtered by the skypilot-cluster-name tag key, so i-api never reaches it)


def test_the_api_host_can_register_with_ssm_because_it_has_no_ssh():
    """Run Command (restart_api.sh) and Session Manager need the agent's managed policy on the host role."""
    assert "AmazonSSMManagedInstanceCore" in (INFRA / "iam.tf").read_text()


def test_the_vms_ssh_range_is_a_documented_variable_and_nothing_else_opens_port_22():
    """SkyPilot reaches its VMs by public IP from the API host and from a controller whose IP changes, and AWS ignores
    security-group references for public-IP traffic, so port 22 of the VM group takes a range, `vm_ssh_cidrs` (default open)."""
    net = (INFRA / "networking.tf").read_text()
    assert "for_each          = toset(var.vm_ssh_cidrs)" in net.split('"gpu_vm_ssh_sky"')[1].split("\n}")[0]
    assert 'variable "vm_ssh_cidrs"' in (INFRA / "variables.tf").read_text()
    for path in TF_FILES:   # no other rule hard-codes the world on port 22
        for name, body in re.findall(r'resource "aws_vpc_security_group_ingress_rule" "(\w+)" (\{.*?\n\})\n', path.read_text(), re.S):
            if "0.0.0.0/0" in body:
                assert "from_port         = 22" not in body, name


def test_the_hub_names_the_image_its_rented_vms_run():
    """The API container has no git checkout, so without PROTOPS_IMAGE the VMs were told to pull a bare `protops`."""
    settings = (INFRA / "settings.tf").read_text()
    assert re.search(r'PROTOPS_IMAGE\s*=\s*"\$\{local.account_id\}\.dkr\.ecr\.\$\{var.region\}\.amazonaws\.com/protops:latest"', settings)


def test_destroy_replaces_the_previous_final_snapshot_before_terraform_takes_a_new_one():
    """A second destroy failed with DBSnapshotAlreadyExists (protops-final); the script must clear the old one first."""
    text = (REPO / "scripts" / "cloud" / "destroy.sh").read_text()
    assert text.index("delete-db-snapshot") < text.index("tf destroy")


def _dry_run(script, tmp_path, *args, **env):
    """A DRY_RUN of `script` with silent stub aws/terraform/docker/curl first on PATH, so it runs on a machine with none of them.
    The stubs record nothing: test_every_dry_run_prints_its_plan_and_calls_nothing_in_the_cloud checks that no tool is called."""
    stubs = tmp_path / "bin"
    stubs.mkdir(parents=True, exist_ok=True)
    for tool in ("aws", "terraform", "docker", "curl"):
        (stubs / tool).write_text("#!/usr/bin/env bash\n")
        (stubs / tool).chmod(0o755)
    infra = tmp_path / "infra"
    infra.mkdir(exist_ok=True)
    return run_script(script, *args, env={"DRY_RUN": "1", "YES": "1", "INFRA": str(infra), "PATH": f"{stubs}:/usr/bin:/bin", "AWS_REGION": "",
                                          "AWS_DEFAULT_REGION": "us-east-1", "ENV_FILE": str(tmp_path / "protops.env"), **env}, tmp_path=tmp_path)


@pytest.mark.parametrize("script, args", [("apply.sh", ["aws"]), ("bootstrap.sh", ["aws"]), ("destroy.sh", ["aws"]),
                                          ("allow-my-ip.sh", []), ("host.sh", ["true"])])
def test_no_cloud_script_guesses_the_region(tmp_path, script, args):
    """The user says the region (AWS_REGION or --region); ~/.aws and AWS_DEFAULT_REGION (us-east-1 here) never decide."""
    result = _dry_run(script, tmp_path, *args)

    assert result.returncode != 0
    assert "which AWS region?" in result.stderr and "export AWS_REGION=" in result.stderr and "--region" in result.stderr


def test_the_region_is_the_env_var_or_the_region_flag_and_the_flag_wins(tmp_path):
    def region(result):
        assert result.returncode == 0, result.stderr
        return next(line for line in result.stderr.splitlines() if "[apply]     region " in line).split("region ")[1]

    assert region(_dry_run("apply.sh", tmp_path / "env", "aws", AWS_REGION="eu-west-1")) == "eu-west-1"
    assert region(_dry_run("apply.sh", tmp_path / "flag", "aws", "--region", "us-west-2")) == "us-west-2"
    assert region(_dry_run("apply.sh", tmp_path / "eq", "--region=ap-south-1", "aws")) == "ap-south-1"
    assert region(_dry_run("apply.sh", tmp_path / "both", "aws", "--region", "us-west-2", AWS_REGION="eu-west-1")) == "us-west-2"


def test_a_value_that_is_not_a_region_is_refused(tmp_path):
    result = _dry_run("apply.sh", tmp_path, "aws", "--region", "everywhere")

    assert result.returncode != 0 and "does not look like an AWS region" in result.stderr


def test_the_terraform_region_variable_has_no_default():
    block = re.search(r'variable "region" \{(.*?)\n\}', (INFRA / "variables.tf").read_text(), re.S).group(1)
    assert not re.search(r"^\s*default\s*=", block, re.M)
