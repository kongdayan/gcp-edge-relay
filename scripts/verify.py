#!/usr/bin/env python3
import pathlib,py_compile,re,shutil,subprocess,sys,tempfile
ROOT=pathlib.Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as tmp:
    for i,p in enumerate(ROOT.rglob('*.py')):
        if any(x in p.parts for x in ('build','local','.git')):continue
        py_compile.compile(str(p),cfile=str(pathlib.Path(tmp)/(str(i)+'.pyc')),doraise=True)
    for p in ROOT.rglob('*'):
        if not p.is_file() or any(x in p.parts for x in ('build','local','.git','__pycache__')):continue
        if '.sh' in p.name:subprocess.run(['bash','-n',str(p)],check=True)
    js=re.search(r'<script>(.*?)</script>',(ROOT/'panel/index.html').read_text(),re.S).group(1)
    if not shutil.which('node'):raise RuntimeError('node is required for JavaScript syntax verification')
    subprocess.run(['node','--check','-'],input=js,text=True,check=True)
for test in ['test_stats_store.py','test_render.py','test_protection.py']:
    subprocess.run([sys.executable,str(ROOT/'tests'/test)],check=True,cwd=ROOT)
subprocess.run([sys.executable,str(ROOT/'scripts/check_secrets.py')],check=True,cwd=ROOT)
print('PASS: Python / shell / JavaScript syntax, durable counters, rendering and sensitive-content checks')
