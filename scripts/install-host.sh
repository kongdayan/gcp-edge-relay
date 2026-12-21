#!/bin/sh
set -eu
umask 077
kind=$1;stage=$2
case "$kind" in
 panel)
  for name in sa-key.json proxy-meta.json openwrt_sync_ed25519 openwrt_known_hosts edge_stats_ed25519 edge_stats_known_hosts; do
   test -s "/etc/gcp-ctrl/$name" || { echo 'Install protected credential files and pinned host keys first'; exit 1; }
  done
  command -v python3 >/dev/null
  python3 -c 'import sqlite3,google.auth,requests'
  install -d -m 700 /etc/gcp-ctrl/panel-update-backup /var/lib/gcp-panel
  for name in server.py index.html stats_store.py protection.py; do test ! -f "/opt/gcp-panel/$name" || cp -p "/opt/gcp-panel/$name" /etc/gcp-ctrl/panel-update-backup/; done
  install -d -m 755 /opt/gcp-panel
  install -m 644 "$stage/server.py" "$stage/index.html" "$stage/stats_store.py" "$stage/protection.py" /opt/gcp-panel/
  install -m 644 "$stage/gcp-panel.service.example" /etc/systemd/system/gcp-panel.service
  python3 -m py_compile /opt/gcp-panel/server.py /opt/gcp-panel/stats_store.py /opt/gcp-panel/protection.py
  systemctl daemon-reload;systemctl enable --now gcp-panel;systemctl restart gcp-panel
  ;;
 openwrt)
  command -v ucode >/dev/null;command -v flock >/dev/null;command -v setsid >/dev/null
  baseline=$(sed -n 's|^BASE=||p' "$stage/gcp-edge-sync.sh")
  case "$baseline" in /etc/sing-box/baseline-*) ;; *) exit 1;; esac
  if [ ! -e "$baseline" ]; then mkdir -m 700 "$baseline";cp -p /etc/sing-box/config.json /etc/sing-box/tproxy.nft "$baseline/";fi
  cp "$stage/rollback-gcp-sync.sh.example" /etc/sing-box/rollback-gcp-sync-20261209.sh
  cp "$stage/deploy-guard.sh.example" /etc/sing-box/gcp-sync-deploy-guard.sh
  chmod 700 /etc/sing-box/rollback-gcp-sync-20261209.sh /etc/sing-box/gcp-sync-deploy-guard.sh
  read up rest </proc/uptime;echo $(( ${up%%.*} + 180 )) >/tmp/gcp-sync-deploy.deadline
  setsid /etc/sing-box/gcp-sync-deploy-guard.sh </dev/null >/tmp/gcp-sync-deploy-guard.log 2>&1 & echo $! >/tmp/gcp-sync-deploy-guard.pid
  cp "$stage/gcp-edge-sync.sh" /etc/sing-box/gcp-edge-sync.sh.new;chmod 700 /etc/sing-box/gcp-edge-sync.sh.new
  sh -n /etc/sing-box/gcp-edge-sync.sh.new
  cp "$stage/gcp-edge-json.uc" /etc/sing-box/gcp-edge-json.uc
  chmod 600 /etc/sing-box/gcp-edge-json.uc
  mv /etc/sing-box/gcp-edge-sync.sh.new /etc/sing-box/gcp-edge-sync.sh
  echo '180-second guard armed; validate restricted keys and both routing directions before disarming'
  ;;
 gcp-vm)
  install -m 755 "$stage/gcp-guard.py" /usr/local/sbin/gcp-guard
  bash "$stage/install-vm.sh"
  install -m 755 "$stage/gcp-edge-stats.sh" /usr/local/sbin/gcp-edge-stats.sh
  install -m 755 "$stage/gcp-edge-stats-readonly" /usr/local/lib/gcp-edge-stats-readonly
  echo 'VM installed; securely transfer runtime metadata, install the restricted stats account, then stop the VM'
  ;;
 *) exit 2;;
esac
