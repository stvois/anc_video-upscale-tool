"""Real CLI workers, JSON-RPC sessions, protected outputs and cancellation."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import external_control as control
from processing_lock import processing_lock

CLI = Path(__file__).with_name('upscaler_cli.py')


class ExternalControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='upscaler-control-')
        cls.root = Path(cls.temp.name)
        cls.video = cls.root / '원본 영상.mp4'
        cls.image = cls.root / '원본 이미지.png'
        cls.long_video = cls.root / 'long.mp4'
        cls.env = {**os.environ, 'VIDEO_UPSCALER_DATA_DIR': str(cls.root / 'data'),
                   'VIDEO_UPSCALER_JOB_DIR': str(cls.root / 'jobs'), 'PYTHONIOENCODING': 'utf-8'}
        ff = control.core.find_ffmpeg()
        if not ff:
            raise unittest.SkipTest('FFmpeg required')
        for path, scene in ((cls.video, 'testsrc2=size=320x180:rate=12:duration=1'),
                            (cls.long_video, 'testsrc2=size=640x360:rate=24:duration=10')):
            subprocess.run([ff, '-v', 'error', '-y', '-f', 'lavfi', '-i', scene,
                            '-c:v', 'libx264', '-preset', 'ultrafast', str(path)], check=True)
        from PIL import Image
        Image.new('RGBA', (64, 48), (50, 70, 110, 128)).save(cls.image)
        cls.source_hash = hashlib.sha256(cls.video.read_bytes()).hexdigest()

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def cli(self, *args, expected=0):
        result = subprocess.run([sys.executable, str(CLI), *map(str, args)], env=self.env,
            capture_output=True, text=True, encoding='utf-8', timeout=40)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        values = [json.loads(line) for line in result.stdout.splitlines()]
        return values[-1]

    def wait(self, job_id):
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            state = self.cli('status', job_id)
            if state['state'] in control.TERMINAL:
                return state
            time.sleep(.05)
        self.cli('cancel', job_id)
        self.fail('Worker timed out')

    def test_01_real_video_output_and_json_events(self):
        output = self.root / '결과 영상.mov'
        state = self.cli('upscale', '--input', self.video, '--output', output,
                         '--backend', 'lanczos', '--events')
        self.assertEqual(state['state'], 'completed', state)
        self.assertEqual(state['outputs'], [str(output)])
        streams = self.cli('probe', output)['streams']
        video = next(s for s in streams if s['codec_type'] == 'video')
        self.assertEqual((video['width'], video['height']), (640, 360))
        self.assertEqual(video['profile'], 'LT')
        self.assertEqual(video['pix_fmt'], 'yuv422p10le')
        self.assertEqual(hashlib.sha256(self.video.read_bytes()).hexdigest(), self.source_hash)

    def test_02_relative_json_and_image_folder(self):
        images = self.root / '이미지 폴더'; images.mkdir()
        for name in ('a.png', 'b.png'):
            (images / name).write_bytes(self.image.read_bytes())
        spec = {'action': 'upscale-image', 'input': images.name, 'output': '확대 결과',
                'options': {'backend': 'lanczos'}}
        job = self.root / '작업.json'; job.write_text(json.dumps(spec), encoding='utf-8')
        state = self.cli('run', '--job', job)
        self.assertEqual(state['state'], 'completed', state)
        self.assertEqual(len(state['outputs']), 2)
        for output in state['outputs']:
            video = self.cli('probe', output)['streams'][0]
            self.assertEqual((video['width'], video['height']), (128, 96))
            self.assertNotIn('a', video['pix_fmt'].replace('gray', ''))

    def test_03_denoise_and_16bit_correction(self):
        denoised = self.root / 'clean.png'
        state = self.cli('denoise-image', '--input', self.image, '--output', denoised, '--device', 'cpu',
                         '--saturation-regions', 'low', '--brightness-regions', 'dark', 'medium',
                         '--protect-line-width', 2)
        self.assertEqual(state['state'], 'completed', state)
        self.assertEqual(state['options']['saturation_regions'], ['low'])
        self.assertEqual(state['options']['brightness_regions'], ['dark', 'medium'])
        self.assertEqual(state['options']['protect_line_width'], 2)
        corrected = self.root / '보정.png'
        state = self.cli('prepare-image', '--input', self.image, '--output', corrected, '--format', 'png16',
                         '--adjustments', '{"gamma":1.1,"shadow_lift":0}')
        self.assertEqual(state['state'], 'completed', state)
        self.assertIn('64', self.cli('probe', corrected)['streams'][0]['pix_fmt'])
        clean_video = self.root / 'clean.mov'
        state = self.cli('denoise-video', '--input', self.video, '--output', clean_video, '--strength', 'none')
        self.assertEqual(state['state'], 'completed', state)

    def test_04_protect_existing_output_and_original(self):
        existing = self.root / 'existing.mov'; existing.write_bytes(b'keep this output')
        failure = self.cli('upscale', '--input', self.video, '--output', existing, expected=2)
        self.assertIn('already exists', failure['error'])
        self.assertEqual(existing.read_bytes(), b'keep this output')
        self.cli('upscale', '--input', self.video, '--output', self.video, '--format', 'mp4-h264', expected=2)
        self.assertEqual(hashlib.sha256(self.video.read_bytes()).hexdigest(), self.source_hash)
        # A failed pipeline must preserve an explicitly overwritable existing output too.
        broken = self.root / 'broken.png'; broken.write_bytes(b'not an image')
        prior = self.root / 'prior.png'; prior.write_bytes(b'prior good result')
        failure = self.cli('upscale-image', '--input', broken, '--output', prior,
                           '--overwrite', '--backend', 'lanczos', expected=1)
        self.assertEqual(failure['state'], 'failed')
        self.assertEqual(prior.read_bytes(), b'prior good result')
        self.assertFalse(list(self.root.glob('.upscaler-*')))

    def test_05_invalid_options_and_lock_contention(self):
        spec = {'action': 'upscale-video', 'input': str(self.video), 'output': str(self.root / 'validate.mov')}
        for options in ({'bogus': True}, {'scale': True}, {'preserve': float('nan')},
                        {'preserve_bitrate': True}, {'backend': 'precision_stream', 'interpolate': True}):
            with self.assertRaises(ValueError):
                control.validate_job({**spec, 'options': options})
        with self.assertRaises(ValueError):
            control.validate_job({**spec, 'input': self.video.name}, absolute=True)
        with patch.object(control.core, 'USER_DATA_DIR', self.root / 'data'):
            with processing_lock():
                result = self.cli('upscale', '--input', self.video, '--output', self.root / 'locked.mov', expected=2)
                self.assertIn('다른 작업', result['error'])

    def test_06_background_cancel_and_reconnect(self):
        target = self.root / 'cancelled.mov'
        state = self.cli('upscale', '--input', self.long_video, '--output', target,
                         '--backend', 'lanczos', '--scale', 4, '--background')
        # A new CLI process must discover the still-running worker.
        job_id = state['job_id']
        self.assertIn(job_id, [s['job_id'] for s in self.cli('list-jobs')['jobs']])
        deadline = time.monotonic() + 5
        while state['state'] == 'queued' and time.monotonic() < deadline:
            state = self.cli('status', job_id)
            time.sleep(.05)
        self.assertEqual(state['state'], 'running', state)
        self.cli('cancel', job_id)
        state = self.wait(job_id)
        self.assertEqual(state['state'], 'cancelled', state)
        self.assertFalse(target.exists())
        self.assertFalse(list(self.root.glob('.upscaler-*')))

    def test_07_mcp_protocol_and_real_background_job(self):
        process = subprocess.Popen([sys.executable, str(CLI), 'mcp'], env=self.env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf-8', bufsize=1)
        def send(value):
            process.stdin.write(json.dumps(value) + '\n'); process.stdin.flush()
        def request(index, method, params=None):
            send({'jsonrpc': '2.0', 'id': index, 'method': method, 'params': params or {}})
            return json.loads(process.stdout.readline())
        try:
            process.stdin.write('invalid json\n'); process.stdin.flush()
            self.assertEqual(json.loads(process.stdout.readline())['error']['code'], -32700)
            self.assertIn('error', request(1, 'tools/list'))
            response = request(2, 'initialize', {'protocolVersion': '2025-11-25', 'capabilities': {},
                                                'clientInfo': {'name': 'test', 'version': '1'}})
            self.assertEqual(response['result']['protocolVersion'], '2025-11-25')
            send({'jsonrpc': '2.0', 'method': 'notifications/initialized'})
            tools = request(3, 'tools/list')['result']['tools']
            self.assertEqual(len(tools), 7)
            self.assertTrue(all(t['inputSchema']['type'] == 'object' for t in tools))
            invalid = request(4, 'tools/call', {'name': 'upscaler_submit', 'arguments': {}})
            self.assertTrue(invalid['result']['isError'])
            submitted = request(5, 'tools/call', {'name': 'upscaler_submit', 'arguments': {
                'action': 'upscale-image', 'input': str(self.image), 'output': str(self.root / 'mcp.png'),
                'options': {'backend': 'lanczos'}}})['result']
            self.assertFalse(submitted['isError'], submitted)
            job_id = submitted['structuredContent']['job_id']
        finally:
            process.stdin.close(); process.wait(timeout=5)
            errors = process.stderr.read(); process.stdout.close(); process.stderr.close()
        self.assertEqual(process.returncode, 0, errors)
        self.assertEqual(self.wait(job_id)['state'], 'completed')
        self.assertTrue((self.root / 'mcp.png').is_file())


if __name__ == '__main__':
    unittest.main()
