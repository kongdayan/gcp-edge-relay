# GCP Edge Relay

可复用的按需 GCP 台湾代理、Tailscale 私有控制面板、OpenWrt 自动切换与本地 SQLite 流量统计。

[源码仓库](https://github.com/kongdayan/gcp-edge-relay) 提供脱敏模板。部署时在受保护的目录中替换占位符，凭证只保存在目标主机。

## 行为

- Start：启动 VM → 等待 RUNNING 与 TCP 443 → 记录统计会话 → OpenWrt 切到 Hysteria2 → 验证出口和 204。
- Stop：最终采样 → OpenWrt 恢复原始 Akamai 并验证出口 → 停止 VM → 确认停机后关闭会话。
- Watchdog：约每 30 秒采样；发现非面板停机则关闭会话并回退；动态 IP 改变则更新端点或安全回退。
- 面板自动关机：开机 4 小时到期，提前 10 分钟通过 Bark 提醒，每次手动续期增加 1 小时。滚动 30 分钟 RX + TX 小于 50 MB 时提前关机。详见 [保护规则](docs/operations.md#面板自动关机)。
- Statistics：WAL + 线程锁的本地 SQLite；关机后 `/api/stats` 直接返回历史。网页不返回代理认证凭证。
- VM 独立保护：每月出站 180 GiB 内核配额与关机，30 分钟收发低于 2 MB 时自动关机。面板不可用时，VM 仍能执行这两项检查。

## 目录

```text
panel/       Python 后端、前端、SQLite 存储、systemd 模板
openwrt/     受控同步、ucode JSON 处理、手动回滚与 180 秒部署保护
gcp-vm/      VM 安装器、guard、只读统计、sysctl、nftables、unit/timer
akamai/      Akamai P0 配置参考与回滚边界
examples/    全占位符部署参数、代理元数据格式
scripts/     私有渲染、分主机一键安装、验证与安全扫描
tests/       并发计数、去重、持久化与模板安全测试
docs/        架构、部署、排障、测速、安全与验收边界
```

## 复用入口

先读 [部署手册](docs/deployment.md)，准备独立项目、受限运行凭证、SSH 主机身份与原始路由基准。安装器不会替用户选择个人结算账号，也不会自动复制任何历史生产凭证。

```sh
umask 077
mkdir -p local
cp examples/deploy.example.json local/deploy.json
# 在受保护的 local/deploy.json 填入自己的地址、项目、可用区和基准目录。
python3 scripts/render.py --settings local/deploy.json --output build/private
python3 scripts/verify.py

# 对已准备好的主机，一条命令安装一个角色；先 dry-run。
bash scripts/deploy.sh --dry-run panel build/private '<PANEL_SSH_ALIAS>'
bash scripts/deploy.sh --apply panel build/private '<PANEL_SSH_ALIAS>'
```

OpenWrt 与新 VM 分别使用 `openwrt`、`gcp-vm` 角色。OpenWrt 安装会先保留不可覆盖的原始基准并挂上 180 秒回滚；在租约有效期内完成受限密钥/元数据安装和双向验收后才解除。**VM 安装器只适用于新专用 VM，已有代理配置会拒绝覆盖。**

受保护凭证及主机密钥的首次分发是单独受控步骤，详见部署手册；不能把「安装文件的一键命令」误认为已完成跨主机凭证配置或真实出网验收。

## 运维与成本

- [架构与最小权限](docs/architecture.md)
- [部署与验收](docs/deployment.md)
- [故障排查及回滚](docs/operations.md)
- [实际测速及边界](docs/benchmarks.md)
- [统计口径与数据持久化](docs/statistics.md)
- [秘密管理与发布检查](docs/security.md)
- [Akamai 优化参考](akamai/P0-README.md)

Standard Tier 同结算账号、同区域适用用量共享 200 GiB/月免费出站；本节点 180 GiB 保护不感知其他项目已使用的额度。10GB pd-standard 关机后约 $0.40/月的量级，按区域 SKU 为准；临时 IPv4 运行时仍约 $0.005/小时，关机释放后停止 IP 费用。不会因 STANDARD 而免除运行中的 IPv4 单价。

来源（2026-12-09 核验）：[网络层级](https://cloud.google.com/network-tiers/pricing)、[网络/IP](https://cloud.google.com/vpc/network-pricing)、[磁盘](https://cloud.google.com/compute/disks-image-pricing)。本仓库不登记个人结算账号、赠金身份或余额。

## 已验证与未验证

原部署已验证真实 Start/Stop、OpenWrt 出口切换、非面板停机回退、动态 IP 更新、只读 SSH、SQLite 非零计数和重启去重。脱敏模板通过本地编译、Shell/JavaScript 语法、计数测试和渲染检查；本次没有另外创建一套云资源重建通用模板。

模式切换会重启 sing-box，已有连接可能重建；自动停机回退存在巡检间隔。会话流量截至最后采样，突发关机的尾部字节不保证全部追回。47.35 Mbps 是指定时段的直连 TCP 短测，不是 QUIC 代理或长期带宽承诺。
