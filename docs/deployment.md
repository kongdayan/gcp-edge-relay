# 部署与复用

先读安全模型。不要在终端开启 set -x，不要粘贴真实配置、密钥或个人结算资料到 Issue、聊天、笔记或 Git。以下占位符必须只在私有本地输入或目标主机填写。

## 1. 独立 GCP 项目与最小权限

使用已授权 gcloud 用户，只对新独立项目操作。将 `<PROJECT_ID>`、`<BILLING_ACCOUNT_ID>`、`<ADMIN_SSH_METADATA_FILE>` 换成受保护输入；不把变量值写到仓库。

```sh
umask 077
PROJECT_ID='<PROJECT_ID>'
BILLING_ACCOUNT_ID='<BILLING_ACCOUNT_ID>'
ZONE='asia-east1-b'
INSTANCE_NAME='<INSTANCE_NAME>'
REGION=${ZONE%-*}
gcloud projects create "$PROJECT_ID" --quiet
gcloud billing projects link "$PROJECT_ID" --billing-account="$BILLING_ACCOUNT_ID" --format='value(billingEnabled)'
gcloud services enable compute.googleapis.com iam.googleapis.com --project="$PROJECT_ID"
gcloud iam roles create vmPowerController --project="$PROJECT_ID" --stage=GA --title='VM power controller' --permissions=compute.instances.get,compute.instances.list,compute.instances.start,compute.instances.stop,compute.zoneOperations.get
gcloud iam service-accounts create vm-ctrl --project="$PROJECT_ID"
gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:vm-ctrl@$PROJECT_ID.iam.gserviceaccount.com" --role="projects/$PROJECT_ID/roles/vmPowerController" --condition=None --quiet >/dev/null
gcloud compute networks create edge-relay --subnet-mode=custom --project="$PROJECT_ID"
gcloud compute networks subnets create edge-tw --network=edge-relay --region="$REGION" --range='<SUBNET_CIDR>' --project="$PROJECT_ID"
gcloud compute firewall-rules create edge-relay-ingress --network=edge-relay --direction=INGRESS --allow=icmp,tcp:22,tcp:443,udp:11443,udp:30000-40000 --source-ranges=0.0.0.0/0 --target-tags=edge-relay --project="$PROJECT_ID"
gcloud compute instances create "$INSTANCE_NAME" --zone="$ZONE" --project="$PROJECT_ID" --machine-type=e2-small --subnet=edge-tw --network-tier=STANDARD --boot-disk-size=10GB --boot-disk-type=pd-standard --image-family=debian-12 --image-project=debian-cloud --no-service-account --no-scopes --tags=edge-relay --metadata=block-project-ssh-keys=true,enable-oslogin=false --metadata-from-file='ssh-keys=<ADMIN_SSH_METADATA_FILE>'
```

不得加 `--address` 或创建静态 IP；审计新项目自动生成的默认 Compute SA 是否获得不必要 Editor，VM 不挂载它。运行 SA 的密钥用 700 临时目录、600 文件生成，安全传输到面板 `/etc/gcp-ctrl/sa-key.json` 后删除本机副本；不展示内容。VM 启动和地域测试会产生费用，阶段结束停止并检查 inventory。

## 2. 私有渲染与新 VM

复制 `examples/deploy.example.json` 到 ignored `local/deploy.json`，填入部署地址和身份参数。文件 600，目录 700。模板不会包含凭证。

```sh
python3 scripts/render.py --settings local/deploy.json --output build/private
bash scripts/deploy.sh --dry-run gcp-vm build/private '<VM_ADMIN_SSH_ALIAS>'
bash scripts/deploy.sh --apply gcp-vm build/private '<VM_ADMIN_SSH_ALIAS>'
```

安装器下载固定官方 release 并校验 SHA-256，生成独立随机认证值、Reality 密钥、十年自签证书和 `/run/gcp-proxy-meta.json`（600）。只允许新专用 VM；已有 config.json 会中止以避免旋转线上凭证。Debian 12 基线与新版 nft `destroy` 的兼容性需要在目标机检查；独立 hop 示例不是可随意叠加的整套防火墙替代品。

通过 SSH 管道将 VM 的受保护元数据传到面板 `/etc/gcp-ctrl/proxy-meta.json`，不写本机磁盘、不打印内容；传输完成清理 VM `/run` 临时元数据。不要执行 `cat` 到可见终端。

## 3. 两条强制命令 SSH

在面板的 700 `/etc/gcp-ctrl/` 下分别生成 `openwrt_sync_ed25519` 与 `edge_stats_ed25519`，私钥 root:root 600，不复用管理员密钥。固定路由器/VM 已核验主机公钥到独立 known_hosts，禁止关闭 host-key 校验。

OpenWrt 的专用公钥行仅使用占位符示意，真实公钥经管道安装，不留在文档：

```text
command="/etc/sing-box/gcp-edge-sync.sh",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty <OPENWRT_SYNC_PUBLIC_KEY>
```

VM 使用独立系统账号，保持 root SSH 禁止：

```sh
useradd --system --home-dir /var/lib/edge-stats --shell /bin/sh --no-create-home edge-stats
install -d -o root -g root -m 755 /var/lib/edge-stats /var/lib/edge-stats/.ssh
# 用安全管道写下面的受限公钥行，authorized_keys root:root 644，不可由账号修改。
```

```text
command="/usr/local/sbin/gcp-edge-stats.sh",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty,no-user-rc <EDGE_STATS_PUBLIC_KEY>
```

`/etc/sudoers.d/gcp-edge-stats`（440，先用 visudo -cf 校验）：

```sudoers
edge-stats ALL=(root) NOPASSWD: /usr/local/lib/gcp-edge-stats-readonly ""
```

不要给通用 sudo 或 shell。检查专用 SSH 可执行 `stats`、拒绝 `uname` 等其他原始命令，再停止安装阶段 VM。

## 4. OpenWrt：先备份与守护，再安装元数据

确认 ucode/fs、flock、setsid、curl、nft 和现有 sing-box 可用；原配置必须已能从本地 mixed 入站通过 Akamai 出站。

```sh
bash scripts/deploy.sh --dry-run openwrt build/private '<OPENWRT_ADMIN_SSH_ALIAS>'
bash scripts/deploy.sh --apply openwrt build/private '<OPENWRT_ADMIN_SSH_ALIAS>'
```

安装器保留原权限建立不覆盖的 baseline，安装手动回滚并启动 180 秒租约，之后才更新同步程序。接着在租约内通过安全管道安装 `/etc/sing-box/.gcp-edge-meta.json`（600）与受限公钥。需要更多验收时间时，显式续期；不要用无限自动续期掩盖失联。

```sh
# 在路由器管理 shell：有实际验证进展时续期
read up rest </proc/uptime
echo $(( ${up%%.*} + 180 )) >/tmp/gcp-sync-deploy.deadline
```

180 秒不续期即恢复原基准。`sing-box check` 和 `nft -c` 成功前不能替换线上配置；配置失败不应改线上文件，自检失败要验证回退是否成功。

## 5. 面板一键安装

面板先安装 Python3、sqlite3 标准库、google-auth、requests；准备上述 6 个受保护文件及元数据，确认 SSH 通道实际可用。面板主机需单独准备 root 专用的 /etc/bark.conf（600），以单行赋值设置 BARK_SERVER（HTTPS 地址）、BARK_KEY 和可选的 BARK_GROUP。不要把配置写入仓库或部署包。

```sh
bash scripts/deploy.sh --dry-run panel build/private '<PANEL_SSH_ALIAS>'
bash scripts/deploy.sh --apply panel build/private '<PANEL_SSH_ALIAS>'
```

只监听渲染后的 Tailnet 地址；`/api/stats` 本地响应，VM 关闭也可查。服务数据目录 700、DB 600，不把数据库放到仓库或云存储。

## 6. 完整验收与解除部署守护

从网页/API Start，等待 VM、代理、OpenWrt 都完成；检查 2080 出口与 VM IP 一致、gstatic 204、nft 跳跃命中。产生约 256 KiB 流量，等待后台统计，检查 DB/API 非零会话、IP、月累计；重启面板确认计数不重复。Stop 必须先采样、恢复 Akamai，等 VM TERMINATED 后关闭会话；再次验证原出口和离线统计。

还应测试受限 SSH 拒绝任意命令、预检失败不改线上；用非面板停止验证 watchdog 回退。全部通过后才在路由器解除租约：删除 `/tmp/gcp-sync-deploy.deadline`，核对守护 PID 的命令后停止守护，保留手动回滚脚本。不要在本步骤之前解除保护。

最后核验唯一 VM 为 TERMINATED、无公网临时 IP、单块 10GB 标准盘、零静态 IP、零额外测试资源；记录非凭证结果，不保存完整 API/HTTP 回包。
