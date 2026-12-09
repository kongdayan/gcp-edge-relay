import concurrent.futures,datetime,pathlib,sys,tempfile
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).parents[1]/'panel'))
from stats_store import StatsStore

with tempfile.TemporaryDirectory() as temp:
    path=pathlib.Path(temp)/'stats.db';store=StatsStore(path)
    now=datetime.datetime.now(datetime.timezone.utc)
    def sample(boot,tx,rx):return dict(boot_id=boot,collected_at=now.isoformat(),uptime_sec=60,month=now.strftime('%Y-%m'),boot_tx_bytes=tx,boot_rx_bytes=rx,month_tx_bytes=10000+tx,month_rx_bytes=20000+rx)
    s=sample('test-boot-a',100,200)
    store.observe(s,'203.0.113.10','asia-east1-b')
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:list(pool.map(lambda _:store.observe(s,'203.0.113.10','asia-east1-b'),range(20)))
    first=store.snapshot();assert first['summary']['boot_count']==1 and first['ip_history'][0]['use_count']==1 and first['ip_history'][0]['total_tx_bytes']==100
    store=StatsStore(path);store.observe(sample('test-boot-a',300,400),'203.0.113.10','asia-east1-b')
    store.close('panel_stop',now.isoformat())
    assert store.snapshot()['sessions'][0]['stop_reason']=='panel_stop'
    store.observe(sample('test-boot-b',500,600),'203.0.113.10','asia-east1-b')
    second=store.snapshot();assert second['summary']['boot_count']==2 and second['ip_history'][0]['use_count']==2 and second['ip_history'][0]['total_tx_bytes']==800
    assert second['month']['tx_bytes']==10500
    store.close('watchdog_detected',now.isoformat())
    assert all(x['ended_at'] for x in store.snapshot()['sessions'])
    old=now-datetime.timedelta(seconds=50)
    third=sample('test-boot-c',10,20);third.update(collected_at=old.isoformat(),uptime_sec=70)
    store.observe(third,'203.0.113.20','asia-east1-b')
    with patch('stats_store.utcnow',return_value=now):store.close('watchdog_detected',(now-datetime.timedelta(days=1)).isoformat())
    with store.connect() as db:
        assert db.execute("SELECT duration_sec FROM sessions WHERE boot_id='test-boot-c'").fetchone()[0]==120
    with store.connect() as db:assert db.execute('PRAGMA journal_mode').fetchone()[0]=='wal';assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    assert path.stat().st_mode&0o777==0o600
print('PASS: concurrent sampling, restart idempotency, repeated-IP boots, non-additive monthly counters, both close reasons, WAL/integrity/permissions')
