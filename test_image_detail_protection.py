"""Measure detail retention and flat-area denoising on known synthetic artwork."""
import math
import os
from pathlib import Path
import random
import statistics
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from video_upscaler_core import ImageDenoisePipeline, ImageUpscaleSettings, PipelineError, find_ffmpeg


def pixels(image):
    return list(image.get_flattened_data() if hasattr(image, 'get_flattened_data') else image.getdata())


@unittest.skipUnless(find_ffmpeg(), 'FFmpeg required')
class DetailProtectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / 'input.png'
        self.w, self.h = 256, 128
        rng = random.Random(2026)
        self.ideal = []
        noisy = []
        for y in range(self.h):
            for x in range(self.w):
                value = 45 + 8 * math.exp(-((x - 195) / 4) ** 2)
                if x == 135 and 16 <= y < 112:
                    value += 10
                if x >= 230:
                    value = 80
                value = round(value)
                self.ideal.append(value)
                noisy.append(max(0, min(255, value + rng.randint(-3, 3))))
        image = Image.new('L', (self.w, self.h)); image.putdata(noisy)
        image.convert('RGBA').save(self.source)

    def tearDown(self):
        self.temp.cleanup()

    def process(self, device, level, keep=0, source=None, target=None):
        path = target or self.root / f'{device}_{level}_{keep}.png'
        ImageDenoisePipeline(ImageUpscaleSettings(str(source or self.source), str(path),
            backend='denoise', scale=1, denoise='high', denoise_device=device,
            line_gloss_protect=level, detail_preserve=keep)).run()
        with Image.open(path) as image:
            return image.copy()

    def measure(self, device):
        plain = pixels(self.process(device, 0).convert('L'))
        protected = pixels(self.process(device, 70).convert('L'))
        source = pixels(Image.open(self.source).convert('L'))
        def error(values, xs):
            return statistics.mean(abs(values[y*self.w+x] - self.ideal[y*self.w+x])
                                   for y in range(20, 108) for x in xs)
        line_plain, line_protected = error(plain, [135]), error(protected, [135])
        gloss_plain, gloss_protected = error(plain, range(188, 203)), error(protected, range(188, 203))
        def flat_noise(values):
            return statistics.pstdev(values[y*self.w+x] for y in range(16, 112) for x in range(16, 105))
        self.assertLess(line_protected, line_plain * .6)
        self.assertLess(gloss_protected, gloss_plain * .8)
        self.assertLess(flat_noise(protected), flat_noise(source) * .4)
        print(f'{device} protection: line MAE {line_plain:.3f}->{line_protected:.3f}, '
              f'gloss {gloss_plain:.3f}->{gloss_protected:.3f}, flat noise SD {flat_noise(protected):.3f}')

    def test_cpu_reduces_noise_while_preserving_lines_and_gloss(self):
        self.measure('cpu')

    @unittest.skipUnless(os.environ.get('VIDEO_UPSCALER_TEST_NVIDIA') == '1', 'Opt-in NVIDIA Vulkan integration')
    def test_nvidia_reduces_noise_while_preserving_lines_and_gloss(self):
        self.measure('nvidia')

    def test_alpha_color_and_original_keep(self):
        original = Image.new('RGBA', (24, 16))
        original.putdata([(25, 75, 145, x % 256) for x in range(24*16)])
        source = self.root / 'alpha.png'; original.save(source)
        protected = self.process('cpu', 100, source=source)
        self.assertEqual(protected.size, original.size)
        self.assertEqual(pixels(protected.getchannel('A')), pixels(original.getchannel('A')))
        for rgb in pixels(protected.convert('RGB')):
            self.assertTrue(all(abs(a-b) <= 1 for a,b in zip(rgb, (25,75,145))), rgb)
        kept = self.process('cpu', 100, keep=100, source=source)
        self.assertEqual(kept.tobytes(), original.tobytes())

    def test_batch_and_invalid_levels(self):
        source = self.root / 'inputs'; source.mkdir()
        for name in ('one.png', 'two.png'):
            (source / name).write_bytes(self.source.read_bytes())
        output = self.root / 'outputs'
        result = ImageDenoisePipeline(ImageUpscaleSettings(str(source), str(output), backend='denoise',
            scale=1, denoise='high', line_gloss_protect=70)).run()
        self.assertEqual(len(result), 2)
        for level in (-1, 101, 70.5, True):
            with self.assertRaises(PipelineError):
                ImageDenoisePipeline(ImageUpscaleSettings(str(self.source), str(self.root / 'invalid.png'),
                    backend='denoise', scale=1, denoise='high', line_gloss_protect=level)).validate()

    def test_gui_checkbox_controls_actual_pipeline_settings(self):
        from tkinter import Tk
        from video_upscaler_gui import VideoUpscalerApp
        root = Tk(); root.withdraw()
        try:
            app = VideoUpscalerApp(root)
            app.denoise_image_input.set(str(self.source))
            app.denoise_image_output.set(str(self.root / 'gui.png'))
            app.denoise_image_strength.set('강하게')
            app.denoise_image_device.set('CPU')
            self.assertFalse(app.denoise_image_protect.get())
            for enabled, label, expected in ((False, '보통 (70%)', 0), (True, '보통 (70%)', 70),
                                              (True, '강하게 (100%)', 100)):
                app.denoise_image_protect.set(enabled)
                app.denoise_image_protect_level.set(label)
                with patch('video_upscaler_gui.ImageDenoisePipeline') as factory:
                    factory.return_value.run.return_value = []
                    app._start_image(denoise_only=True)
                    app.worker.join(timeout=5)
                    self.assertFalse(app.worker.is_alive())
                    self.assertEqual(factory.call_args.args[0].line_gloss_protect, expected)
                    factory.return_value.run.assert_called_once()
        finally:
            for timer in root.tk.call('after', 'info'):
                root.after_cancel(timer)
            root.destroy()
