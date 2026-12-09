#!/bin/sh
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
if [ "$#" -ne 0 ]; then printf '{"ok":false,"error":"arguments forbidden"}\n'; exit 2; fi
case "${SSH_ORIGINAL_COMMAND:-}" in
 ''|stats) exec /usr/bin/sudo -n /usr/local/lib/gcp-edge-stats-readonly ;;
 *) printf '{"ok":false,"error":"command forbidden"}\n'; exit 2 ;;
esac
