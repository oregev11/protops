#!/usr/bin/env bash
# Start / stop / inspect an EC2 instance that serves as the protops lab box (docs/setup.md part B).
#
# Usage:     scripts/lab/ec2_labbox.sh up|sync|status|stop|start|ssh|destroy
# Needs:     aws CLI with credentials, ~/.ssh/id_ed25519(.pub) (imported as the instance key pair), rsync.
# Settings (env, all optional):
#   AWS_REGION     us-east-2         INSTANCE_TYPE  g5.xlarge (1x A10G, ~$1/h on-demand)
#   DISK_GB        200               MY_CIDR        this machine's public IP /32 (ssh + :8000 are open to it only)
#   MAX_HOURS      (unset = never)   the box powers off and TERMINATES after this many hours: a safety net for a throwaway box
#   A non-GPU INSTANCE_TYPE (e.g. t3.large, ~$0.08/h) gives an Ubuntu box with Docker installed on first boot (~2 min).
# Commands:
#   up       create key pair + security group (once), launch the box, then sync the repo onto it
#   sync     copy this working tree to ~/protops on the box (no GitHub login; skips git-ignored files and .git)
#   status   state and public IP        stop / start   pause the box (no compute cost while stopped; disk still billed)
#   ssh      open a shell on the box    destroy        terminate the instance and delete its security group (disk gone)
# Cost:      stop the box when idle. A stopped box keeps its disk (~$16/month for 200 GB gp3) and gets a new public IP.
# Example:   scripts/lab/ec2_labbox.sh up && scripts/lab/ec2_labbox.sh ssh   (re-run `sync` after local edits)
# Throwaway: INSTANCE_TYPE=t3.large MAX_HOURS=3 scripts/lab/ec2_labbox.sh up   (then `destroy`, or let it end itself)
set -euo pipefail
source "$(dirname "$0")/../lib.sh"

export AWS_DEFAULT_REGION="${AWS_REGION:-us-east-2}"
TYPE="${INSTANCE_TYPE:-g5.xlarge}" DISK="${DISK_GB:-200}" NAME="protops-labbox" KEY="protops-labbox"
usage() { awk 'NR > 1 && /^#/ {sub(/^# ?/, ""); print; next} NR > 1 {exit}' "$0"; }

find_id() {  # the live instance named $NAME, if any
  aws ec2 describe-instances --filters "Name=tag:Name,Values=$NAME" \
    "Name=instance-state-name,Values=pending,running,stopping,stopped" \
    --query 'Reservations[].Instances[].InstanceId' --output text
}
ip_of() { aws ec2 describe-instances --instance-ids "$1" --query 'Reservations[].Instances[].PublicIpAddress' --output text; }
need_id() { ID="$(find_id)"; [ -n "$ID" ] || { echo "no $NAME instance; run: $0 up" >&2; exit 1; }; }

cmd_sync() {  # one-way copy of the working tree (tracked + untracked, minus git-ignored) so no GitHub auth is needed on the box
  need_id
  local ip repo
  ip="$(ip_of "$ID")" repo="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
  echo ">> waiting for ssh on $ip" >&2
  until ssh -o StrictHostKeyChecking=accept-new -o ConnectTimeout=5 "ubuntu@$ip" true 2>/dev/null; do sleep 5; done
  echo ">> syncing $repo -> ubuntu@$ip:~/protops" >&2
  git -C "$repo" ls-files -z --cached --others --exclude-standard |
    rsync -az --from0 --files-from=- -e "ssh -o StrictHostKeyChecking=accept-new" "$repo/" "ubuntu@$ip:protops/"
  echo ">> synced: ssh ubuntu@$ip && cd protops" >&2
}

cmd_up() {
  [ -z "$(find_id)" ] || { echo "$NAME already exists ($(find_id)); use status/start" >&2; exit 1; }
  local cidr="${MY_CIDR:-$(curl -s https://checkip.amazonaws.com | tr -d '\n')/32}"
  echo ">> key pair $KEY (from ~/.ssh/id_ed25519.pub)" >&2
  aws ec2 describe-key-pairs --key-names "$KEY" >/dev/null 2>&1 ||
    aws ec2 import-key-pair --key-name "$KEY" --public-key-material fileb://"$HOME/.ssh/id_ed25519.pub" >/dev/null
  echo ">> security group $NAME: ssh + :8000 from $cidr" >&2
  local sg
  sg="$(aws ec2 describe-security-groups --filters "Name=group-name,Values=$NAME" --query 'SecurityGroups[0].GroupId' --output text)"
  if [ "$sg" = "None" ]; then
    sg="$(aws ec2 create-security-group --group-name "$NAME" --description "protops lab box" --query GroupId --output text)"
    for port in 22 8000; do
      aws ec2 authorize-security-group-ingress --group-id "$sg" --protocol tcp --port "$port" --cidr "$cidr" >/dev/null
    done
  fi
  local ami boot='' extra=()   # boot: first-boot script (the GPU AMI already has Docker); extra: extra run-instances flags
  if [[ "$TYPE" =~ ^(g|p) ]]; then
    ami="$(aws ec2 describe-images --owners amazon \
      --filters 'Name=name,Values=Deep Learning Base OSS Nvidia Driver GPU AMI (Ubuntu 22.04)*' \
      --query 'sort_by(Images,&CreationDate)[-1].ImageId' --output text)"
  else
    ami="$(aws ssm get-parameter --name /aws/service/canonical/ubuntu/server/22.04/stable/current/amd64/hvm/ebs-gp2/ami-id \
      --query Parameter.Value --output text)"
    boot='apt-get update -y && apt-get install -y docker.io docker-compose-v2 git sshfs && usermod -aG docker ubuntu'
  fi
  if [ -n "${MAX_HOURS:-}" ]; then
    boot="shutdown -P +$((MAX_HOURS * 60))
$boot"
    extra+=(--instance-initiated-shutdown-behavior terminate)
    echo ">> auto-terminates after ${MAX_HOURS}h" >&2
  fi
  echo ">> launching $TYPE ($ami, ${DISK} GB)" >&2
  ID="$(aws ec2 run-instances --image-id "$ami" --instance-type "$TYPE" --key-name "$KEY" --security-group-ids "$sg" \
    --block-device-mappings "DeviceName=/dev/sda1,Ebs={VolumeSize=$DISK,VolumeType=gp3,DeleteOnTermination=true}" \
    --user-data "#!/bin/bash
$boot" ${extra[@]+"${extra[@]}"} \
    --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=$NAME}]" \
    --query 'Instances[0].InstanceId' --output text)"
  aws ec2 wait instance-running --instance-ids "$ID"
  echo ">> up: $ID  ssh ubuntu@$(ip_of "$ID")" >&2
  cmd_sync
  echo ">> next: docs/setup.md B.1 (skip its git clone: the repo is already in ~/protops)" >&2
}

case "${1:-}" in
  up) cmd_up ;;
  sync) cmd_sync ;;
  status) need_id; aws ec2 describe-instances --instance-ids "$ID" \
            --query 'Reservations[].Instances[].[InstanceId,InstanceType,State.Name,PublicIpAddress]' --output text ;;
  stop) need_id; aws ec2 stop-instances --instance-ids "$ID" >/dev/null; echo ">> stopping $ID" >&2 ;;
  start) need_id; aws ec2 start-instances --instance-ids "$ID" >/dev/null
         aws ec2 wait instance-running --instance-ids "$ID"; echo ">> up: ssh ubuntu@$(ip_of "$ID")" >&2 ;;
  ssh) need_id; exec ssh -o StrictHostKeyChecking=accept-new "ubuntu@$(ip_of "$ID")" ;;
  destroy) need_id; aws ec2 terminate-instances --instance-ids "$ID" >/dev/null
           aws ec2 wait instance-terminated --instance-ids "$ID"
           aws ec2 delete-security-group --group-name "$NAME"; echo ">> destroyed $ID" >&2 ;;
  *) usage; exit 2 ;;
esac
