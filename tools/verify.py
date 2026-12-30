"""Check a built Community copy through stdio and off-screen WPF. Never sends a device request."""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zipfile


def expect(condition, test):
    if not condition:
        raise RuntimeError(test)


class Client:
    def __init__(self, binary, env, cwd):
        self.seq = 0
        self.proc = subprocess.Popen([str(binary)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, env=env, cwd=cwd,
                                     creationflags=subprocess.CREATE_NO_WINDOW)

    def rpc(self, method, params):
        self.seq += 1
        req = {'jsonrpc':'2.0', 'id':self.seq, 'method':method, 'params':params}
        self.proc.stdin.write(json.dumps(req,ensure_ascii=False).encode() + b'\n')
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError(self.proc.stderr.read(2048).decode(errors='replace'))
        msg = json.loads(line)
        expect(msg.get('id') == self.seq and 'result' in msg, str(msg.get('error')))
        return msg['result']

    def call(self, tool, *, reject=False, **args):
        reply = self.rpc('tools/call', {'name':'epd_' + tool,'arguments':args})
        body = reply['content'][0]['text']
        if reject:
            expect(reply['isError'], 'Expected rejection of ' + tool)
            return body
        if reply['isError']:
            raise RuntimeError(tool + ': ' + body)
        return json.loads(body)

    def __enter__(self):
        server = self.rpc('initialize', {'protocolVersion':'2025-11-25',
                          'capabilities':{}, 'clientInfo':{'name':'community-check','version':'1'}})
        expect(server['serverInfo']['name'] == 'hueleaf-epd-community', 'Wrong server')
        return self

    def __exit__(self, *args):
        self.proc.stdin.close()
        self.proc.wait(timeout=30)
        self.proc.stdout.close()
        self.proc.stderr.close()
        expect(self.proc.returncode == 0, 'MCP did not exit cleanly')


def verify(app, output):
    checks = []
    def check(condition, name):
        expect(condition, name)
        print('PASS', name, flush=True)
        checks.append(name)

    env = dict(os.environ, HUELEAF_CE_HOME=str(output / 'workspace'))
    env.pop('HUELEAF_CE_CAMERA', None)
    env.pop('HUELEAF_CE_PYTHON', None)
    if (app / 'hostfxr.dll').is_file():
        env.update(DOTNET_ROOT=str(output / 'no-system-runtime'),
                   DOTNET_ROOT_X64=str(output / 'no-system-runtime'),
                   DOTNET_MULTILEVEL_LOOKUP='0', PATH=os.environ['SystemRoot'] + r'\System32')
    mcp = app / 'HueLeaf.Community.MCP.exe'
    gui = app / 'HueLeaf EPD Lab Community.exe'
    check(mcp.is_file() and gui.is_file(), 'Windows executables')
    ui = output / 'ui'
    completed = subprocess.run([gui, '--verify-ui', ui], env=env, cwd=output,
                               timeout=90, creationflags=subprocess.CREATE_NO_WINDOW)
    if completed.returncode:
        log = output / 'workspace/desktop.log'
        raise RuntimeError(log.read_text(encoding='utf-8')[-1500:] if log.exists() else 'Desktop startup failed')
    pages = json.loads((ui / 'windows.json').read_bytes())
    check(len(pages)==30 and all((ui / (item['name'] + '.png')).stat().st_size>1024 for item in pages),
          '15 WPF views at two sizes')
    with Client(mcp,env,output) as a, Client(mcp,env,output) as b:
        tools = a.rpc('tools/list', {})['tools']
        names = sorted(t['name'] for t in tools)
        (output / 'tools.json').write_text(json.dumps(tools, indent=2, ensure_ascii=False), encoding='utf-8')
        check(len(names)==len(set(names))==59 and all('epd_'+k in names for k in
              ['solver_request','solver_check','solver_apply','set_storage','pending','reconcile','palette_set']),
              '59 distinct tools and expected interfaces')
        s = a.call('status')
        check(s['edition']=='community' and not s['model'] and not s['device'] and not s['active'], 'Offline start')
        d = a.call('document')
        check(d['rev']==0 and b.call('document')['workspaceToken']==d['workspaceToken'] and not a.call('history'),
              'Fresh shared workspace')
        check(a.call('plan',kind='groups',rev=0)['scans']==12, 'Initial DW1 example')
        check(a.call('plan',kind='advanced',rev=0)['scans']==14, 'Initial multitrack example')
        sample = json.loads((app / 'examples/merge-hold.json').read_bytes())
        a.call('save', rev=0, key='project', value=sample)
        b.call('patch', rev=0, name='old', reject=True)
        check(b.call('document')['rev']==1, 'Concurrent revision rejection')
        req = a.call('solver_request',rev=1)
        src, dst = output/'request.json', output/'candidate.json'
        src.write_text(json.dumps(req,ensure_ascii=False), encoding='utf-8')
        subprocess.run([sys.executable,'-I','-B',app/'examples/solver.py',src,dst],cwd=output,check=True)
        c=json.loads(dst.read_bytes())
        report = b.call('solver_check',rev=1,candidate=c)
        check(report['scans']==8 and report['groups']==2 and not report['hardware'], 'External candidate compile')
        b.call('solver_apply',rev=1,candidate=c,candidateSha256='0'*64,confirm=True,reject=True)
        b.call('solver_apply',rev=1,candidate=c,candidateSha256=report['candidateSha256'],confirm=True)
        check(a.call('document')['rev']==2 and not a.call('history'), 'Explicit apply without running')
        offline=a.call('run',rev=2,kind='groups',mode='offline')
        for _ in range(150):
            if not b.call('status')['active']:
                break
            time.sleep(.1)
        archive=b.call('result',id=offline['id'])
        check(archive['status']=='compiled' and archive['done']==0 and archive['scans']==8,'Offline archive only')
        z = b.call('export_result',kind='groups')
        with zipfile.ZipFile(z['file']) as f:
            raw = f.read('01.dw1')
            check(f.testzip() is None and hashlib.sha256(raw).hexdigest()==report['batches'][0]['sha256'],
                  'Exported packet equals checked candidate')
        p=a.call('palette_build',mode='e6n4',type='chart',page=0,repeat=0)
        check(len(base64.b64decode(a.call('download',kind='image-'+p['token'])['data']))==28800,'Native image encoding')
        for mode,n in (('e6n4',6),('e6f4',6),('e6q6',48),('e6f6',48)):
            table=a.call('palette_table',mode=mode)
            check(len(table['rows'])==n, mode+' palette size')
        check(not a.call('model_list')['items'], 'Empty model library')
        a.call('predict',slots='333',reject=True)
        training=a.call('training_sample')
        known=b.call('model_train',data=training['data'],name='CLI example')
        summary=known['report']
        check(summary['labelSource']=='synthetic' and summary['testSamples']>0
              and summary['trainTrajectories']+summary['testTrajectories']==summary['trajectories'],
              'Grouped synthetic holdout')
        key=known['model']['id']
        model=a.call('model_export',id=key)
        slots='3'*16
        first=a.call('predict',slots=slots,id=key)
        check(first['scans']==16 and first['hardware'] is False and first['predictedOnly'],'Offline inference')
        b.call('model_remove',id=key,confirm=True)
        check(not a.call('model_list')['items'],'Model uninstall')
        a.call('model_import',data=training['data'],reject=True)
        check(not a.call('model_list')['items'],'Invalid input leaves state unchanged')
        a.call('model_import',data=model['data'],sha256=key)
        second=b.call('predict',slots=slots,id=key)
        check(second['lab']==first['lab'],'Reimport preserves every prediction')
        b.call('model_select',id='')
        a.call('predict',slots=slots,reject=True)
        b.call('model_select',id=key)
        repeat=a.call('model_evaluate',id=key,data=training['data'])
        check(abs(repeat['meanDE']-summary['meanDE'])<1.e-10,'Re-evaluate held-out groups')
        old=b.call('storage')
        folders=dict(results=str(output/'独立成果'),archive=str(output/'独立归档'))
        b.call('set_storage',**folders,confirm=False,reject=True)
        b.call('set_storage',**folders,confirm=True)
        a.call('storage')
        a.call('patch',rev=0,name='stale',reject=True)
        check(a.call('document')['rev']==0 and not a.call('history') and not a.call('model_list')['items'],'Workspace change invalidates stale client')
        a.call('patch',rev=0,name='工作区 B')
        check(b.call('document')['project']['name']=='工作区 B','New workspace round trip')
        b.call('set_storage',results=old['results'],archive=old['archive'],confirm=True)
        check(b.call('document')['rev']==2 and len(b.call('history'))==1 and len(b.call('results')['items'])==1,
              'Switch back restores data without moving files')
    time.sleep(9)
    with Client(mcp,env,output) as c:
        check(c.call('document')['rev']==2 and c.call('storage')['archive']==old['archive'], 'Persisted restart')
        check(c.call('model_list')['active']==key and c.call('predict',slots=slots)['lab']==first['lab'],
              'Active model persisted')
        c.call('model_remove',id=key,confirm=True)
        check(c.call('model_list')['active'] is None and not list((output/'workspace/Archive/models').glob('*.hlmodel')),
              'No model after removal')
    (output/'checks.json').write_text(json.dumps(checks, indent=2), encoding='utf-8')
    print(f'{len(checks)} checks passed')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('app',type=Path)
    p.add_argument('--report',type=Path,help='New folder in which to retain the temporary workspace and test logs')
    args=p.parse_args()
    if sys.platform!='win32':
        p.error('This verification runs a Windows desktop build.')
    app=args.app.resolve()
    if args.report:
        folder=args.report.resolve()
        folder.mkdir(parents=True,exist_ok=False)
        verify(app,folder)
    else:
        with tempfile.TemporaryDirectory(prefix='hueleaf-check-') as tmp:
            verify(app,Path(tmp).resolve())
            # Last client closes asynchronously and the idle broker releases its lock.
            time.sleep(9)


if __name__=='__main__':
    main()
