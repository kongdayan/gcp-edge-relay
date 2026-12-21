"""Panel-side lease and rolling traffic checks. Only the watchdog can initiate a stop."""
import datetime as dt
import http.client
import json
import os
from pathlib import Path
import shlex
import threading
import time
from urllib.parse import urlsplit

LIMIT = 4 * 3600
EXTEND = 3600
NOTICE = 600
WINDOW = 1800
MIN_BYTES = 50_000_000
BEIJING = dt.timezone(dt.timedelta(hours=8))


def bark(title, body, config=Path('/etc/bark.conf')):
    # Read the host's existing settings as data. No shell evaluation, redirects or key in argv.
    try:
        fields = {}
        for line in config.read_text().splitlines():
            for item in shlex.split(line, comments=True):
                name, _, value = item.partition('=')
                if name in ('BARK_KEY', 'BARK_SERVER', 'BARK_GROUP'):
                    fields[name] = value
        url = urlsplit(fields['BARK_SERVER'])
        if url.scheme != 'https' or not url.hostname or not fields['BARK_KEY']:
            return False
        payload = json.dumps(dict(title=title, body=body, group=fields.get('BARK_GROUP', 'GCP'),
                                  level='active', device_key=fields['BARK_KEY'])).encode()
        conn = http.client.HTTPSConnection(url.hostname, url.port, timeout=7)
        try:
            conn.request('POST', url.path.rstrip('/') + '/push', payload, {'Content-Type': 'application/json'})
            response = conn.getresponse()
            return response.status == 200 and json.loads(response.read(8192)).get('code') == 200
        finally:
            conn.close()
    except Exception:
        return False


def start_time(vm):
    return int(dt.datetime.fromisoformat(vm['lastStartTimestamp'].replace('Z', '+00:00')).timestamp())


class Protection:
    def __init__(self, path='/var/lib/gcp-panel/protection.json', notify=bark, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        self.notify = notify
        self.lock = threading.RLock()
        self.state = {}
        if self.path.exists():
            try:
                state = json.loads(self.path.read_text())
                if isinstance(state, dict) and isinstance(state.get('until'), int):
                    self.state = state
            except ValueError:
                print('protection: unreadable lease, using Compute start time', flush=True)

    def _save(self, state):
        temp = self.path.with_suffix('.new')
        with temp.open('w') as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(state, stream)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(self.path)
        self.state = state

    def _current(self, vm):
        start = start_time(vm)
        if self.state.get('start') == start:
            return self.state.copy()
        return dict(start=start, until=start + LIMIT, notice='pending', history=[])

    def status(self, vm):
        result = dict(limit_seconds=LIMIT, extend_seconds=EXTEND, warning_seconds=NOTICE,
                      idle_seconds=WINDOW, idle_bytes=MIN_BYTES, until=None)
        if vm.get('status') == 'RUNNING':
            with self.lock:
                state = self._current(vm)
                result.update(until=state['until'], notice=state['notice'],
                              remaining=max(0, state['until'] - int(self.clock())),
                              window_bytes=state.get('window_bytes'), sampled_at=state.get('sampled_at'))
        return result

    def renew(self, vm, expected):
        with self.lock:
            if vm.get('status') != 'RUNNING':
                return False
            state = self._current(vm)
            if state['until'] != expected or self.clock() >= expected:
                return False
            state.update(until=expected + EXTEND, notice='pending', retry_at=0)
            self._save(state)
            return True

    def tick(self, vm, sample):
        # The caller holds ACTION_LOCK, including while it verifies routing and stops the VM.
        if vm.get('status') != 'RUNNING':
            return None
        with self.lock:
            state = self._current(vm)
            now = int(self.clock())
            left = state['until'] - now
            if left <= 0:
                return 'deadline'
            idle = False
            if sample:
                uptime = int(sample['uptime_sec'])
                total = sample['boot_tx_bytes'] + sample['boot_rx_bytes']
                history = state['history'] if sample['boot_id'] == state.get('boot') else []
                if history and (uptime < history[-1][0] or total < history[-1][1]):
                    history = []
                history = [x for x in history if 0 < uptime - x[0] <= WINDOW + 120]
                base = next((x for x in reversed(history) if uptime - x[0] >= WINDOW), None)
                window = total - base[1] if base else None
                state.update(boot=sample['boot_id'], history=history + [[uptime, total]],
                             window_bytes=window, sampled_at=now)
                idle = window is not None and window < MIN_BYTES
            if not idle and left <= NOTICE and state['notice'] != 'sent' and now >= state.get('retry_at', 0):
                deadline = dt.datetime.fromtimestamp(state['until'], BEIJING).strftime('%m-%d %H:%M')
                ok = self.notify('GCP 台湾节点即将到期', f'预计北京时间 {deadline} 切回 Akamai 并关机。如需继续使用，请在面板续期。')
                state.update(notice='sent' if ok else 'retry', retry_at=now + 60)
                print('protection: reminder', state['notice'], flush=True)
            if state != self.state:
                self._save(state)
            return 'idle' if idle else None
