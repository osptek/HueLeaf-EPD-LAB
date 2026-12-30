"""Synthetic serial peer. No sockets, serial port access or ADB in these tests."""
from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Engine"))

import desktop_api
import dw
import hardware
import palette
import library

SERIAL = "TEST-DEVICE-01"
PORT = "TEST-PORT"
FLAGS = "dashboard-v1 dashboard-ram24 dashboard-rect28 dashboard-stream-v1 dashboard-scans210 scan-timer-us mem-v1 stop-can image-v1 dashboard-raster-v2 stream-u1"


class Peer(hardware.Device):
    """Only the simulated transport and probes are overridden. Use real protocol parsers."""

    def __init__(self):
        super().__init__()
        self.info = dict(
            port=PORT,
            serial=SERIAL,
            firmware=hardware.IDENT,
            flags=[
                hardware.IDENT,
                *FLAGS.split(),
                'version=1.1.1',
                'elf=' + hardware.SUPPORTED_FIRMWARE['1.1.1'],
            ],
        )
        self.link = object()
        self.out = []
        self.low = False
        self.drop_pof = False
        self.after_probe = None
        self.wrong_bank = False
        self.omit_idle = False

    def probe(self):
        if self.after_probe:
            self.after_probe()
        return dict(
            stage="busy" if self.omit_idle and self.out else "idle",
            free=50 if self.low else 150000,
            largest=75000,
            dma_largest=8192,
        )

    def close(self):
        self.link = None
        self.info = None

    def send(self, data):
        self.out.append(bytes(data))

    def play(self, packets, log, stop, ram_mhz=24):
        self.packets = packets
        self.rate = ram_mhz
        return super().play(packets, log, stop, ram_mhz)

    def native(self, data, info, log, stop):
        self.packets = None
        self.image = info
        return super().native(data, info, log, stop)

    def lines(self, timeout, poll=None):
        if self.out[-1] == b'HLUT/1 GRID?\n':
            yield 'HLUT/1 GRID ready=1 gpio9=1 completed=99 last=01234567'
            return
        if self.packets is None:
            image = self.image
            for at in range(0, image['bytes'], 3072):
                yield f'HLUT/1 IREADY {at}'
            yield f"HLUT/1 ILOADED {image['format']} {image['fnv']}"
            yield 'HLUT/1 START e6 image'
            for stage in ('pre', 'ready', 'after'):
                yield f'HLUT/1 MEM stage={stage} free=164000 min=80000 largest=46000 dma=58000 dma_largest=6144 stack=4096'
            yield f"E6 IMAGE format={image['format']} bytes={image['bytes']} fnv={image['fnv']} scans=1 elapsed_us=23 status=ESP_OK"
            if not self.drop_pof:
                yield 'E6 POF: ESP_OK'
            yield 'HLUT/1 DONE e6 image ESP_OK'
            return
        multi = len(self.packets) > 1
        n = sum(p[5] for p in self.packets)
        name = 'stream' if multi else 'workbench'
        tag = 'STREAM' if multi else 'DASH'
        prefix = tag + ' ' if multi else tag + ' phase='
        if multi:
            for j, packet in enumerate(self.packets, 1):
                yield f'HLUT/1 SREADY {j}'
                for at in range(3072, len(packet), 3072):
                    yield f'HLUT/1 SCREDIT {j} {at}'
        else:
            data = self.packets[0]
            yield f'HLUT/1 DREADY {len(data)}'
            yield f'HLUT/1 DLOADED {dw.fnv(data):08x}'
        yield f'HLUT/1 START e6 {name}'
        if multi:
            yield f'E6 STREAM powered ram_mhz={self.rate} segments={len(self.packets)} total={n} units=2'
        else:
            yield f'E6 DASH phase=powered ram_mhz={self.rate} frames={n} pll={data[3]}'
        scan = 0
        for packet in self.packets:
            for row in library.unpack_wire(packet)['frames']:
                for _ in range(row['repeat']):
                    scan += 1
                    bank = (row['bank'] + int(self.wrong_bank)) % 8
                    yield f'E6 {tag} scan={scan} bank={bank} busy_us=2 start_us={scan*5} elapsed_us=4'
        yield f'E6 {prefix}stopped scans={n}/{n} elapsed_us={(n+1)*5}'
        if not self.drop_pof:
            yield 'E6 Fast POF: ESP_OK BUSY_N=1'
        yield f'HLUT/1 DONE e6 {name} ESP_OK'


class Protocol(unittest.TestCase):
    def setUp(self):
        now = tempfile.TemporaryDirectory()
        self.addCleanup(now.cleanup)
        self.folder = Path(now.name).resolve()
        self.engine = desktop_api.Desktop(self.folder / 'history', self.folder / 'results')
        self.app = self.engine.app
        self.addCleanup(self.engine.close)
        self.dev = Peer()
        self.app.device = self.dev
        self.usb = patch.object(hardware, 'ports', return_value=[dict(port=PORT, serial=SERIAL)])
        self.usb.start()
        self.addCleanup(self.usb.stop)

    def api(self, op, **args):
        return self.engine.call(op, args)

    def plan(self, kind='groups', **kw):
        a = dict(rev=self.app.doc['rev'], kind=kind, serial=SERIAL, **kw)
        count = len(self.dev.out)
        p = self.api('plan', **a)
        self.assertEqual(len(self.dev.out), count)
        return dict(a, mode='hardware', confirmToken=p['confirmToken'], wireSha256=p['wireSha256'])

    def run_job(self, a):
        r = self.api('run', **a)
        end = time.monotonic() + 10
        while self.app.active:
            if time.monotonic() > end:
                self.fail('worker timeout')
            time.sleep(0.02)
        return self.api('result', id=r['id'])

    def expect_verified(self, **kwargs):
        req = self.plan(**kwargs)
        out = self.run_job(req)
        self.assertEqual(out['status'], 'completed', out.get('error'))
        self.assertEqual(out['receipt']['status'], 'verified')
        self.assertEqual(out['receipt']['wireSha256'], req['wireSha256'])
        self.assertEqual(out['receipt']['scans'], out['done'])
        self.assertEqual(out['scans'], out['done'])
        self.assertEqual(self.api('pending')['items'], [])
        with self.assertRaises(ValueError):
            self.api('run', **req)
        return out

    def test_groups_multi_and_raster(self):
        self.assertEqual(self.expect_verified()['scans'], 12)
        self.assertEqual(self.expect_verified(kind='advanced')['scans'], 14)
        self.api('patch', rev=0, mode='abba')
        self.assertEqual(self.expect_verified()['count'], 6)
        obj = self.api('document')['advanced']
        obj['frames'] = [dict(bank=0, pixels=['30' * 120] * 240)]
        self.api('save', rev=1, key='advanced', value=obj)
        self.assertEqual(self.expect_verified(kind='advanced')['scans'], 1)

    def test_image(self):
        for mode in palette.FORMATS:
            blob = self.api('palette_build', type='chart', mode=mode)
            self.assertEqual(self.expect_verified(kind='image', imageToken=blob['token'])['scans'], 1)
        self.assertTrue(any(line.startswith(b'HLUT/1 IPLAY ') for line in self.dev.out))

    def test_image_codes_rejected_before_write(self):
        for mode in ("e6q6", "e6f6"):
            bad = min(set(range(1<<6))-set(palette._valid(mode)))
            raw = ((0x041041*bad).to_bytes(3, 'big')) * 14400
            info = {"mode":mode,"native":"image","format":palette.FORMATS[mode][0],
                    "bytes":len(raw),"fnv":f"{dw.fnv(raw):08x}"}
            with self.assertRaises(ValueError):
                self.dev.native(raw,info,lambda *a:None,self.app.cancel)
            self.assertEqual(self.dev.out,[])

    def test_custom_image_code_set_and_stale_preflight(self):
        for key,codes in (("e6q6",list(range(16,64))), ("e6f6",[x for x in range(64) if x%4])):
            old = self.api("palette_build",mode=key,type="chart")["token"]
            req = self.plan(kind="image",imageToken=old)
            previous = list(self.dev.out)
            rows = [dict(code=k,rgb=[k,2*k,4*k]) for k in codes]
            self.api("palette_set",mode=key,rows=rows)
            with self.assertRaises(ValueError):
                self.api("run",**req)
            with self.assertRaises(ValueError):
                self.plan(kind="image",imageToken=old)
            self.assertEqual(self.dev.out,previous)
            fresh = self.api("palette_build",mode=key,type="chart")
            self.assertEqual(set(v["code"] for v in fresh["histogram"]),set(codes))
            self.assertEqual(self.expect_verified(kind="image",imageToken=fresh["token"])["scans"],1)

    def test_motion(self):
        hold = self.api('motion_build', frames=4)['summary']
        self.assertTrue(hold['previewOnly'])
        with self.assertRaises(ValueError):
            self.plan(kind='motion', motionHash=hold['wireSha256'])
        q = self.api(
            'motion_build', frames=110, block=8, profile={'form': {'K': '0'}, 'exit': {'K': '2'}}
        )['summary']
        self.assertGreater(q['segments'], 1)
        with self.assertRaises(ValueError):
            self.plan(kind='motion', motionHash=hold['wireSha256'])
        self.expect_verified(kind='motion', motionHash=q['wireSha256'])
        self.assertTrue(any(line.startswith(b'HLUT/1 DSTREAM ') for line in self.dev.out))

    def test_stop_revokes_pending_confirmation(self):
        req = self.plan()
        stop = self.api('mcp_call', name='epd_stop', arguments={})
        self.assertTrue(stop['requested'])
        self.assertTrue(stop['confirmationRevoked'])
        with self.assertRaises(ValueError):
            self.api('run', **req)
        self.assertFalse(self.api('stop')['requested'])
        self.assertEqual(self.dev.out, [])
        self.assertEqual(self.api('pending')['items'], [])
        self.expect_verified()

    def test_bad_revision_or_port(self):
        bad = self.plan()
        self.api('patch', rev=0, name='new')
        with self.assertRaises(ValueError):
            self.api('run', **bad)
        bad = self.plan()
        with patch.object(hardware, 'ports', return_value=[]):
            with self.assertRaises(ValueError):
                self.api('run', **bad)
        self.assertEqual(self.dev.out, [])

    def test_bad_token_hash_or_connection(self):
        with self.assertRaises(ValueError):
            self.api('run', kind='groups', mode='hardware', serial=SERIAL, rev=0)
        for key in ('wireSha256', 'confirmToken', 'serial', 'capture'):
            bad = self.plan()
            bad[key] = True if key == 'capture' else 'mismatch'
            with self.assertRaises(ValueError):
                self.api('run', **bad)
        bad = self.plan()
        self.dev.link = object()
        with self.assertRaises(ValueError):
            self.api('run', **bad)
        bad = self.plan()
        self.app._confirmation = (*self.app._confirmation[:3], time.monotonic() - 1)
        with self.assertRaises(ValueError):
            self.api('run', **bad)
        self.assertEqual(self.dev.out, [])

    def test_cross_client(self):
        args = self.plan()
        with self.assertRaises(ValueError):
            self.api('mcp_call', name='epd_run', arguments=args)
        self.assertEqual(self.dev.out, [])

    def test_low_memory_and_unknown_firmware(self):
        self.dev.low = True
        with self.assertRaises(ValueError):
            self.api('run', **self.plan())
        self.dev.low = False
        self.dev.info['flags'][-1] = 'elf=' + '0' * 64
        with self.assertRaises(ValueError):
            self.plan()
        self.assertEqual(self.dev.out, [])

    def test_validator_and_normal_handshake(self):
        class Port:
            is_open = True
            in_waiting = 0

            def __init__(self, **opts):
                pass

            def open(self):
                pass

            def close(self):
                self.is_open = False

            def read(self, n):
                return b''

            def write(self, raw):
                return len(raw)

        from types import SimpleNamespace

        with patch.object(hardware, 'serial', SimpleNamespace(Serial=Port)):
            dev = hardware.Device()
            with patch.object(
                dev, 'lines', return_value=['HLUT/1 VALIDATOR DW1 DW2 image stream no-panel']
            ):
                with self.assertRaisesRegex(ValueError, '验包器'):
                    dev.connect(PORT)
            self.assertIsNone(dev.link)
            caps = 'HLUT/1 CAPS e6 240 240 ' + ' '.join(self.dev.info['flags'])
            with patch.object(dev, 'lines', return_value=[caps]):
                self.assertEqual(dev.connect(PORT)['serial'], SERIAL)
            dev.release()
        self.assertIsNone(dev.link)

    def test_grid_state_changed(self):
        self.dev.info['flags'][-2:] = [
            'version=1.1.1-grid.1',
            'elf=' + hardware.SUPPORTED_FIRMWARE['1.1.1-grid.1'],
            'grid-boot-v1',
        ]
        self.app.gridSession = (98, '01234567')
        out = self.run_job(self.plan())
        self.assertNotEqual(out['status'], 'completed')
        self.assertEqual(self.dev.out, [b'HLUT/1 GRID?\n'])

    def test_uncalibrated_camera(self):
        with self.assertRaises(ValueError):
            self.plan(capture=True)
        self.assertEqual(self.dev.out, [])

    def test_cancel_preflight(self):
        self.dev.after_probe = lambda: self.api('stop')
        with self.assertRaises(ValueError):
            self.api('run', **self.plan())
        self.assertEqual(self.dev.out, [])

    def test_disconnected_parent(self):
        self.dev.after_probe = self.app.lose_parent
        with self.assertRaises(ValueError):
            self.api('run', **self.plan())
        self.assertEqual(self.dev.out, [])

    def test_missing_pof_and_manual_review(self):
        self.api('patch', rev=0, mode='serial')
        self.dev.drop_pof = True
        broken = self.run_job(self.plan())
        self.assertEqual(broken['status'], 'failed')
        self.assertEqual(broken['batch'], 1)
        self.assertEqual(broken['receipt']['status'], 'needs_review')
        self.assertEqual(len(self.api('pending')['items']), 1)
        with self.assertRaises(ValueError):
            self.plan()
        with self.assertRaises(ValueError):
            self.api('reconcile', runId=broken['id'], disposition='unknown', serial='unrelated')
        q = self.api('reconcile', runId=broken['id'], disposition='unknown', serial=SERIAL)
        self.assertEqual(q['status'], 'gap_recorded')
        self.assertEqual(self.api('pending')['items'], [])
        self.assertNotEqual(self.api('result', id=broken['id'])['status'], 'completed')

    def test_idle_required(self):
        self.dev.omit_idle = True
        broken = self.run_job(self.plan())
        self.assertEqual(broken['status'], 'failed')
        self.assertEqual(broken['receipt']['status'], 'needs_review')
        with self.assertRaises(ValueError):
            self.plan()

    def test_corrupt_bank_and_recheck(self):
        self.dev.wrong_bank = True
        err = self.run_job(self.plan())
        self.assertEqual(err['status'], 'failed')
        self.assertEqual(err['receipt']['status'], 'needs_review')
        self.assertIn('clockError', err['batches'][0])
        self.assertEqual(err['batches'][0]['clocks'], [])
        self.assertEqual(self.api('reconcile', runId=err['id'])['status'], 'needs_review')
        self.assertEqual(len(self.api('pending')['items']), 1)
        with self.assertRaises(ValueError):
            self.plan()


if __name__ == '__main__':
    unittest.main()
