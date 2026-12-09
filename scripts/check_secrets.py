#!/usr/bin/env python3
"""Fail closed on deployment identities and obvious credential material."""
import ipaddress,pathlib,re,subprocess,sys
ROOT=pathlib.Path(__file__).resolve().parents[1]

def findings(paths):
    problems=[]
    for path in paths:
        try:text=path.read_text()
        except UnicodeDecodeError:
            problems.append((path,'binary-not-allowed'));continue
        rules={
            'private-key':r'-----BEGIN (?:[A-Z ]+)?PRIVATE KEY-----',
            'real-auth-identifier':r'(?i)\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b',
            'billing-identifier':r'\b[A-F0-9]{6}-[A-F0-9]{6}-[A-F0-9]{6}\b',
            'service-account-document':r'"type"\s*:\s*"service_account"',
            'ssh-key-content':r'\bssh-(?:ed25519|rsa)\s+[A-Za-z0-9+/=]{40,}',
            'cookie-dump':r'(?im)^\s*set-cookie\s*:',
        }
        for name,pattern in rules.items():
            if re.search(pattern,text):problems.append((path,name))
        for match in re.finditer(r'\b(?:\d{1,3}\.){3}\d{1,3}\b',text):
            value=match.group()
            try:ipaddress.IPv4Address(value)
            except ValueError:continue
            if value in {'0.0.0.0','127.0.0.1','1.1.1.1','100.64.0.0'}:continue
            if value.startswith(('203.0.113.','198.51.100.','192.0.2.')):continue
            problems.append((path,'deployment-ip'))
        for m in re.finditer(r'''(?i)["'](?:password|secret|private_key|uuid)["']\s*:\s*["']([^"']+)["']''',text):
            if not (m.group(1).startswith('<') and m.group(1).endswith('>')):problems.append((path,'literal-auth-value'))
        for m in re.finditer(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}',text):
            if not m.group().endswith('@users.noreply.github.com'):problems.append((path,'personal-email'))
    return problems

def tracked_paths():
    result=subprocess.run(['git','ls-files','-z'],cwd=ROOT,capture_output=True)
    if result.returncode==0 and result.stdout:return [ROOT/x.decode() for x in result.stdout.split(b'\0') if x]
    return [p for p in ROOT.rglob('*') if p.is_file() and not any(x in p.parts for x in ('.git','build','local','__pycache__','audit'))]

if __name__=='__main__':
    errors=findings(tracked_paths())
    for path,kind in errors:print(str(path.relative_to(ROOT))+': '+kind)
    print('Sensitive-content findings:',len(errors))
    sys.exit(bool(errors))
