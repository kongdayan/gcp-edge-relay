#!/usr/bin/python3
"""Conservative UTC-month accounting, persistent across VM starts."""
import datetime, fcntl, json, os, pathlib, subprocess, sys, time

LIMIT = 180 * 1024**3
STATE = pathlib.Path('/var/lib/gcp-guard/state.json')
LOG = pathlib.Path('/var/log/gcp-guard.log')

def decision(month_tx, uptime, history, now):
    if month_tx >= LIMIT:
        return 'monthly TX reached 180 GiB'
    old = [x for x in history if now-x[0] >= 1800]
    if uptime > 1800 and old and history[-1][1]-old[-1][1] < 2_000_000:
        return '30-minute traffic below 2 MB'
    return None

def vn_month(iface, month):
    data = json.loads(subprocess.check_output(['vnstat','--json','m','-i',iface],timeout=5))
    for interface in data['interfaces']:
        for row in interface['traffic'].get('month',[]):
            date = row['date']
            if f"{date['year']:04d}-{date['month']:02d}" == month:
                return int(row['tx'])
    return 0

def log(message):
    with LOG.open('a') as stream:
        stream.write(datetime.datetime.now(datetime.timezone.utc).isoformat()+' '+message+'\n')

def main():
    STATE.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    with open('/run/gcp-guard.lock','w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        iface = subprocess.check_output(['sh','-c',"ip -4 route show default | awk 'NR==1 {print $5}'"],text=True).strip()
        base = pathlib.Path('/sys/class/net')/iface/'statistics'
        tx = int((base/'tx_bytes').read_text())
        total = tx+int((base/'rx_bytes').read_text())
        boot = pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        now = time.monotonic()
        uptime = float(pathlib.Path('/proc/uptime').read_text().split()[0])
        month = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m')
        prior = json.loads(STATE.read_text()) if STATE.exists() else {}
        same_boot = prior.get('boot') == boot
        delta = max(0,tx-prior.get('counter',tx)) if same_boot else tx
        ledger = prior.get('tx',0) if prior.get('month') == month else 0
        ledger += delta
        try:
            ledger = max(ledger,vn_month(iface,month))
        except Exception:
            log('vnstat unavailable; kernel counter ledger retained')
        history = prior.get('history',[]) if same_boot else []
        history = [x for x in history if now-x[0] <= 2130]
        history.append([now,total])
        # A kernel byte quota blocks outbound immediately, even between timer runs.
        quota = subprocess.run(['nft','-j','list','quota','inet','gcp_limit','tx_limit'],capture_output=True,text=True)
        quota_month = prior.get('quota_month')
        quota_boot = prior.get('quota_boot')
        if quota.returncode == 0 and quota_month == month and quota_boot == boot:
            for obj in json.loads(quota.stdout)['nftables']:
                if 'quota' in obj:
                    ledger = max(ledger,prior.get('quota_base',0)+int(obj['quota'].get('used',0)))
        else:
            subprocess.run(['nft','delete','table','inet','gcp_limit'],capture_output=True)
            remaining = max(1,LIMIT-ledger)
            rules = ('table inet gcp_limit {\n quota tx_limit { over '+str(remaining)+' bytes; }\n'
                     'chain output {\n type filter hook output priority 10; policy accept;\n'
                     'oifname "'+iface+'" quota name "tx_limit" counter drop;\n }\n}\n')
            subprocess.run(['nft','-f','-'],input=rules,text=True,check=True)
            prior['quota_base'] = ledger
        state = dict(month=month,tx=ledger,counter=tx,boot=boot,history=history,
                     quota_base=prior.get('quota_base',ledger),quota_month=month,quota_boot=boot)
        temp = STATE.with_suffix('.tmp')
        with temp.open('w') as stream:
            json.dump(state,stream); stream.flush(); os.fsync(stream.fileno())
        os.chmod(temp,0o600); temp.replace(STATE)
        reason = decision(ledger,uptime,history,now)
        if '--check' in sys.argv:
            print(json.dumps({'month':month,'tx_bytes':ledger,'uptime_seconds':uptime,'idle_samples':len(history),'shutdown_reason':reason}))
        if reason:
            log(reason+'; poweroff requested')
            subprocess.run(['systemctl','poweroff'],check=True)

if __name__ == '__main__':
    main()
