import datetime as dt
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import Mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'panel'))
from protection import Protection, bark, start_time

START = 1_800_000_000
def vm(start=START):
    return {'status':'RUNNING', 'lastStartTimestamp':dt.datetime.fromtimestamp(start, dt.timezone.utc).isoformat()}

def sample(seconds, n, boot='A'):
    return {'boot_id':boot, 'uptime_sec':seconds, 'boot_tx_bytes':n//2, 'boot_rx_bytes':n-n//2}


class PolicyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = pathlib.Path(tmp.name)/'lease.json'
        self.now = START
        self.notify = Mock(return_value=True)
        self.restart()

    def restart(self):
        self.policy = Protection(self.path, self.notify, lambda:self.now)

    def test_traffic(self):
        p = self.policy
        self.assertIsNone(p.tick(vm(),sample(10,100)))
        self.assertIsNone(p.tick(vm(),sample(1809,50_000_000)))
        self.assertIsNone(p.tick(vm(),sample(1810,50_000_100)))
        self.assertIsNone(p.tick(vm(),None))
        self.restart()
        self.assertEqual(self.policy.tick(vm(),sample(3609,99_999_999)),'idle')

    def test_idle_and_reset(self):
        self.policy.tick(vm(),sample(10,0))
        self.assertEqual(self.policy.tick(vm(),sample(1810,49_999_999)),'idle')
        self.assertIsNone(self.policy.tick(vm(),sample(1811,50_000_000,'B')))
        self.assertIsNone(self.policy.tick(vm(),sample(5000,50_001_000,'B')))
        self.assertIsNone(self.policy.tick(vm(),sample(6810,1,'B')))

    def test_expiry_and_renewal(self):
        end=START+14400
        self.now=end-601
        self.policy.tick(vm(),None)
        self.notify.assert_not_called()
        self.now+=1
        self.policy.tick(vm(),None)
        self.restart()
        self.policy.tick(vm(),None)
        self.notify.assert_called_once()
        self.assertFalse(self.policy.renew({'status':'TERMINATED'},end))
        self.assertTrue(self.policy.renew(vm(),end))
        self.assertFalse(self.policy.renew(vm(),end))
        self.restart()
        self.assertEqual(self.policy.status(vm())['until'],end+3600)
        self.assertEqual(self.policy.status(vm(START+20))['until'],end+20)
        self.now=end+3000
        self.policy.tick(vm(),None)
        self.assertEqual(self.notify.call_count,2)
        self.now=end+3600
        self.assertFalse(self.policy.renew(vm(),self.now))
        self.assertEqual(self.policy.tick(vm(),False),'deadline')
        self.assertEqual(self.policy.status({'status':'TERMINATED'})['until'],None)

    def test_bark_retry(self):
        self.notify.side_effect=[False,True]
        self.now+=13801
        self.policy.tick(vm(),None)
        self.assertEqual(self.policy.status(vm())['notice'],'retry')
        self.now+=30
        self.policy.tick(vm(),None)
        self.notify.assert_called_once()
        self.now+=30
        self.policy.tick(vm(),None)
        self.assertEqual(self.policy.status(vm())['notice'],'sent')
        self.assertFalse(bark('a','b',self.path.parent/'missing'))

    def test_renewal_preserves_idle_window(self):
        self.policy.tick(vm(), sample(60, 100))
        self.now += 1850
        self.assertTrue(self.policy.renew(vm(), START + 14400))
        self.restart()
        self.now += 10
        self.assertEqual(self.policy.tick(vm(), sample(1860, 49_999_999)), 'idle')
        self.assertEqual(self.policy.status(vm())['until'], START + 18000)

    def test_notice_failure_cannot_delay_shutdown(self):
        self.notify.return_value = False
        self.now = START + 14399
        self.assertIsNone(self.policy.tick(vm(), None))
        self.assertEqual(self.policy.status(vm())['notice'], 'retry')
        self.now += 1
        self.assertEqual(self.policy.tick(vm(), None), 'deadline')
        self.notify.assert_called_once()

    def test_stop_order(self):
        # Load only the pure orchestration functions without production identity or network setup.
        import ast
        source=ast.parse((ROOT/'panel/server.py').read_text())
        source.body=[node for node in source.body if isinstance(node,ast.FunctionDef)
                     and node.name in ('enforce','stop_safely','restore_router','renew_lease')]
        import threading,time
        calls=[]
        env=dict(STATE_LOCK=threading.Lock(),ACTION_LOCK=threading.Lock(),JOB={},time=time,
                 POLICY=self.policy,vm_state=vm,start_time=start_time,phase=lambda *a:None,
                 refresh_stats=lambda *a,**kw:calls.append('sample'),
                 router_call=lambda a:calls.append(a) or {'selected':'hy2-obfs','egress_ip':'__AKAMAI_PUBLIC_IP__'},
                 request_power=calls.append,wait_state=calls.append,close_stats=calls.append,bark=Mock())
        exec(compile(source,'server.py','exec'),env)
        self.assertTrue(env['renew_lease'](START+14400))
        self.now=START+18000
        self.assertTrue(env['enforce'](vm(),False))
        self.assertEqual(calls,['sample','deactivate','stop','TERMINATED','panel_stop'])
        calls.clear()
        env['router_call']=lambda a:{'selected':'other'}
        self.assertTrue(env['enforce'](vm(),None))
        self.assertEqual(calls,['sample'])
        env['bark'].assert_called_once()

        # A different boot between route confirmation and the stop request must survive.
        calls.clear()
        env['vm_state'] = Mock(side_effect=[vm(), vm(START+18000)])
        env['router_call'] = lambda a: calls.append(a) or {
            'selected':'hy2-obfs', 'egress_ip':'__AKAMAI_PUBLIC_IP__'}
        self.assertTrue(env['enforce'](vm(), False))
        self.assertEqual(calls, ['sample','deactivate'])
        env['bark'].assert_called_once()

if __name__=='__main__':
    unittest.main()
