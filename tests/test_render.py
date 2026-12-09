import importlib.util,json,pathlib,tempfile
ROOT=pathlib.Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('render',ROOT/'scripts/render.py');r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)
settings={'PANEL_TAILSCALE_IP':'.'.join(map(str,[100,64,1,2])),'OPENWRT_TAILSCALE_IP':'.'.join(map(str,[100,64,1,3])),'AKAMAI_PUBLIC_IP':'.'.join(map(str,[8,8,8,8])),'PROJECT_ID':'example-relay-project','INSTANCE_NAME':'edge-tw','ZONE':'asia-east1-b','BASELINE_DIR':'/etc/sing-box/baseline-example'}
with tempfile.TemporaryDirectory() as temporary:
    output=r.render(settings,pathlib.Path(temporary)/'bundle')
    assert output.stat().st_mode&0o777==0o700
    assert not any('__PANEL_TAILSCALE_IP__' in p.read_text() for p in output.rglob('*') if p.is_file())
    bad=dict(settings);bad['PANEL_TAILSCALE_IP']='0.0.0.0'
    try:r.render(bad,pathlib.Path(temporary)/'unsafe')
    except ValueError:pass
    else:raise AssertionError('Public listener accepted')
    bad=dict(settings);bad['PROJECT_ID']='x; touch /tmp/unwanted'
    try:r.render(bad,pathlib.Path(temporary)/'unsafe')
    except ValueError:pass
    else:raise AssertionError('Shell metacharacters accepted')
print('PASS: private render, unresolved-token checks, listener and command-injection validation')
