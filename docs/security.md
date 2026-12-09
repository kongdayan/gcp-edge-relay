# 秘密与发布边界

允许提交：无身份参数的代码、占位符模板、纯数字指标摘要、固定受保护文件路径。禁止提交：真实认证材料、SA JSON、SSH/Reality 私钥、代理认证标识、Clash secret、个人结算身份、部署地址、原始回包/Cookie、日志、DB、真实 known_hosts/authorized_keys。

需要留在目标主机的文件：

| 位置 | 权限 |
|---|---|
| /etc/gcp-ctrl/sa-key.json | 600 root:root |
| /etc/gcp-ctrl/proxy-meta.json | 600 root:root |
| /etc/gcp-ctrl/openwrt_sync_ed25519 | 600 root:root |
| /etc/gcp-ctrl/edge_stats_ed25519 | 600 root:root |
| /etc/gcp-ctrl/*known_hosts | 600 root:root |
| /etc/sing-box/.gcp-edge-meta.json | 600 root |
| /etc/hysteria/config.json、server.key | 600 root |
| /etc/sing-box/config.json（VM） | 640 root:sing-box，目录 750 |

网页没有连接串和认证值，`/api/status` links 为空对象；统计只公开业务计数和 IP。错误日志只记录固定错误类别，不打印 SSH stderr、远端完整响应或配置。

提交前：`python3 scripts/verify.py`、`gitleaks dir --redact=100 .`、检查 staged diff、扫描 Git 历史。Git author 使用 GitHub noreply。所有部署输入和渲染目录被 .gitignore 排除；.gitignore 不替代扫描。遇到泄露先撤销/轮换，再处理历史；不要只删除工作树文件后宣称历史已清理。

发布之前通过 github.com API 验证仓库 owner 和 PRIVATE；只允许个人目标 URL。自动安装脚本默认 dry-run，未准备凭证/固定主机身份不得启用面板；修改 OpenWrt 必须保持回滚守护。

核验 `git remote get-url --push origin` 的实际结果，而不只读 remote.origin.url：全局 insteadOf 可将 HTTPS 改写成其他形式。必要时仅在本仓库设置更具体的 HTTPS 映射，不修改其他仓库的全局 Git 配置。提交作者使用 GitHub noreply，不复用个人结算或私人邮箱。
