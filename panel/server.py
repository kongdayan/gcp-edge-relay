#!/usr/bin/python3
"""Tailscale-only Compute power control. Never log response bodies or credentials."""
import copy, datetime, ipaddress, json, pathlib, secrets, socket, subprocess, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from google.oauth2 import service_account
from google.auth.transport.requests import Request as AuthRequest
from stats_store import StatsStore
from protection import Protection, bark, start_time

BIND = '__PANEL_TAILSCALE_IP__'
PORT = 8899
ORIGIN = f'http://{BIND}:{PORT}'
ROOT = pathlib.Path('/opt/gcp-panel')
META = json.loads(pathlib.Path('/etc/gcp-ctrl/proxy-meta.json').read_text())
CREDS = service_account.Credentials.from_service_account_file('/etc/gcp-ctrl/sa-key.json', scopes=['https://www.googleapis.com/auth/compute'])
API = 'https://compute.googleapis.com/compute/v1/projects/'+META['project']
VM_PATH = '/zones/'+META['zone']+'/instances/'+META['instance']
CSRF = secrets.token_urlsafe(32)
AUTH_LOCK = threading.Lock()
ACTION_LOCK = threading.Lock()
LATEST = None
STATE_LOCK = threading.Lock()
FALLBACK_REQUESTED = threading.Event()
FALLBACK_QUEUED = False
STATS = StatsStore()
POLICY = Protection()
COLLECTOR = {'last_sample_at':None,'error':None,'last_final_sample_ok':None}
ROUTER = {'ok':False,'mode':'unknown','gcp_mode':False,'selected':None,'gcp_ip':None,'checked_at':None}
JOB = {'id':None,'action':None,'phase':'idle','message':'等待路由器状态','busy':False,'error':None,'timeline':[]}
SSH = ['/usr/bin/ssh','-F','/dev/null','-i','/etc/gcp-ctrl/openwrt_sync_ed25519','-p','28673',
       '-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=yes',
       '-o','UserKnownHostsFile=/etc/gcp-ctrl/openwrt_known_hosts','-o','ConnectTimeout=8',
       '-o','ServerAliveInterval=10','-o','ServerAliveCountMax=2','root@__OPENWRT_TAILSCALE_IP__']
STATS_SSH = ['/usr/bin/ssh','-F','/dev/null','-i','/etc/gcp-ctrl/edge_stats_ed25519',
       '-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=yes',
       '-o','UserKnownHostsFile=/etc/gcp-ctrl/edge_stats_known_hosts','-o','HostKeyAlias=gcp-edge-tw',
       '-o','ConnectTimeout=5','-o','ServerAliveInterval=4','-o','ServerAliveCountMax=1']

def refresh_stats(vm, final=False):
    try:
        ip=str(ipaddress.IPv4Address(vm_ip(vm)))
        if not ipaddress.ip_address(ip).is_global:raise ValueError()
        result=subprocess.run(STATS_SSH+['edge-stats@'+ip,'stats'],capture_output=True,text=True,timeout=12)
        sample=json.loads(result.stdout)
        if result.returncode or not sample.get('ok'):raise ValueError()
        collected=datetime.datetime.fromisoformat(sample['collected_at'])
        if abs((datetime.datetime.now(datetime.timezone.utc)-collected).total_seconds())>120:raise ValueError()
        STATS.observe(sample,ip,META['zone'])
        with STATE_LOCK:
            COLLECTOR.update(last_sample_at=sample['collected_at'],error=None)
            if final:COLLECTOR['last_final_sample_ok']=True
        return sample
    except Exception:
        with STATE_LOCK:
            COLLECTOR['error']='采样暂时失败，流量保留为最后一次成功计数'
            if final:COLLECTOR['last_final_sample_ok']=False
        return False

def close_stats(reason, ended_at=None):
    try:STATS.close(reason,ended_at)
    except Exception:
        with STATE_LOCK:COLLECTOR['error']='本地统计暂时无法写入，请检查数据库'

def stats_snapshot():
    data=STATS.snapshot()
    with STATE_LOCK:data['collector']=copy.deepcopy(COLLECTOR)
    return data

def stamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()

def phase(name, message, error=None):
    with STATE_LOCK:
        JOB.update(phase=name,message=message,error=error)
        JOB['timeline'].append({'phase':name,'time':stamp()})
        JOB['timeline']=JOB['timeline'][-40:]
    print(stamp(),'routing',name,flush=True)

def router_call(action, ip=None):
    if action not in ('activate','deactivate','status'):
        raise ValueError('Unsupported router action')
    command=action
    if action=='activate':
        address=ipaddress.IPv4Address(ip)
        if not address.is_global: raise ValueError('Non-public endpoint')
        command+=' '+str(address)
    result=subprocess.run(SSH+[command],capture_output=True,text=True,timeout=155 if action!='status' else 12)
    try: data=json.loads(result.stdout)
    except (ValueError,TypeError): raise RuntimeError('路由器同步连接失败') from None
    if result.returncode or not data.get('ok'):
        raise RuntimeError('路由器同步或出口自检失败')
    # Only public routing state is retained. No raw stderr/command output is logged.
    public={key:data.get(key) for key in ('ok','running','api_ready','selected','mode','gcp_mode','gcp_ip','egress_ip','gstatic')}
    public['checked_at']=stamp()
    public['poll_error']=False
    with STATE_LOCK: ROUTER.update(public)
    return public

def vm_state():
    return compute(VM_PATH)

def vm_ip(vm):
    return vm['networkInterfaces'][0].get('accessConfigs',[{}])[0].get('natIP','')

def request_power(action):
    global LATEST
    op=compute(VM_PATH+'/'+action+'?'+urlencode({'requestId':str(__import__('uuid').uuid4())}),'POST')
    LATEST=op['name']

def wait_state(want, timeout=300):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if want=='RUNNING' and FALLBACK_REQUESTED.is_set(): raise InterruptedError()
        vm=vm_state()
        if LATEST:
            op=compute('/zones/'+META['zone']+'/operations/'+LATEST)
            if op.get('error'): raise RuntimeError('GCP 操作未完成')
            done=op['status']=='DONE'
        else: done=True
        if vm['status']==want and done:return vm
        if want=='RUNNING' and vm['status'] in ('STOPPING','TERMINATED') and done:
            raise RuntimeError('主机启动后已停止，请检查流量保护')
        time.sleep(2)
    raise RuntimeError('等待 GCP 状态超时')

def wait_proxy(ip, timeout=150):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if FALLBACK_REQUESTED.is_set(): raise InterruptedError()
        try:
            with socket.create_connection((ip,443),timeout=2):return
        except OSError:time.sleep(2)
    raise RuntimeError('等待台湾代理就绪超时')

def restore_router():
    phase('fallback','正在切回原始 Akamai 并验证出口')
    data=router_call('deactivate')
    if data.get('selected')!='hy2-obfs' or data.get('egress_ip')!='__AKAMAI_PUBLIC_IP__':
        raise RuntimeError('原始 Akamai 出口未确认，已阻止关机')
    return data

def stop_safely(expected_start=None):
    phase('collecting_stats','正在保存最终流量统计')
    vm=vm_state()
    if expected_start is not None and (vm['status']!='RUNNING' or start_time(vm)!=expected_start):
        raise RuntimeError('主机状态已改变')
    if vm['status']=='RUNNING':refresh_stats(vm,final=True)
    restore_router()
    phase('akamai_verified','已确认原始 Akamai 出口')
    vm=vm_state()
    if expected_start is not None and start_time(vm)!=expected_start:
        raise RuntimeError('主机已重新启动')
    if vm['status'] not in ('TERMINATED','STOPPING'):
        phase('stopping','家庭出口已回到 Akamai，正在关闭 GCP 主机')
        request_power('stop')
    if vm['status']!='TERMINATED':wait_state('TERMINATED')
    close_stats('panel_stop')
    phase('stopped','GCP 已关闭，家庭出口使用原始 Akamai')


def renew_lease(expected):
    if type(expected) is not int or not ACTION_LOCK.acquire(timeout=12):
        return False
    try:
        if not POLICY.renew(vm_state(), expected):
            return False
        with STATE_LOCK:
            JOB.update(action='renew',busy=False,error=None,timeline=[])
        phase('renewed','已续期 1 小时，空闲保护仍然生效')
        return True
    finally:
        ACTION_LOCK.release()


def run_action(action):
    try:
        if action=='start':
            phase('starting','正在启动台湾 edge-tw')
            vm=vm_state()
            if vm['status']=='TERMINATED':request_power('start')
            elif vm['status']!='RUNNING':raise RuntimeError('主机当前状态不支持启动')
            vm=wait_state('RUNNING')
            ip=vm_ip(vm)
            if not ip:raise RuntimeError('没有可用的临时公网 IP')
            phase('waiting_proxy','等待台湾代理就绪')
            wait_proxy(ip)
            refresh_stats(vm)
            if FALLBACK_REQUESTED.is_set():raise InterruptedError()
            phase('activating','正在切换 OpenWrt 至台湾 edge-tw')
            router_call('activate',ip)
            if FALLBACK_REQUESTED.is_set():raise InterruptedError()
            phase('ready','已切换至台湾 edge-tw，出口自检通过')
        elif action=='stop':
            stop_safely()
        else:
            restore_router()
            phase('akamai','已手动切回原始 Akamai；主机电源状态不变')
    except InterruptedError:
        try:
            restore_router()
            phase('akamai','已响应应急请求，切回原始 Akamai；可再关闭主机')
        except Exception:phase('error','应急回退未确认，请使用手动回滚脚本','router_fallback_failed')
    except Exception:
        if action=='start':
            try:
                restore_router()
                vm=vm_state()
                if vm['status'] in ('RUNNING','STAGING'):
                    if vm['status']=='RUNNING':refresh_stats(vm,final=True)
                    close_stats('panel_stop')
                    request_power('stop');wait_state('TERMINATED')
            except Exception:pass
        phase('error','联动未完成，请检查当前出口；关机前必须确认 Akamai 回退成功','operation_failed')
    finally:
        with STATE_LOCK:JOB['busy']=False
        ACTION_LOCK.release()

def begin_job(action):
    global FALLBACK_QUEUED
    acquired=ACTION_LOCK.acquire(blocking=False)
    if not acquired and action!='fallback':
        with STATE_LOCK: polling=not JOB['busy']
        if polling:acquired=ACTION_LOCK.acquire(timeout=12)
    if not acquired:
        if action=='fallback':
            FALLBACK_REQUESTED.set()
            with STATE_LOCK:
                if not FALLBACK_QUEUED:
                    FALLBACK_QUEUED=True
                    threading.Thread(target=queued_fallback,daemon=True).start()
            return True
        return False
    FALLBACK_REQUESTED.clear()
    with STATE_LOCK:
        JOB.update(id=str(time.time_ns()),action=action,phase='queued',message='正在准备联动',busy=True,error=None,timeline=[])
    threading.Thread(target=run_action,args=(action,),daemon=True).start()
    return True

def queued_fallback():
    global FALLBACK_QUEUED
    # A request arriving during a short watchdog poll must never be lost.
    ACTION_LOCK.acquire()
    FALLBACK_REQUESTED.clear()
    with STATE_LOCK:
        FALLBACK_QUEUED=False
        JOB.update(id=str(time.time_ns()),action='fallback',phase='queued',message='正在执行应急回退',busy=True,error=None,timeline=[])
    run_action('fallback')

def enforce(vm, sample):
    reason=POLICY.tick(vm,sample)
    if not reason:
        return False
    label='运行时间到期' if reason=='deadline' else '近 30 分钟流量低于 50 MB'
    with STATE_LOCK:
        JOB.update(action='auto_'+reason,busy=True,error=None,timeline=[])
    phase('auto_'+reason,label+'，正在安全关机')
    try:
        stop_safely(start_time(vm))
        phase('stopped',label+'，已切回 Akamai 并关闭 GCP')
    except Exception:
        phase('error','自动关机未确认，正在重试，请检查路由及主机','auto_stop_failed')
        if time.monotonic() >= getattr(enforce,'next_alert',0):
            enforce.next_alert=time.monotonic()+900
            bark('GCP 自动关机未确认','请检查 Akamai 回退及主机状态。面板会继续巡检。')
    return True


def watchdog():
    while True:
        if ACTION_LOCK.acquire(blocking=False):
            try:
                vm=vm_state()
                handled=False
                if vm['status']=='RUNNING':
                    handled=enforce(vm,refresh_stats(vm))
                elif vm['status'] in ('STOPPING','TERMINATED','SUSPENDED','SUSPENDING'):
                    close_stats('watchdog_detected',vm.get('lastStopTimestamp'))
                router=None if handled else router_call('status')
                if router and router['gcp_mode']:
                    if vm['status'] in ('STOPPING','TERMINATED','SUSPENDED','SUSPENDING'):
                        with STATE_LOCK:JOB.update(action='watchdog',busy=True,error=None,timeline=[])
                        phase('watchdog_fallback','检测到 GCP 已停止，正在自动回退')
                        restore_router();phase('akamai','已自动切回原始 Akamai')
                    elif vm['status']=='RUNNING' and vm_ip(vm)!=router['gcp_ip']:
                        with STATE_LOCK:JOB.update(action='watchdog',busy=True,error=None,timeline=[])
                        FALLBACK_REQUESTED.clear()
                        phase('watchdog_update','检测到临时 IP 变化，正在更新路由器')
                        try:
                            ip=vm_ip(vm);wait_proxy(ip);router_call('activate',ip)
                            phase('ready','动态 IP 已更新，台湾出口自检通过')
                        except Exception:
                            restore_router();phase('akamai','IP 更新失败，已回退原始 Akamai')
            except Exception:
                # Preserve the last known state and report freshness in the UI.
                with STATE_LOCK:ROUTER['poll_error']=True
            finally:
                with STATE_LOCK:JOB['busy']=False
                ACTION_LOCK.release()
        time.sleep(30)

def compute(path, method='GET'):
    with AUTH_LOCK:
        if not CREDS.valid:
            CREDS.refresh(AuthRequest())
        token = CREDS.token
    request = Request(API+path, data=b'{}' if method=='POST' else None, method=method,
                      headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
    try:
        with urlopen(request, timeout=20) as response:
            return json.load(response)
    except HTTPError as error:
        # Never include a full upstream response in errors or journals.
        raise RuntimeError('GCP API HTTP '+str(error.code)) from None

def status():
    vm = compute(VM_PATH)
    access = vm['networkInterfaces'][0].get('accessConfigs',[{}])[0]
    ip = access.get('natIP','')
    operation = None
    if LATEST:
        raw = compute('/zones/'+META['zone']+'/operations/'+LATEST)
        operation = {'name':LATEST,'status':raw['status'],'errors':[x.get('code','UNKNOWN') for x in raw.get('error',{}).get('errors',[])]}
    with STATE_LOCK:
        route=copy.deepcopy(ROUTER);job=copy.deepcopy(JOB)
    return {'name':vm['name'],'zone':META['zone'],'region':META['zone'][:-2],
            'machine_type':vm['machineType'].split('/')[-1], 'network_tier':access.get('networkTier','UNKNOWN'),
            'status':vm['status'],'ip':ip,'links':{},
            'csrf':CSRF,'operation':operation,'protection':POLICY.status(vm),'router':route,'job':job,'checked_at':stamp()}

class Handler(BaseHTTPRequestHandler):
    server_version = 'GCPPanel'
    sys_version = ''
    def log_message(self, *_):
        pass
    def allowed(self):
        return self.headers.get('Host') == f'{BIND}:{PORT}' and ipaddress.ip_address(self.client_address[0]) in ipaddress.ip_network('100.64.0.0/10')
    def send(self, code, payload, html=False):
        body = payload.encode() if html else json.dumps(payload,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type','text/html; charset=utf-8' if html else 'application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store, max-age=0')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        if not self.allowed():
            return self.send(403,{'error':'仅限 Tailscale 内网访问'})
        try:
            if self.path == '/':
                return self.send(200,ROOT.joinpath('index.html').read_text(),True)
            if self.path == '/api/status':
                return self.send(200,status())
            if self.path == '/api/stats':
                return self.send(200,stats_snapshot())
            if self.path == '/api/router':
                with STATE_LOCK: data={'router':copy.deepcopy(ROUTER),'job':copy.deepcopy(JOB),'csrf':CSRF}
                return self.send(200,data)
            return self.send(404,{'error':'Not found'})
        except Exception:
            return self.send(502,{'error':'无法读取 GCP 状态，请稍后重试或检查服务日志。'})
    def do_POST(self):
        if not self.allowed() or self.headers.get('Origin') != ORIGIN or not secrets.compare_digest(self.headers.get('X-Panel-Token',''),CSRF):
            return self.send(403,{'error':'请求验证失败，请刷新页面'})
        if self.path != '/api/action':
            return self.send(404,{'error':'Not found'})
        try:
            length = int(self.headers.get('Content-Length','0'))
            if not 0 < length <= 256 or self.headers.get('Content-Type') != 'application/json':
                return self.send(400,{'error':'Invalid request'})
            payload = json.loads(self.rfile.read(length))
            action = payload.get('action')
            if action == 'renew':
                if not renew_lease(payload.get('until')):
                    return self.send(409,{'error':'续期失败，主机忙碌、已到期或时间已更新，请刷新'})
                return self.send(200,{'accepted':True,'action':action})
            if action not in ('start','stop','fallback'):
                return self.send(400,{'error':'Unknown action'})
            if not begin_job(action):
                return self.send(409,{'error':'联动正在进行，请等待完成'})
            self.send(202,{'accepted':True,'action':action})
        except Exception:
            self.send(502,{'error':'GCP 操作失败，请刷新状态后重试'})

class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 16

if __name__ == '__main__':
    threading.Thread(target=watchdog,daemon=True).start()
    print('GCP panel listening on '+ORIGIN,flush=True)
    Server((BIND,PORT),Handler).serve_forever()
