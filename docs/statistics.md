# 本地统计

`/var/lib/gcp-panel/`：root:root 700；`stats.db`：600。WAL + synchronous=FULL + busy timeout + RLock，更新会话、月份、IP 记录在同一事务内。

| 表 | 主要字段 |
|---|---|
| sessions | id, started_at, ended_at, duration_sec, ip, zone, tx_bytes, rx_bytes, stop_reason |
| monthly_traffic | month（主键 YYYY-MM）, tx_bytes, rx_bytes, updated_at |
| ip_history | ip（主键）, first_seen, last_seen, use_count, total_tx_bytes, total_rx_bytes |

会话另存内部唯一 boot_id 与 last_sample_at。重启面板不会创建新开机，同一 IP 在新 boot 中才增加使用次数；API 不暴露 boot_id。重复采样只增加字节差值，月累计取源计数的较大值，绝不反复累加月累计值。

只读 helper 在同一 vnstat SQLite 快照读取月累计及网卡游标，再补实时内核字节差；TX 与 guard 推算取较大值。面板关机前追加采样，确认停机后写 panel_stop；非面板停机写 watchdog_detected。统计失败显示最后成功时点，不伪造零值，也不阻断路由回退和关机。

`GET /api/stats` 只读本地数据库，关机仍可用；返回当前月、各月累计、摘要、所有已见 IP、最近 15 条会话和采集健康状态。网页每 10 秒刷新统计，采集约每 30 秒。

口径：ens4 全部收发，含系统/SSH，不只代理负载；历史会话从功能启用起，初始当月总量可含 vnstat 旧用量。新版面板的会话时长从内核 boot 推算到确认停机，包含路由回退和等待关机的时间。历史数据保留原有关闭时点。突发关机可能缺少最后一个采样间隔的会话尾部字节；下次启动可恢复月累计，未必可精确分配回旧会话。

运行中备份要使用 SQLite backup API，不只复制单个正在写入的 DB：

```python
import sqlite3
with sqlite3.connect('/var/lib/gcp-panel/stats.db') as source:
    with sqlite3.connect('/var/lib/gcp-panel/stats-backup.db') as target:
        source.backup(target)
```

以 root、umask 077 执行，备份文件同样 600；不得提交数据库或备份。
