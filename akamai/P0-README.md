# Akamai P0 参考基线

2026-12-09 实际读取确认：内核 6.8.0-151-generic；sing-box 1.14.4；相关代理和面板服务 active。P0 原备份与回滚只保留在主机 `/root/backups/p0-opt-20261209/rollback.sh`，巡检 `/usr/local/bin/health-check.sh`。这些生产脚本可能引用告警凭证，因此不原样复制进仓库。

`sysctl.conf.example` 仅包含已验证的 P0 参数。Hysteria2 高 BDP：8 MiB 流 / 16 MiB 连接，maxIdleTimeout 30s，1024 流；sing-box TCP Fast Open 开启，DNS 缓存启用、容量 4096。

UDP 30000–40000 跳跃到 11443，保留 12443/13443 老回退，避免 holiday 24443 和 Tailscale 41641。加载示例前检查 nft 版本及现存规则，只替换本表，禁止无差别 flush 系统规则。

holiday 服务恢复后的证书已在主机本地核验当前有效，证书/私钥路径只登记 `/etc/hysteria/server.crt`、`/etc/hysteria/server.key`。不要把任何真实证书私钥放入本包。

旧 Akamai US2 已由资产所有者确认退货下线；不要按历史 IP 发 SSH、探测或部署请求。仓库没有保存旧公网地址或旧凭证。
