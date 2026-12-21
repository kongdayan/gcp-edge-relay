# Agent 运维与排障

先确认当前资产身份、基准时间、SSH host key、VM 状态；不要把旧 IP 或旧测速当实时状态。只做已授权操作，不因文档存在就重跑安装器或覆盖受保护文件。

## 路径与服务

| 主机 | 入口 |
|---|---|
| 面板 | /opt/gcp-panel/server.py、index.html、stats_store.py；gcp-panel.service |
| 本地数据 | /var/lib/gcp-panel/stats.db；三张表；不要删除 DB 回退代码 |
| 云控制身份 | /etc/gcp-ctrl/sa-key.json；只写路径，不查看/打印内容 |
| VM 代理 | /etc/hysteria/config.json；/etc/sing-box/config.json；hysteria-server、sing-box |
| VM 保护 | /usr/local/sbin/gcp-guard；/var/lib/gcp-guard/state.json；/var/log/gcp-guard.log；gcp-guard-init.service、gcp-guard.timer、gcp-guard-fast.timer |
| VM 统计 | /usr/local/sbin/gcp-edge-stats.sh；/usr/local/lib/gcp-edge-stats-readonly；vnstat |
| 路由 | /etc/sing-box/gcp-edge-sync.sh；gcp-edge-json.uc；baseline 原始目录；rollback-gcp-sync-20261209.sh |

## 常用检查

```sh
ssh '<PANEL_SSH_ALIAS>' 'systemctl is-active gcp-panel; ss -lnt sport = :8899'
ssh '<OPENWRT_ADMIN_SSH_ALIAS>' '/etc/sing-box/gcp-edge-sync.sh status'
gcloud compute instances list --project='<PROJECT_ID>'
gcloud compute addresses list --project='<PROJECT_ID>'
gcloud compute disks list --project='<PROJECT_ID>'
```

不要打印完整代理配置或受保护 JSON。必要字段用解析器白名单提取。日志先按 service 和时间过滤；不把原始日志上传到仓库。

## 故障收敛顺序

1. 家庭断网：先用独立 Tailscale SSH 读 status；检查 selector、sing-box 进程、本地 API、原始出口。应急按钮或手动 rollback 恢复 Akamai；确认出口之后才停 GCP。
2. GCP RUNNING 但无法切换：GCE RUNNING 早于 guest 代理就绪；检查 TCP 443、SSH host key、guest 服务、端口跳跃、证书和认证文件权限。不要把等待期当作立即可用。
3. API 403：Host、Origin、CSRF 与来源必须匹配；刷新页面。不能放宽公网监听或删除认证检查。
4. SSH 失败：先检查固定 known_hosts、目标 IP 与实例身份，再检查受限公钥、账号权限、sudoers 固定 helper。禁止 StrictHostKeyChecking=no；不要通过增加 GCP IAM 绕过 guest 统计问题。
5. 统计停更：查看采集错误/最后成功时点；确认 VM 正在运行；只读 stats 返回 JSON；vnstat 数据库与 guard 存在；服务有 StateDirectory 写权限；SQLite integrity/WAL；不清空库“修复”计数。
6. 非面板关机：等待一个巡检周期与回退操作；检查未关闭会话是否标 watchdog_detected。不能承诺 TCP/QUIC 旧连接保持。

## 面板自动关机

- 面板从 Compute 的 lastStartTimestamp 计算 4 小时期限。续期按钮每次将原期限推迟 1 小时。请求带原期限，重复请求、过期或已停机时拒绝续期。启动和续期都不会清空同一次开机的流量窗口。
- 每次巡检从同一次 guest 启动的累计 RX + TX 计算差值。选择最接近且至少相隔 1800 秒的旧样本，最多相隔 1920 秒。低于 50,000,000 字节就提前关机。采样缺失时跳过空闲判断，到期判断不依赖 SSH 采样。
- 到期前 10 分钟内首次巡检发送 Bark，失败后约每分钟重试。续期后按新期限重新提醒。空闲提前关机不等到期提醒。设备显示取决于推送服务和手机设置。
- 面板将期限、已发提醒和最近样本原子写入 /var/lib/gcp-panel/protection.json（600）。读取 /api/status 的 protection 即可检查当前期限与参数。journalctl -u gcp-panel 中 auto_idle 和 auto_deadline 区分两种触发原因，统计表均归为 panel_stop。
- 自动关机沿用手动关机的路由验证。回退失败时阻止关机并告警，后续巡检重新判断。面板、Compute API 和路由器需要在线，巡检与安全回退会有延时。VM 上原有 2 MB 空闲关机与月 TX 180 GiB 熔断继续独立工作。

### 如何核对保护状态

在面板上查看北京时间显示的到期时间、剩余时间、最近收发流量和提醒状态。空闲提前关机不触发到期预告。切回原始出口后，仍需确认 VM 的状态已经变成 `TERMINATED`。

| 接口 | 用途 |
| --- | --- |
| `GET /api/status` | 查看主机与 `protection`。离线时 `until` 为空，策略参数仍可见 |
| `GET /api/stats` | 查看本地流量、会话和最近一次成功采样 |
| `GET /api/router` | 查看路由巡检结果、操作阶段与错误 |
| `POST /api/action` | 支持 `start`、`stop`、`fallback` 和 `renew`。续期需带当前 `until`，并通过原有的来源和 CSRF 校验 |

若续期返回 HTTP 409，先刷新状态并确认最新期限，避免重复加时。若出现 `auto_stop_failed`，检查路由与云端状态。面板会限频发送故障提醒，间隔至少 15 分钟。Bark 提醒发送失败不会推迟到期关机。

## 一键回退

```sh
# OpenWrt：原始代理恢复并验证
ssh '<OPENWRT_ADMIN_SSH_ALIAS>' /etc/sing-box/rollback-gcp-sync-20261209.sh
# 确认 Akamai 出口以后再关云主机
gcloud compute instances stop '<INSTANCE_NAME>' --zone='<ZONE>' --project='<PROJECT_ID>'
```

面板回退时恢复同一版本的 `server.py`、`index.html`、`stats_store.py` 和该版本依赖的 `protection.py`。保留 SQLite、运行期限文件和受保护凭证。若服务单元也有变化，恢复后执行 daemon-reload，再重启服务。新 VM 安装器会生成新认证材料，禁止当作日常修复脚本使用。

Akamai P0 回退仅在已核实本机备份存在且获准时执行 `/root/backups/p0-opt-20261209/rollback.sh`。它不等同于 holiday 证书恢复；证书应在主机本地检查有效期与私钥匹配，不复制到笔记/仓库。
