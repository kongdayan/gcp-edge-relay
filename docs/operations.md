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

## 一键回退

```sh
# OpenWrt：原始代理恢复并验证
ssh '<OPENWRT_ADMIN_SSH_ALIAS>' /etc/sing-box/rollback-gcp-sync-20261209.sh
# 确认 Akamai 出口以后再关云主机
gcloud compute instances stop '<INSTANCE_NAME>' --zone='<ZONE>' --project='<PROJECT_ID>'
```

面板回退：恢复主机上的升级前 server.py/index.html/unit，保留 SQLite 与受保护凭证，daemon-reload + restart。新 VM 安装器会生成新认证材料，禁止当作日常修复脚本使用。

Akamai P0 回退仅在已核实本机备份存在且获准时执行 `/root/backups/p0-opt-20261209/rollback.sh`。它不等同于 holiday 证书恢复；证书应在主机本地检查有效期与私钥匹配，不复制到笔记/仓库。
