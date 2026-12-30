"""Community H2 host interop. In-memory serial transport, generated images and HOLD only."""
import base64
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_engine_receipts as fake

import desktop_dispatch as dispatch
import desktop_receipts as receipts
import dw
import hardware
import optics
import palette

TEST_SHA = hardware.SUPPORTED_FIRMWARE['2.0.0-ce.1']
CAPS = [hardware.IDENT, *fake.FLAGS.split(), 'dclear', 'community-v1', 'image-otp-only',
        'version=2.0.0-ce.1', 'elf=' + TEST_SHA]


class CompanionPeer(fake.Peer):
    def __init__(self):
        super().__init__()
        self.info.update(flags=CAPS.copy(), firmwareVersion='2.0.0-ce.1', imageFormats=[2])
        self.timeouts = []
        self.image_refreshes = 1
        self.drop_ready = False
        self.before_commit = None

    def probe(self):
        return dict(super().probe(), stack=4096)

    def lines(self, timeout, poll=None):
        self.timeouts.append(timeout)
        if self.out[-1] == b'HLUT/1 DCLEAR\n':
            yield 'HLUT/1 DCLEARED'
            return
        if self.out[-1] == b'HLUT/1 SLEEP\n':
            yield 'HLUT/1 SLEEP ESP_OK'
            return
        mem = 'HLUT/1 MEM stage={} free=152000 min=74000 largest=60000 dma=60000 dma_largest=8192 stack=4096'
        reported = False
        for line in super().lines(timeout, poll):
            if line.startswith('HLUT/1 MEM ') or 'POF:' in line:
                continue
            if line.startswith('HLUT/1 ILOADED ') and self.before_commit:
                self.before_commit()
            if line.startswith('HLUT/1 START '):
                yield line
                yield mem.format('pre')
                if not self.drop_ready:
                    yield mem.format('ready')
                if self.packets:
                    # Simulate a separate white-preparation acknowledgement. It never
                    # suffices in place of a final POF after the powered marker.
                    yield 'E6 White POF: ESP_OK'
                continue
            if line.startswith('E6 STREAM powered '):
                line = line.replace('units=2', 'units=' + str(self.packets[0][6]))
            if not reported and (' scan=' in line or line.startswith('E6 IMAGE ')):
                reported = True
                if not self.drop_pof:
                    yield 'E6 POF: ESP_OK'
            if line.startswith('E6 IMAGE '):
                line = line.replace('scans=1 ', f'scans={self.image_refreshes} ')
            if line.startswith('HLUT/1 DONE '):
                yield mem.format('after')
            yield line


class Host(unittest.TestCase):
    api = fake.Protocol.api
    plan = fake.Protocol.plan
    run_job = fake.Protocol.run_job
    expect_verified = fake.Protocol.expect_verified

    def setUp(self):
        fake.Protocol.setUp(self)
        self.app.device = self.dev = CompanionPeer()

    def mcp(self, op, **args):
        return self.api('mcp_call', name='epd_' + op, arguments=args)

    def test_hello_and_strict_build_matching(self):
        serial = MagicMock(in_waiting=0)
        serial.read.return_value = b''
        serial.write.side_effect = len
        with patch.object(hardware, 'serial', SimpleNamespace(Serial=lambda **kw: serial)):
            device = hardware.Device()
            with patch.object(device, 'lines', return_value=['HLUT/1 CAPS e6 240 240 ' + ' '.join(CAPS)]):
                info = device.connect(fake.PORT)
            self.assertEqual(info['firmwareVersion'], '2.0.0-ce.1')
            self.assertEqual(info['imageFormats'], [2])
            serial.write.assert_called_once_with(b'HLUT/1 HELLO\n')
            device.release()
        for absent in set(CAPS) - {'dclear'}:
            with self.subTest(missing=absent), self.assertRaises(ValueError):
                hardware.validate_firmware([v for v in CAPS if v != absent])
        for extra in ('version=1.1.1', 'elf=' + TEST_SHA, 'image-external', 'grid-boot-v1'):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                hardware.validate_firmware(CAPS + [extra])
        for bad in ('PENDING', '0' * 64, TEST_SHA.upper(), TEST_SHA[:-1]):
            with patch.dict(hardware.SUPPORTED_FIRMWARE, {'2.0.0-ce.1': bad}), self.assertRaises(ValueError):
                hardware.validate_firmware(CAPS[:-1] + ['elf=' + bad])
        for old in ('1.1.1', '1.1.1-grid.1'):
            flags = fake.Peer().info['flags'][:-2] + ['version=' + old, 'elf=' + hardware.SUPPORTED_FIRMWARE[old]]
            if old.endswith('grid.1'):
                flags.append('grid-boot-v1')
            self.assertEqual(set(hardware.image_formats(flags)), {2, 9, 13, 3})
            for bad in ('community-v1', 'image-otp-only', 'image-external'):
                with self.assertRaises(ValueError):
                    hardware.validate_firmware(flags + [bad])
            with self.assertRaises(ValueError):
                hardware.validate_firmware(CAPS[:-1] + ['elf=' + hardware.SUPPORTED_FIRMWARE[old]])

    def test_four_preview_exports_only_one_hardware_format(self):
        self.assertEqual(self.mcp('status')['device']['imageFormats'], [2])
        for mode in palette.FORMATS:
            result = self.mcp('palette_build', mode=mode, type='chart')
            token = result['token']
            args = dict(rev=0, kind='image', imageToken=token)
            raw = base64.b64decode(self.mcp('download', kind='image-' + token)['data'])
            self.assertEqual(len(raw), palette.image_size(mode))
            offline = self.mcp('plan', **args)
            self.assertEqual(offline['imageCount'], 1)
            self.assertFalse(offline['hardware'])
            self.assertNotIn('confirmToken', offline)
            if mode == 'e6n4':
                continue
            stale = self.plan()
            for client in (self.api, self.mcp):
                with self.assertRaisesRegex(ValueError, '原生六色全刷'):
                    client('plan', serial=fake.SERIAL, **args)
                self.assertIsNone(self.app._confirmation)
            with self.assertRaises(ValueError):
                self.api('run', **stale)
            _, meta = self.app.images.job(token)
            with self.assertRaises(ValueError):
                self.dev.native(raw, meta, None, self.app.cancel)
            with self.assertRaises(ValueError):
                self.dev.native(raw, dict(meta, format=2), None, self.app.cancel)
        self.assertEqual(self.dev.out, [])

    def test_mcp_image_preflight_run_and_receipt(self):
        image = self.mcp('palette_build', mode='e6n4', type='chart')
        args = dict(rev=0, kind='image', imageToken=image['token'], serial=fake.SERIAL)
        plan = self.mcp('plan', **args)
        self.assertEqual((plan['scans'], plan['countUnit'], plan['batches'][0]['scans']), (1, 'refresh', 1))
        self.assertEqual(plan['imageFormats'], [2])
        self.assertFalse(plan['perScanCapture'])
        self.assertEqual(self.dev.out, [])
        request = dict(args, mode='hardware', confirmToken=plan['confirmToken'], wireSha256=plan['wireSha256'])
        run = self.mcp('run', **request)
        end = time.monotonic() + 10
        while self.app.active and time.monotonic() < end:
            time.sleep(0.01)
        self.assertFalse(self.app.active)
        result = self.api('result', id=run['id'])
        self.assertEqual(result['status'], 'completed', result.get('error'))
        self.assertEqual(result['receipt']['status'], 'verified')
        self.assertEqual(result['receipt']['countUnit'], 'refresh')
        self.assertEqual(result['batches'][0]['timing']['timing'], [])
        self.assertEqual(self.dev.timeouts, plan['batchTimeoutSeconds'])
        self.assertGreaterEqual(self.dev.timeouts[0], 120)
        self.assertTrue(self.dev.out[0].startswith(b'HLUT/1 ILOAD 2 28800 '))
        self.assertEqual([len(b) for b in self.dev.out[1:-1]], [3072] * 9 + [1152])
        self.assertTrue(self.dev.out[-1].startswith(b'HLUT/1 IPLAY '))
        self.assertIsNone(self.dev.info['imageMode'])
        with self.assertRaises(ValueError):
            self.mcp('run', **request)
        self.assertEqual(self.dev.sleep_image(), {'sleep': 'ESP_OK'})

    def test_otp_image_capture_saves_only_raw(self):
        image = self.api('palette_build', type='chart', mode='e6n4')
        with self.assertRaises(ValueError):
            self.plan(kind='image', imageToken=image['token'], capture=True)
        self.api('save', rev=0, key='camera', value=dict(desktopCalibrated=True,
                 corners=[[360, 120], [960, 120], [960, 720], [360, 720]]))
        with patch.object(optics, 'camera', return_value=dict(frames=24, dropped=0)) as camera, \
             patch.object(optics, 'await_archive') as ready, patch.object(optics, 'trace') as trace:
            result = self.expect_verified(kind='image', imageToken=image['token'], capture=True)
            ready.assert_called_once()
            trace.assert_not_called()
            self.assertEqual([v.args[0] for v in camera.call_args_list if v.args[0] in ('start', 'stop')],
                             ['start', 'stop'])
        self.assertEqual(result['scores'], [])
        self.assertEqual(result['batches'][0]['recording']['frames'], 24)
        self.assertFalse((self.app.runs / result['id'] / '01' / 'clocks.csv').exists())

    def test_image_stop_before_commit(self):
        token = self.api('palette_build', type='chart', mode='e6n4')['token']
        self.dev.before_commit = self.app.cancel.set
        wires, meta = self.app.images.job(token)
        with self.assertRaises(hardware.Halt):
            self.dev.native(wires[0], meta, lambda *args: None, self.app.cancel)
        self.assertEqual(self.dev.out[-1], b'HLUT/1 DCLEAR\n')
        self.assertFalse(any(b.startswith(b'HLUT/1 IPLAY ') for b in self.dev.out))

    def test_image_rechecks_table_at_commit(self):
        token = self.api('palette_build', type='chart', mode='e6n4')['token']
        self.dev.before_commit = lambda: palette.set_table('e6n4', [
            dict(code=k, rgb=[k, k, k]) for k in palette.NATIVE_CODES])
        wires, meta = self.app.images.job(token)
        with self.assertRaisesRegex(ValueError, '色表已更换'):
            self.dev.native(wires[0], meta, lambda *args: None, self.app.cancel)
        self.assertEqual(self.dev.out[-1], b'HLUT/1 DCLEAR\n')
        self.assertFalse(any(b.startswith(b'HLUT/1 IPLAY ') for b in self.dev.out))

    def test_image_requires_both_table_and_pixel_digests(self):
        token = self.api('palette_build', type='chart', mode='e6n4')['token']
        wires, meta = self.app.images.job(token)
        for field in ('tableSHA256', 'sha256'):
            for value in (None, '0' * 64):
                with self.assertRaises(ValueError):
                    self.dev.native(wires[0], dict(meta, **{field: value}), None, self.app.cancel)
        self.assertEqual(self.dev.out, [])

    def test_image_extra_scans_rejected(self):
        token = self.api('palette_build', type='chart', mode='e6n4')['token']
        self.dev.image_refreshes = 2
        result = self.run_job(self.plan(kind='image', imageToken=token))
        self.assertEqual(result['receipt']['status'], 'needs_review')
        self.assertIn('一次原生刷新', result['error'])
        self.assertEqual(len(self.api('pending')['items']), 1)

    def test_memory_budgets_and_downgraded_probe(self):
        jobs = [([b''] * 16, dict(scans=3360))]
        large = dispatch.memory_limits(CAPS, jobs)
        self.assertEqual(large, dict(free=128992, largest=40320, dma_largest=8192, stack=1024))
        self.assertEqual(dispatch.memory_limits(fake.Peer().info['flags'], jobs),
                         dict(free=120000, largest=30000, dma_largest=1920))
        limits = self.api('plan', rev=0, kind='groups', serial=fake.SERIAL)['memoryMinimum']
        for field in limits:
            bad = dict(limits, stage='idle')
            bad[field] -= 1
            with patch.object(self.dev, 'probe', return_value=bad), self.assertRaisesRegex(ValueError, 'RAM'):
                self.api('run', **self.plan())
        self.assertEqual(self.dev.out, [])

    def test_hold_wave_and_multi_segment_deadline(self):
        plan = self.mcp('plan', rev=0, kind='groups', serial=fake.SERIAL)
        self.assertTrue(plan['otpWhitePerBatch'])
        self.expect_verified()
        self.assertEqual(self.dev.timeouts, plan['batchTimeoutSeconds'])
        for units in (1, 2):
            packet, _ = dw.compile_program(dict(banks=[dict(slots=[[['0', units]] for _ in range(8)])],
                                               frames=[dict(bank=0, repeat=210, rects=[])]))
            log = []
            data = self.dev.play([packet] * 16, lambda line, ns: log.append(line), self.app.cancel)
            self.assertEqual(data['completed'], 3360)
            self.assertEqual(self.dev.timeouts[-1], 624)
            receipts.companion_order(log)
            self.assertEqual(sum(s.startswith('E6 STREAM powered') for s in log), 1)
            self.assertEqual(sum(s.startswith('HLUT/1 SREADY') for s in log), 16)

    def test_white_pof_is_not_the_final_pof(self):
        self.api('patch', rev=0, mode='abba')
        self.dev.drop_pof = True
        result = self.run_job(self.plan())
        self.assertEqual(result['receipt']['status'], 'needs_review')
        self.assertEqual(sum(s.startswith(b'HLUT/1 DPLAY ') for s in self.dev.out), 1)
        with self.assertRaisesRegex(ValueError, '待核验'):
            self.plan()

    def test_missing_memory_marker_stops_further_batches(self):
        self.api('patch', rev=0, mode='abba')
        self.dev.drop_ready = True
        result = self.run_job(self.plan())
        self.assertEqual(result['receipt']['status'], 'needs_review')
        self.assertEqual(sum(s.startswith(b'HLUT/1 DPLAY ') for s in self.dev.out), 1)


if __name__ == '__main__':
    unittest.main()
