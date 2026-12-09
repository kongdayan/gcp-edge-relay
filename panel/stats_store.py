"""Local byte counters; one session per guest boot, idempotent sampling."""
import contextlib, datetime, os, pathlib, sqlite3, threading

def utcnow():
    return datetime.datetime.now(datetime.timezone.utc)

def parse(value):
    return datetime.datetime.fromisoformat(value.replace('Z','+00:00'))

class StatsStore:
    def __init__(self, path='/var/lib/gcp-panel/stats.db'):
        self.path=pathlib.Path(path)
        self.path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.lock=threading.RLock()
        with self.lock,self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
CREATE TABLE IF NOT EXISTS sessions (
 id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, ended_at TEXT,
 duration_sec INTEGER NOT NULL DEFAULT 0, ip TEXT NOT NULL, zone TEXT NOT NULL,
 tx_bytes INTEGER NOT NULL DEFAULT 0, rx_bytes INTEGER NOT NULL DEFAULT 0,
 stop_reason TEXT NOT NULL CHECK(stop_reason IN ('panel_stop','watchdog_detected','running')),
 boot_id TEXT NOT NULL UNIQUE, last_sample_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS monthly_traffic (
 month TEXT PRIMARY KEY, tx_bytes INTEGER NOT NULL, rx_bytes INTEGER NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ip_history (
 ip TEXT PRIMARY KEY, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
 use_count INTEGER NOT NULL, total_tx_bytes INTEGER NOT NULL, total_rx_bytes INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_recent ON sessions(started_at DESC);
''')
        os.chmod(self.path,0o600)

    @contextlib.contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=5)
        db.row_factory=sqlite3.Row
        db.execute('PRAGMA busy_timeout=5000')
        db.execute('PRAGMA synchronous=FULL')
        try:
            with db:yield db
        finally:db.close()

    def observe(self, sample, ip, zone):
        at=sample['collected_at']; now=parse(at)
        boot=sample['boot_id']; uptime=max(0,int(sample['uptime_sec']))
        month=sample['month'];datetime.datetime.strptime(month,'%Y-%m')
        values=[sample[k] for k in ('boot_tx_bytes','boot_rx_bytes','month_tx_bytes','month_rx_bytes')]
        if any(type(n) is not int or n<0 for n in values):raise ValueError('Invalid counters')
        tx,rx,mtx,mrx=values
        with self.lock,self.connect() as db:
            row=db.execute('SELECT * FROM sessions WHERE boot_id=?',(boot,)).fetchone()
            if row is None:
                # A service outage may span boots. Never count offline time as runtime.
                for old in db.execute('SELECT * FROM sessions WHERE ended_at IS NULL').fetchall():
                    end=old['last_sample_at']
                    duration=max(0,int((parse(end)-parse(old['started_at'])).total_seconds()))
                    db.execute("UPDATE sessions SET ended_at=?,duration_sec=?,stop_reason='watchdog_detected' WHERE id=?",(end,duration,old['id']))
                start=(now-datetime.timedelta(seconds=uptime)).isoformat()
                db.execute("INSERT INTO sessions(started_at,ip,zone,stop_reason,boot_id,last_sample_at) VALUES(?,?,?,'running',?,?)",(start,ip,zone,boot,at))
                db.execute('''INSERT INTO ip_history VALUES(?,?,?,1,0,0)
ON CONFLICT(ip) DO UPDATE SET last_seen=excluded.last_seen,use_count=ip_history.use_count+1''',(ip,start,at))
                row=db.execute('SELECT * FROM sessions WHERE boot_id=?',(boot,)).fetchone()
            if row['ip']!=ip:
                # In-place IP replacement is unusual, but retain both observed addresses.
                db.execute('''INSERT INTO ip_history VALUES(?,?,?,1,0,0)
ON CONFLICT(ip) DO UPDATE SET last_seen=excluded.last_seen,use_count=ip_history.use_count+1''',(ip,at,at))
            tx=max(tx,row['tx_bytes']);rx=max(rx,row['rx_bytes'])
            db.execute("UPDATE sessions SET ended_at=NULL,duration_sec=?,ip=?,tx_bytes=?,rx_bytes=?,stop_reason='running',last_sample_at=? WHERE id=?",(uptime,ip,tx,rx,at,row['id']))
            db.execute('UPDATE ip_history SET last_seen=?,total_tx_bytes=total_tx_bytes+?,total_rx_bytes=total_rx_bytes+? WHERE ip=?',(at,tx-row['tx_bytes'],rx-row['rx_bytes'],ip))
            db.execute('''INSERT INTO monthly_traffic VALUES(?,?,?,?)
ON CONFLICT(month) DO UPDATE SET tx_bytes=MAX(monthly_traffic.tx_bytes,excluded.tx_bytes),rx_bytes=MAX(monthly_traffic.rx_bytes,excluded.rx_bytes),updated_at=excluded.updated_at''',(month,mtx,mrx,at))

    def close(self, reason, ended_at=None):
        if reason not in ('panel_stop','watchdog_detected'):raise ValueError('Invalid reason')
        end=parse(ended_at) if ended_at else utcnow()
        with self.lock,self.connect() as db:
            for row in db.execute('SELECT * FROM sessions WHERE ended_at IS NULL').fetchall():
                # During STOPPING, Compute may still expose the previous boot's
                # lastStopTimestamp. Use detection time instead of that stale value.
                candidate=end if end>=parse(row['started_at']) else utcnow()
                safe_end=max(candidate,parse(row['last_sample_at']),parse(row['started_at']))
                duration=max(0,int((safe_end-parse(row['started_at'])).total_seconds()))
                db.execute('UPDATE sessions SET ended_at=?,duration_sec=?,stop_reason=? WHERE id=?',(safe_end.isoformat(),duration,reason,row['id']))

    def snapshot(self):
        now=utcnow();month=now.strftime('%Y-%m')
        with self.lock,self.connect() as db:
            monthly=[dict(x) for x in db.execute('SELECT * FROM monthly_traffic ORDER BY month DESC')]
            current=next((r for r in monthly if r['month']==month),{'month':month,'tx_bytes':0,'rx_bytes':0,'updated_at':None})
            total=db.execute('SELECT COUNT(*) AS boot_count,COALESCE(SUM(tx_bytes),0) AS tx_bytes,COALESCE(SUM(rx_bytes),0) AS rx_bytes FROM sessions').fetchone()
            duration=0
            for row in db.execute('SELECT started_at,duration_sec,ended_at FROM sessions'):
                duration+=row['duration_sec'] if row['ended_at'] else max(row['duration_sec'],int((now-parse(row['started_at'])).total_seconds()))
            rows=db.execute('SELECT id,started_at,ended_at,duration_sec,ip,zone,tx_bytes,rx_bytes,stop_reason,last_sample_at FROM sessions ORDER BY started_at DESC LIMIT 15').fetchall()
            sessions=[dict(row) for row in rows]
            for row in sessions:
                if not row['ended_at']:row['duration_sec']=max(row['duration_sec'],int((now-parse(row['started_at'])).total_seconds()))
            history=[dict(row) for row in db.execute('SELECT * FROM ip_history ORDER BY last_seen DESC')]
            return {'month':current,'monthly_history':monthly,'summary':{'total_tx_bytes':sum(x['tx_bytes'] for x in monthly),'total_rx_bytes':sum(x['rx_bytes'] for x in monthly),'session_tx_bytes':total['tx_bytes'],'session_rx_bytes':total['rx_bytes'],'boot_count':total['boot_count'],'duration_sec':duration},'ip_history':history,'sessions':sessions,'limit_bytes':180*1024**3,'free_tier_bytes':200*1024**3,'generated_at':now.isoformat()}
