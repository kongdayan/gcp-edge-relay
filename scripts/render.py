#!/usr/bin/env python3
"""Render deployment identities into a private staging tree; never print values."""
import argparse,ipaddress,json,os,pathlib,re,shutil

ROOT=pathlib.Path(__file__).resolve().parents[1]
REQUIRED={'PANEL_TAILSCALE_IP','OPENWRT_TAILSCALE_IP','AKAMAI_PUBLIC_IP','PROJECT_ID','INSTANCE_NAME','ZONE','BASELINE_DIR'}

def render(settings,output):
    if set(settings)!=REQUIRED:raise ValueError('Deployment settings must match the example schema')
    for k,v in settings.items():
        if not isinstance(v,str) or not v or '<' in v or '>' in v or '\n' in v or '"' in v or "'" in v or '`' in v or '$' in v or ';' in v:
            raise ValueError('Invalid or unresolved deployment setting')
    for k in ['PANEL_TAILSCALE_IP','OPENWRT_TAILSCALE_IP']:
        if ipaddress.IPv4Address(settings[k]) not in ipaddress.IPv4Network('100.64.0.0/10'):raise ValueError('Management listeners and destinations must use Tailscale')
    if not ipaddress.IPv4Address(settings['AKAMAI_PUBLIC_IP']).is_global:raise ValueError('Fallback endpoint must be a public address')
    for k in ['PROJECT_ID','INSTANCE_NAME','ZONE']:
        if not re.fullmatch(r'[a-z][a-z0-9-]{2,62}',settings[k]):raise ValueError('Invalid cloud resource name')
    if not re.fullmatch(r'/etc/sing-box/baseline-[a-zA-Z0-9-]+',settings['BASELINE_DIR']):raise ValueError('Baseline must remain in the protected sing-box directory')
    output=pathlib.Path(output).resolve()
    if output==ROOT or ROOT in output.parents and not (ROOT/'build') in [output,*output.parents]:raise ValueError('Render only outside source or under ignored build/')
    output.mkdir(mode=0o700,parents=True,exist_ok=True);os.chmod(output,0o700)
    for folder in ['panel','openwrt','gcp-vm','akamai']:
        for src in (ROOT/folder).rglob('*'):
            if not src.is_file() or '__pycache__' in src.parts:continue
            data=src.read_text()
            for k,v in settings.items():data=data.replace('__'+k+'__',v)
            if re.search(r'__[A-Z][A-Z0-9_]+__',data):raise ValueError('Unresolved render token')
            target=output/src.relative_to(ROOT);target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            target.write_text(data);target.chmod(0o600)
    return output

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--settings',required=True);p.add_argument('--output',required=True);a=p.parse_args()
    os.umask(0o077)
    render(json.loads(pathlib.Path(a.settings).read_text()),a.output)
    print('Private deployment bundle rendered; no setting values logged')
