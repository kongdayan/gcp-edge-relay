#!/bin/bash
set -euo pipefail
umask 077
if [ -e /etc/hysteria/config.json ] || [ -e /etc/sing-box/config.json ]; then
 echo "Existing proxy configuration found; use the documented migration procedure." >&2
 exit 1
fi
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq curl ca-certificates openssl nftables vnstat python3
curl --fail --location --silent --show-error --retry 3 https://github.com/HyNetworks/hysteria/releases/download/app/v2.14.0/hysteria-linux-amd64 -o /tmp/hysteria
echo 'fc25edff9948708cb00a4ff01f3bccde677660aca050133bb1ad46c6860362d2  /tmp/hysteria' | sha256sum -c -
install -m 755 /tmp/hysteria /usr/local/bin/hysteria
rm /tmp/hysteria
curl --fail --location --silent --show-error --retry 3 https://github.com/SagerNet/sing-box/releases/download/v1.14.8/sing-box_1.14.8_linux_amd64.deb -o /tmp/sing-box.deb
echo 'f535e965da1d2a64a76eac82b1a54f1c16b4ce4ca737e9c87c6416779cc5974c  /tmp/sing-box.deb' | sha256sum -c -
dpkg -i /tmp/sing-box.deb
rm /tmp/sing-box.deb
install -d -m 700 /etc/hysteria /etc/sing-box /var/lib/gcp-guard
cat >/etc/sysctl.d/90-gcp-relay.conf <<'EOF'
net.core.default_qdisc=fq
net.ipv4.tcp_congestion_control=bbr
net.ipv4.tcp_slow_start_after_idle=0
net.ipv4.tcp_fastopen=3
net.ipv4.tcp_mtu_probing=1
net.core.rmem_max=16777216
net.core.wmem_max=16777216
net.core.netdev_max_backlog=4096
EOF
modprobe tcp_bbr
sysctl --system >/dev/null
openssl req -x509 -newkey rsa:2048 -sha256 -days 3650 -nodes -keyout /etc/hysteria/server.key -out /etc/hysteria/server.crt -subj /CN=bing.com -addext subjectAltName=DNS:bing.com 2>/dev/null
python3 - <<'PY'
import hashlib,json,pathlib,secrets,ssl,subprocess,uuid
hy=secrets.token_urlsafe(36); obfs=secrets.token_urlsafe(36)
pair=subprocess.check_output(['sing-box','generate','reality-keypair'],text=True)
keys=dict(line.split(': ',1) for line in pair.strip().splitlines())
uid=str(uuid.uuid4()); sid=secrets.token_hex(4)
hc={'listen':':11443','tls':{'cert':'/etc/hysteria/server.crt','key':'/etc/hysteria/server.key'},'obfs':{'type':'salamander','salamander':{'password':obfs}},'auth':{'type':'password','password':hy},'quic':{'initStreamReceiveWindow':8388608,'maxStreamReceiveWindow':8388608,'initConnReceiveWindow':16777216,'maxConnReceiveWindow':16777216},'masquerade':{'type':'proxy','proxy':{'url':'https://www.bing.com','rewriteHost':True}}}
sc={'log':{'level':'warn','timestamp':True},'inbounds':[{'type':'vless','tag':'reality','listen':'0.0.0.0','listen_port':443,'tcp_fast_open':True,'users':[{'uuid':uid,'flow':'xtls-rprx-vision'}],'tls':{'enabled':True,'server_name':'www.microsoft.com','reality':{'enabled':True,'handshake':{'server':'www.microsoft.com','server_port':443},'private_key':keys['PrivateKey'],'short_id':[sid]}}}],'outbounds':[{'type':'direct','tag':'direct'}]}
for path,data in [('/etc/hysteria/config.json',hc),('/etc/sing-box/config.json',sc)]:
 pathlib.Path(path).write_text(json.dumps(data,indent=2)); pathlib.Path(path).chmod(0o600)
pem=pathlib.Path('/etc/hysteria/server.crt').read_text()
meta={'project':'__PROJECT_ID__','instance':'__INSTANCE_NAME__','zone':'__ZONE__','hysteria2':{'password':hy,'obfs_password':obfs,'sni':'bing.com','port':11443,'ports':'30000-40000','pinSHA256':hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest(),'certificate_pem':pem},'vless':{'uuid':uid,'public_key':keys['PublicKey'],'short_id':sid,'server_name':'www.microsoft.com','port':443,'flow':'xtls-rprx-vision'}}
pathlib.Path('/run/gcp-proxy-meta.json').write_text(json.dumps(meta,indent=2)); pathlib.Path('/run/gcp-proxy-meta.json').chmod(0o600)
PY
cat >/etc/nftables.conf <<'EOF'
#!/usr/sbin/nft -f
flush ruleset
table inet hysteria_hop {
 chain prerouting {
  type nat hook prerouting priority dstnat; policy accept;
  udp dport 30000-40000 counter redirect to :11443
 }
}
EOF
chmod 600 /etc/nftables.conf
systemctl enable --now nftables
cat >/etc/systemd/system/hysteria-server.service <<'EOF'
[Unit]
Description=Hysteria 2 relay
After=network-online.target nftables.service
Wants=network-online.target
[Service]
ExecStart=/usr/local/bin/hysteria server -c /etc/hysteria/config.json
Restart=on-failure
RestartSec=3
LimitNOFILE=1048576
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
[Install]
WantedBy=multi-user.target
EOF
cat >/etc/systemd/system/gcp-guard.service <<'EOF'
[Unit]
Description=GCP relay monthly traffic and idle shutdown guard
After=network-online.target vnstat.service nftables.service
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/gcp-guard
UMask=0077
EOF
cat >/etc/systemd/system/gcp-guard.timer <<'EOF'
[Unit]
Description=Five-minute monthly traffic and idle check
[Timer]
OnBootSec=1min
OnUnitActiveSec=5min
AccuracySec=1s
[Install]
WantedBy=timers.target
EOF
cat >/etc/systemd/system/gcp-guard-fast.timer <<'EOF'
[Unit]
Description=Additional 15-second traffic safety sampling
[Timer]
OnBootSec=20s
OnUnitActiveSec=15s
AccuracySec=1s
Unit=gcp-guard.service
[Install]
WantedBy=timers.target
EOF
# Force the kernel egress quota to be rebuilt before proxy listeners on every boot.
cat >/etc/systemd/system/gcp-guard-init.service <<'EOF'
[Unit]
Description=Initialize monthly egress quota
After=nftables.service vnstat.service network-online.target
Wants=network-online.target
Before=hysteria-server.service sing-box.service
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/gcp-guard
RemainAfterExit=yes
[Install]
WantedBy=multi-user.target
EOF
install -d /etc/systemd/system/sing-box.service.d /etc/systemd/system/hysteria-server.service.d
for svc in sing-box hysteria-server; do
cat >/etc/systemd/system/$svc.service.d/guard.conf <<'EOF'
[Unit]
Requires=gcp-guard-init.service
After=gcp-guard-init.service
EOF
done
chown root:sing-box /etc/sing-box /etc/sing-box/config.json
chmod 750 /etc/sing-box
chmod 640 /etc/sing-box/config.json
cat >/etc/systemd/system/sing-box.service.d/hardening.conf <<'EOF'
[Service]
CapabilityBoundingSet=
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
AmbientCapabilities=
AmbientCapabilities=CAP_NET_BIND_SERVICE
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
EOF
# vnstat keeps its database on the persistent boot disk; UTC calendar months.
sed -i 's/^UpdateInterval .*/UpdateInterval 10/;s/^PollInterval .*/PollInterval 5/;s/^SaveInterval .*/SaveInterval 1/' /etc/vnstat.conf
timedatectl set-timezone UTC
touch /var/log/gcp-guard.log
chmod 600 /var/log/gcp-guard.log
cat >/etc/logrotate.d/gcp-guard <<'EOF'
/var/log/gcp-guard.log {
 monthly
 rotate 6
 compress
 missingok
 notifempty
 create 0600 root root
}
EOF
sing-box check -c /etc/sing-box/config.json
systemctl daemon-reload
systemctl enable --now vnstat
systemctl restart vnstat
systemctl enable --now gcp-guard-init.service gcp-guard.timer gcp-guard-fast.timer hysteria-server sing-box
systemctl is-active hysteria-server sing-box vnstat nftables gcp-guard-init
ss -lnut | grep -E ':443 |:11443 '
/usr/local/sbin/gcp-guard --check
echo VM_INSTALL_COMPLETE
