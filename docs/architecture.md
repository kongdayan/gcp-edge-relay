# 架构与权限

```mermaid
flowchart LR
  User[手机或电脑] -->|Tailscale| Panel[Akamai 私有面板 :8899]
  Panel -->|SA：五项 Compute 权限| VM[台湾 edge-tw / e2-small]
  Panel -->|受限 SSH：activate / deactivate / status| Router[OpenWrt / sing-box]
  Router <-->|Hysteria2 或 Reality| VM
  Router -->|回退| AK[Akamai 原始代理]
  VM -->|独立只读统计 SSH| Panel
  Panel --> DB[(本地 SQLite / WAL)]
  Panel --> Lease[运行期限和滚动采样]
  Panel --> Bark[Bark 到期提醒]
```

流量：LAN → OpenWrt → 所选代理；控制：面板 → Compute API / 路由器；统计：面板主动 SSH 拉取 VM，只读输出一个 JSON。面板只监听渲染后的 Tailnet 地址，Host、Origin、CSRF 及来源地址校验保留；不监听通配公网地址。

`vm-ctrl` 只绑定项目自定义角色，只有：

```
compute.instances.get
compute.instances.list
compute.instances.start
compute.instances.stop
compute.zoneOperations.get
```

不增加 Monitoring、Storage、IAM 管理权限。VM 无挂载运行时 SA。面板运行凭证固定在 `/etc/gcp-ctrl/sa-key.json`（root:root 600），仓库不提供 SA JSON 样本或真实副本。

路由 SSH 私钥 `/etc/gcp-ctrl/openwrt_sync_ed25519` 与统计私钥 `/etc/gcp-ctrl/edge_stats_ed25519` 分离，均为 root:root 600，服务读取专用 known_hosts 并启用 StrictHostKeyChecking。

路由公钥强制 `/etc/sing-box/gcp-edge-sync.sh`，禁用端口/X11/agent 转发、PTY；不执行 SSH 原始命令，只解析三个固定动作。合法 IP、配置与 nft 检查完成后才应用；自检失败恢复原基准。

统计公钥绑定独立 Linux `edge-stats` 账号，强制 `/usr/local/sbin/gcp-edge-stats.sh`。固定、无参数 sudo 只允许读取实现，不提供通用 shell/root SSH。helper 使用隔离 Python、SQLite mode=ro、query_only 及只读文件操作。

Hysteria2：UDP 11443、Salamander、30000–40000 跳跃；流窗口 8 MiB、连接窗口 16 MiB。Reality：TCP 443、Vision、TFO，握手目标 www.microsoft.com。密码及认证标识部署时生成，只进入受保护文件。

## 运行时间与流量保护

面板由 Python 的 `ThreadingHTTPServer` 提供页面和 API。后台线程约每 30 秒巡检一次，直接调用 Compute API、受限 SSH 通道和 Bark HTTPS 接口。关闭浏览器不会中断巡检。

| 条件 | 执行位置 | 行为 |
| --- | --- | --- |
| 近 30 分钟收发低于 50 MB | 面板 | 提前执行安全关机 |
| 距离期限不足或等于 10 分钟 | 面板 | 首次进入提醒窗口时推送 Bark，续期后按新期限提醒 |
| 到达 4 小时默认期限或续期后的期限 | 面板 | 即使没有流量样本也会尝试安全关机 |
| 近 30 分钟收发低于 2 MB，或月出站达到 180 GiB | VM | 独立执行关机，面板检测停机后恢复路由 |

面板发起的正常关机先采集统计，再恢复和验证原始出口，最后请求关机。自动关机在回退前后核对开机时间，防止旧期限误关新会话。触发条件、重试与状态文件见[运维手册](operations.md#面板自动关机)。

VM 上的 Guard 使用持久化 vnstat 与内核计数；额外 nft 字节配额在采样间隔之间阻断超额 TX，随后请求 poweroff。以 UTC 月份计量，关机重开不清零。空闲条件为 uptime >30 min 且完整 30 min RX+TX <2,000,000 字节。
