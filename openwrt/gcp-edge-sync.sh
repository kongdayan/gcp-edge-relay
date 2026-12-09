#!/bin/sh
set -u
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
BASE=__BASELINE_DIR__
JSON=/etc/sing-box/gcp-edge-json.uc
MUTATING=0
TMP=''

# SSH is deliberately not a shell interface. No eval or arbitrary arguments.
if [ "${SSH_ORIGINAL_COMMAND+x}" = x ]; then
    [ "$#" -eq 0 ] || { echo '{"ok":false,"error":"arguments forbidden"}'; exit 2; }
    case "${SSH_ORIGINAL_COMMAND:-}" in
        status|deactivate) set -- "$SSH_ORIGINAL_COMMAND" ;;
        activate\ *) ip=${SSH_ORIGINAL_COMMAND#activate }; set -- activate "$ip" ;;
        *) echo '{"ok":false,"error":"command forbidden"}'; exit 2 ;;
    esac
fi
case "${1:-}" in
    activate) [ "$#" -eq 2 ] || exit 2
        IP=$2
        case "$IP" in *[!0-9.]*|'') echo '{"ok":false,"error":"invalid IPv4"}'; exit 2;; esac
        echo "$IP" | awk -F. 'NF!=4 {exit 1} {for(i=1;i<=4;i++) if($i=="" || $i+0>255 || (length($i)>1 && substr($i,1,1)=="0")) exit 1}' || { echo '{"ok":false,"error":"invalid IPv4"}'; exit 2; }
        # Only a globally routable endpoint may become the proxy destination.
        echo "$IP" | awk -F. '$1==0 || $1==10 || $1==127 || $1>=224 || ($1==169&&$2==254) || ($1==172&&$2>=16&&$2<=31) || ($1==192&&$2==168) || ($1==100&&$2>=64&&$2<=127) {exit 1}' || { echo '{"ok":false,"error":"non-public IPv4"}'; exit 2; } ;;
    status|deactivate) [ "$#" -eq 1 ] || exit 2 ;;
    *) echo '{"ok":false,"error":"command forbidden"}'; exit 2 ;;
esac
ACTION=$1
mkdir -p /var/lock
exec 9>/var/lock/gcp-edge-sync.lock
if [ "$ACTION" = status ]; then flock -s 9; else flock -x 9; fi
if [ "$ACTION" = status ]; then
    TMP=$(mktemp -d /tmp/gcp-sync.XXXXXX) || exit 1
else
    TMP=$(mktemp -d /etc/sing-box/.gcp-sync.XXXXXX) || exit 1
fi
ucode "$JSON" auth "$TMP/curl.conf" >/dev/null 2>&1 || { rm -rf "$TMP"; exit 1; }

api() {
    curl -fsS -K "$TMP/curl.conf" --noproxy '*' --connect-timeout 1 --max-time 2 "$@"
}
select_node() {
    target=$1
    n=0
    while [ "$n" -lt 10 ]; do
        if api -X PUT -H 'Content-Type: application/json' -d "{\"name\":\"$target\"}" http://127.0.0.1:9090/proxies/proxy >/dev/null 2>&1 &&
           api http://127.0.0.1:9090/proxies/proxy >"$TMP/api.json" 2>/dev/null &&
           ucode "$JSON" selected "$TMP/api.json" "$target" >/dev/null 2>&1; then return 0; fi
        n=$((n+1)); sleep 1
    done
    return 1
}
probe() {
    expected=$1
    code=$(curl -sS --noproxy '' --proxy http://127.0.0.1:2080 --connect-timeout 4 --max-time 8 -o /dev/null -w '%{http_code}' https://www.gstatic.com/generate_204 2>/dev/null) || return 1
    [ "$code" = 204 ] || return 1
    curl -fsS --noproxy '' --proxy http://127.0.0.1:2080 --connect-timeout 4 --max-time 8 https://1.1.1.1/cdn-cgi/trace >"$TMP/trace" 2>/dev/null || return 1
    actual=$(sed -n 's/^ip=//p' "$TMP/trace")
    [ "$actual" = "$expected" ]
}
validate_apply() {
    sing-box check -c "$TMP/config.json" >/dev/null 2>&1 || return 1
    { echo 'destroy table inet sb_tproxy'; cat "$TMP/tproxy.nft"; } >"$TMP/apply.nft"
    nft -c -f "$TMP/apply.nft" >/dev/null 2>&1 || return 1
    restart=1
    if cmp -s "$TMP/config.json" /etc/sing-box/config.json && pidof sing-box >/dev/null; then restart=0; fi
    # nft applies the table replacement as one transaction, preserving fw4/Tailscale.
    MUTATING=1
    nft -f "$TMP/apply.nft" >/dev/null 2>&1 || return 1
    mv -f "$TMP/config.json" /etc/sing-box/config.json || return 1
    mv -f "$TMP/tproxy.nft" /etc/sing-box/tproxy.nft || return 1
    if [ "$restart" = 1 ]; then /etc/init.d/sing-box restart >/dev/null 2>&1 || return 1; fi
}
deactivate_impl() {
    cp -p "$BASE/config.json" "$TMP/config.json" || return 1
    cp -p "$BASE/tproxy.nft" "$TMP/tproxy.nft" || return 1
    validate_apply || return 1
    select_node hy2-obfs || return 1
    probe __AKAMAI_PUBLIC_IP__ || return 1
    MUTATING=0
    return 0
}
cleanup() {
    if [ "$MUTATING" = 1 ]; then
        MUTATING=0
        deactivate_impl >/dev/null 2>&1 || logger -t gcp-edge-sync 'baseline recovery requires verification'
    fi
    rm -rf "$TMP"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

if [ "$ACTION" = status ]; then
    api http://127.0.0.1:9090/proxies/proxy >"$TMP/api.json" 2>/dev/null || echo '{}' >"$TMP/api.json"
    running=0; pidof sing-box >/dev/null && running=1
    ucode "$JSON" status "$TMP/api.json" "$running"
elif [ "$ACTION" = deactivate ]; then
    if deactivate_impl; then
        logger -t gcp-edge-sync 'original Akamai baseline restored and verified'
        echo '{"ok":true,"mode":"akamai","selected":"hy2-obfs","gcp_mode":false,"gcp_ip":null,"egress_ip":"__AKAMAI_PUBLIC_IP__","gstatic":204,"running":true,"api_ready":true}'
    else
        echo '{"ok":false,"error":"Akamai recovery verification failed"}'; exit 1
    fi
else
    if ucode "$JSON" build "$IP" "$TMP/config.json" "$TMP/tproxy.nft" >/dev/null 2>&1 &&
       validate_apply && select_node gcp-tw-hy2 && probe "$IP"; then
        MUTATING=0
        logger -t gcp-edge-sync 'Taiwan edge-tw selected and verified'
        printf '{"ok":true,"mode":"gcp-tw","selected":"gcp-tw-hy2","gcp_mode":true,"gcp_ip":"%s","egress_ip":"%s","gstatic":204,"running":true,"api_ready":true}\n' "$IP" "$IP"
    else
        if [ "$MUTATING" = 0 ]; then
            logger -t gcp-edge-sync 'activation validation failed; live configuration unchanged'
            echo '{"ok":false,"error":"activation validation failed","unchanged":true}'
            exit 1
        fi
        MUTATING=0
        recovered=false
        deactivate_impl >/dev/null 2>&1 && recovered=true
        logger -t gcp-edge-sync 'activation failed; original Akamai recovery attempted'
        printf '{"ok":false,"error":"activation failed","rolled_back":%s}\n' "$recovered"
        exit 1
    fi
fi
