#!/bin/bash
# One-command installation onto prepared hosts. Default is a safe preview.
set -euo pipefail
umask 077
mode=${1:-};target=${2:-};bundle=${3:-};host=${4:-}
case "$mode" in --dry-run|--apply) ;; *) echo 'Usage: deploy.sh --dry-run|--apply panel|openwrt|gcp-vm PRIVATE_BUNDLE SSH_ALIAS'; exit 2;; esac
case "$target" in panel|openwrt|gcp-vm) ;; *) exit 2;; esac
test -d "$bundle/$target"
case "$host" in ''|*[!a-zA-Z0-9_.-]*) echo 'Use a configured SSH alias, not a command or URL'; exit 2;; esac
if [ "$mode" = --dry-run ]; then echo "Prepared $target installer; apply requires explicit --apply and protected host prerequisites"; exit 0; fi
root=$(cd "$(dirname "$0")/.." && pwd)
remote_dir=$(ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o RemoteCommand=none -T "$host" 'umask 077; mktemp -d /tmp/gcp-relay-install.XXXXXX')
case "$remote_dir" in /tmp/gcp-relay-install.*) ;; *) echo 'Unexpected remote staging path'; exit 1;; esac
case "$remote_dir" in *[!a-zA-Z0-9/_.-]*) echo 'Invalid remote staging path'; exit 1;; esac
trap 'ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o RemoteCommand=none -T "$host" "rm -rf $remote_dir" >/dev/null 2>&1 || true' EXIT
scp -O -o BatchMode=yes -o StrictHostKeyChecking=yes -r "$bundle/$target" "$root/scripts/install-host.sh" "$host:$remote_dir/"
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o RemoteCommand=none -T "$host" "sudo sh $remote_dir/install-host.sh $target $remote_dir/$target"
