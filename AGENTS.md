# Agent maintenance contract

- This repository is a sanitized reusable source package. Never commit real credentials, identifiers used for proxy authentication, service-account documents, private keys, deployment IPs, billing identifiers, raw HTTP headers, cookies, live databases or logs.
- Read README.md, docs/deployment.md, docs/operations.md and docs/security.md before operating a host.
- Publish only to the configured personal github.com private repository. Check owner and visibility before pushing.
- The source contains render tokens. Fill examples/deploy.example.json in a protected local file, render outside tracked source, then validate. Never start a service from unrendered files.
- Do not change production servers as part of editing documentation or publishing this repository.
- OpenWrt modifications require an immutable original baseline, an executable rollback and an active 180-second deployment lease. Keep access through Tailscale and validate both directions before disarming.
- Never promise zero interruption: restarting the proxy can reset sessions; non-panel shutdown detection has a polling interval.
- Use STANDARD, ephemeral IPv4 and a single 10GB pd-standard disk. Do not introduce static addresses, buckets, NAT or extra cloud permissions.
- Keep the five-permission controller role and the two distinct forced-command SSH keys. Guest statistics are read-only; do not expose their key or original proxy connection credentials through the web API.
- Run `python3 scripts/verify.py` before committing. Check staged content and the entire new Git history for secrets. No blanket scanner suppression or unreviewed allowlists.
