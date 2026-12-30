"""Standalone offline checks. Substitute failing I/O hooks for every live backend."""
from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image

ENGINE = Path(__file__).resolve().parents[1] / 'Engine'
sys.path.insert(0, str(ENGINE))

import desktop_api
import dw
import hardware
import library
import optics
import palette


class Workbench(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.history = self.tmp / 'archive'
        self.out = self.tmp / '成果'
        self.out.mkdir()
        self.addCleanup(setattr, palette, '_root', palette._root)
        self.addCleanup(setattr, library, 'BOOK', library.BOOK)

        def avoid(*args, **kw):
            raise AssertionError("no device access in this test")

        def idle_only(action, *args, **kw):
            if action not in ('status', 'close'):
                avoid()
            return {'opened': False, 'recording': False}

        for obj, name, fn in (
            (hardware, 'ports', avoid),
            (hardware.Device, 'connect', avoid),
            (hardware.Device, 'send', avoid),
            (hardware.Device, 'play', avoid),
            (hardware.Device, 'native', avoid),
            (hardware.Device, 'probe', avoid),
            (optics, 'devices', avoid),
            (optics, 'camera', idle_only),
        ):
            mock = patch.object(obj, name, fn)
            mock.start()
            self.addCleanup(mock.stop)
        self.engine = desktop_api.Desktop(self.history, self.out)
        self.addCleanup(self.engine.close)

    def api(self, op, **kwargs):
        return self.engine.call('mcp_call', {'name': 'epd_' + op, 'arguments': kwargs})

    def run_offline(self, kind, **kwargs):
        rev = self.api('document')['rev']
        plan = self.api('plan', kind=kind, rev=rev, **kwargs)
        self.assertFalse(plan['hardware'])
        self.assertNotIn('confirmToken', plan)
        row = self.api('run', kind=kind, rev=rev, mode='offline', **kwargs)
        deadline = time.monotonic() + 10
        while self.api('status')['active']:
            if time.monotonic() > deadline:
                self.fail('offline job timed out')
            time.sleep(0.02)
        record = self.api('result', id=row['id'])
        self.assertEqual(record['status'], 'compiled', record.get('error'))
        self.assertEqual(record['done'], 0)
        self.assertEqual(record['mode'], 'offline')
        self.assertIsNone(record['device'])
        self.assertNotIn('receipt', record)
        self.assertEqual(record['source'], 'MCP')
        return record

    def test_initial_workspace(self):
        status = self.api('status')
        self.assertIsNone(status['model'])
        self.assertIsNone(status['device'])
        self.assertEqual(status['edition'], 'community')
        self.assertFalse(self.api('history'))
        self.assertFalse(self.api('versions'))
        self.assertEqual(self.api('library')['total'], 0)
        self.assertFalse(self.api('pending')['items'])
        doc = self.api('document')
        self.assertFalse(doc['camera']['desktopCalibrated'])
        self.assertFalse(doc['camera']['serial'])
        self.assertEqual(self.api('point', x=0, y=0)['path'][0]['code'], 3)
        with self.assertRaises(ValueError):
            self.api('point', x=0, y=0, batch=-1)

    def test_default_groups_and_drafts(self):
        row = self.run_offline('groups')
        self.assertEqual(row['scans'], 12)
        self.assertEqual(self.run_offline('advanced')['scans'], 14)
        self.assertEqual(len(self.api('history')), 2)
        self.assertEqual(len(self.api('history', limit=1)), 1)
        self.api('patch', rev=0, name='changed')
        with self.assertRaises(ValueError):
            self.api('patch', rev=0, name='stale')
        self.assertEqual(self.engine.call('document', {})['project']['name'], 'changed')
        self.api('load_run', id=row['id'], rev=1)
        self.assertEqual(self.api('document')['project']['name'], row['title'])
        self.assertEqual(len(self.api('versions')), 2)
        self.assertEqual(self.api('restore', rev=2, id=self.api('versions')[-1])['rev'], 3)
        self.assertEqual(self.api('document')['project']['name'], 'changed')

    def test_real_gui_mcp_wire_match(self):
        preview = self.api('sweep', group=0, phase=0, values=[1, 3, 5], balance=2)
        self.assertEqual(self.api('document')['rev'], 0)
        self.engine.call('save', {'key': 'project', 'value': preview, 'rev': 0})
        gui = self.engine.call('plan', dict(kind='groups', rev=1))
        cli = self.api('plan', kind='groups', rev=1)
        self.assertEqual(cli['wireSha256'], gui['wireSha256'])
        raw = base64.b64decode(self.api('download', kind='groups')['data'])
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            self.assertIsNone(archive.testzip())
            packet = archive.read('01.dw1')
            self.assertEqual(set(json.loads(archive.read('document.json'))), {'rev', 'project'})
        self.assertEqual(library.sha(packet), cli['wireSha256'])
        restored = library.unpack_wire(packet)
        self.assertEqual(dw.compile_program(restored)[0], packet)
        with self.assertRaises(ValueError):
            library.unpack_wire(packet + b'X')

    def test_previews_and_unavailable_hardware(self):
        result = self.api('motion_build', frames=5)
        summary = result['summary']
        self.assertTrue(summary['previewOnly'])
        self.assertFalse(summary['streamable'])
        self.run_offline('motion', motionHash=summary['wireSha256'])
        with self.assertRaises(ValueError):
            self.api('run', mode='hardware', kind='motion', rev=0)
        archive = base64.b64decode(self.api('download', kind='movie')['data'])
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            self.assertTrue(json.loads(z.read('manifest.json'))['previewOnly'])
            self.assertIsNone(z.testzip())
        self.assertFalse(self.api('pending')['items'])

    def test_camera_settings_start_empty(self):
        camera = self.api('document')['camera']
        self.assertEqual(camera['corners'], [])
        self.api('save', rev=0, key='camera', value={'fps': 30})
        with self.assertRaises(ValueError):
            self.api('save', rev=1, key='camera', value={'desktopCalibrated': True, 'corners': []})
        self.assertFalse(self.api('document')['camera']['desktopCalibrated'])

    def test_camera_mode_changes_require_fresh_calibration(self):
        corners = [[250, 120], [960, 120], [960, 830], [250, 830]]
        def update(**patch):
            self.api('save', rev=self.api('document')['rev'], key='camera', value=patch)
            return self.api('document')['camera']
        for patch in (dict(fps=30), dict(serial='test-camera'), dict(zoom=1.25)):
            self.assertTrue(update(corners=corners, desktopCalibrated=True)['desktopCalibrated'])
            self.assertTrue(update(formed=4)['desktopCalibrated'])
            with self.assertRaisesRegex(ValueError, '重新取景'):
                update(**patch, corners=corners, desktopCalibrated=True)
            cfg = update(**patch)
            self.assertFalse(cfg['desktopCalibrated'])
            self.assertEqual(cfg['corners'], [])
            self.assertEqual(cfg['white'], '')
        self.assertTrue(update(corners=corners, desktopCalibrated=True)['desktopCalibrated'])

    def test_camera_fps_requires_integer(self):
        with self.assertRaises(ValueError):
            self.api('save', rev=0, key='camera', value={'fps': 30.0})

    def test_logical_tables_and_user_override(self):
        modes = self.api('palette_catalog')['modes']
        self.assertEqual(len(modes), 4)
        for m in modes:
            self.assertEqual(m['source'], 'logical')
            self.assertFalse(m['calibrated'])
            grid = self.api('palette_table', mode=m['mode'])
            self.assertTrue(all(set(v) == {'code','rgb'} for v in grid['rows']))
            self.assertEqual(len(grid['rows']), 6 if m['bits']==4 else 48)
        self.assertFalse((self.out / 'palettes').exists())
        rows = [dict(code=i, rgb=[i, 4, 40]) for i in (0, 1, 2, 3, 5, 6)]
        self.assertEqual(self.api('palette_set', mode='e6n4', rows=rows)['source'], 'user')
        with self.assertRaises(ValueError):
            self.api('palette_set', mode='e6n4', rows=rows)
        self.assertEqual(self.api('palette_table', mode='e6n4', code=2)['rows'][0]['rgb'], [2, 4, 40])
        token = self.api('palette_build', type='chart', mode='e6n4')['token']
        self.run_offline('image', imageToken=token)

    def test_user_48_codes_are_applied_to_upload_export_and_preflight(self):
        for key, codes in [('e6q6', list(range(16,64))), ('e6f6', [i for i in range(64) if i%4 != 0])]:
            old = self.api("palette_build",mode=key,type="chart")["token"]
            custom = [{"code":i,"rgb":[i*3,64+i,192-i]} for i in reversed(codes)]
            table = self.api('palette_set',mode=key,rows=custom)
            self.assertEqual([v['code'] for v in table['rows']],codes)
            with self.assertRaises(ValueError):
                self.api('download',kind='image-'+old)
            with self.assertRaises(ValueError):
                self.api('plan',kind='image',rev=0,imageToken=old)
            new = self.api('palette_build', mode=key,type='chart')
            raw = base64.b64decode(self.api('download',kind='image-'+new['token'])['data'])
            self.assertEqual(set(palette.unpack(raw,key)),set(codes))
            name = self.api('upload',ext='bin',data=base64.b64encode(raw).decode())['file']
            self.assertEqual(self.api('palette_build',mode=key,type='bin',file=name)['token'],new['token'])
            self.run_offline('image',imageToken=new['token'])
            with self.assertRaises(ValueError):
                name = self.api('upload',ext='bin',data=base64.b64encode(bytes(43200)).decode())['file']
                self.api('palette_build',mode=key,type='bin',file=name)

    def test_local_assets_and_frames(self):
        img = Image.new('RGB', (240, 240), 'white')
        blob = io.BytesIO()
        img.save(blob, format='JPEG')
        encoded = base64.b64encode(blob.getvalue()).decode()
        name = self.api('upload', ext='jpg', data=encoded)['file']
        self.assertEqual(self.api('asset', name=name)['data'], encoded)
        with self.assertRaises(ValueError):
            self.api('asset', name='../outside.jpg')
        with self.assertRaises(ValueError):
            self.api('measure', file=name)
        rid = self.run_offline('groups')['id']
        path = self.history / 'runs' / rid / '01' / 'frames'
        path.mkdir()
        (path / '000007.jpg').write_bytes(blob.getvalue())
        self.assertEqual(self.api('evidence', run=rid, batch=1, frame=7)['data'], encoded)
        with self.assertRaises(ValueError):
            self.api('evidence', run=rid, batch=1, frame=8)
        (path / '000008.jpg').write_bytes(b'not a jpeg')
        with self.assertRaises(ValueError):
            self.api('evidence', run=rid, batch=1, frame=8)
        raw = base64.b64decode(self.api('download', kind=rid)['data'])
        with zipfile.ZipFile(io.BytesIO(raw)) as a:
            self.assertFalse(any('frames/' in n for n in a.namelist()))

    def test_optional_user_catalog(self):
        p = self.api('document')['advanced']
        payload, meta = dw.compile_program(p)
        checksum = library.sha(payload)
        index = {
            'summary': {},
            'categories': {},
            'entries': [
                dict(
                    id='demo',
                    name='my-template',
                    type='dw',
                    segments=1,
                    ram=24,
                    category='demo',
                    search='demo',
                )
            ],
        }
        card = {'packets': [{'dw': 'DW1', 'sha256': checksum, 'fnv': meta['fnv']}]}
        with zipfile.ZipFile(self.out / 'catalog.zip', 'x') as z:
            z.writestr('index.json', json.dumps(index))
            z.writestr('cards/demo.json', json.dumps(card))
            z.writestr('packets/' + checksum + '.dw', payload)
        self.assertEqual(self.api('library')['total'], 1)
        self.assertEqual(self.api('record', id='demo')['name'], 'my-template')
        self.assertEqual(self.api('snapshot', id='demo', scan=1)['total'], meta['scans'])
        self.assertEqual(self.api('open_record', id='demo', rev=0)['rev'], 1)
        self.assertEqual(self.api('plan', kind='advanced')['wireSha256'], checksum)
        with self.assertRaises(ValueError):
            self.api('plan', kind='library', id='demo', rev=1)
        raw = base64.b64decode(self.api('download', kind='lib-demo')['data'])
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            self.assertEqual(z.read('packets/01.dw1'), payload)

    def test_unknown_tools_rejected(self):
        with self.assertRaises(ValueError):
            self.api('arbitrary')
        with self.assertRaises(ValueError):
            self.api('status', unknown=True)
        with self.assertRaises(ValueError):
            self.api('run', kind='groups', mode='offline', rev=0, capture=True)
        with self.assertRaises(ValueError):
            self.api('plan', kind='advanced', only=0, rev=0)


class Bridge(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.arc = self.base / '试验归档'
        self.out = self.base / '结果'
        self.args = [
            sys.executable,
            '-I',
            '-B',
            '-X',
            'utf8',
            str(ENGINE / 'bridge.py'),
            '--data',
            str(self.arc),
            '--results',
            str(self.out),
        ]

    def launch(self):
        p = subprocess.Popen(
            self.args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding='utf8',
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )

        def close():
            if not p.stdin.closed:
                p.stdin.close()
            p.wait(timeout=20)
            p.stdout.close()
            p.stderr.close()

        self.addCleanup(close)
        return p

    def once(self, p, op, args=None):
        p.stdin.write(json.dumps(dict(id=1, op=op, args=args or {})) + '\n')
        p.stdin.flush()
        response = json.loads(p.stdout.readline())
        self.assertTrue(response['ok'], response)
        return response['result']

    def reject(self):
        q = subprocess.run(
            self.args,
            input=b'',
            capture_output=True,
            timeout=20,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        self.assertNotEqual(q.returncode, 0)
        self.assertTrue(q.stderr)

    def test_clean_and_reopen(self):
        self.out.mkdir()
        preserved = self.out / 'existing.txt'
        preserved.write_bytes(b'keep this user file')
        p = self.launch()
        self.assertEqual(self.once(p, 'document')['rev'], 0)
        self.assertTrue((self.arc / '.hueleaf-community-archive').exists())
        self.assertTrue((self.out / '.hueleaf-community-results').exists())
        names = {v['name'] for v in self.once(p, 'mcp_list')['tools']}
        self.assertIn('epd_pending', names)
        self.assertIn('epd_solver_request', names)
        self.assertIn('epd_palette_set', names)
        self.assertEqual(self.once(p, 'patch', {'rev': 0, 'name': 'demo'})['rev'], 1)
        self.assertTrue(self.once(p, 'shutdown')['closed'])
        self.assertEqual(p.wait(timeout=20), 0)
        p = self.launch()
        self.assertEqual(
            self.once(p, 'mcp_call', dict(name='epd_document', arguments={}))['project']['name'], 'demo'
        )
        self.assertEqual(preserved.read_bytes(), b'keep this user file')

    def test_refuse_mixed_folders(self):
        for name in ('versions', 'runs', 'extensions'):
            (self.arc / name).mkdir(parents=True, exist_ok=True)
        self.reject()
        self.assertFalse((self.arc / '.hueleaf-community-archive').exists())
        self.assertFalse(self.out.exists())

    def test_refuse_archive_as_results(self):
        (self.out / 'versions').mkdir(parents=True)
        self.reject()
        self.assertFalse(self.arc.exists())
        self.assertFalse((self.out / '.hueleaf-community-results').exists())

    def test_exclusive(self):
        p = self.launch()
        self.once(p, 'status')
        self.reject()
        self.assertTrue(self.once(p, 'shutdown')['closed'])


if __name__ == '__main__':
    unittest.main()
