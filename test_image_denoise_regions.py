"""Real CPU/Vulkan filtering: region intersections, outside pixels and feathering."""
import os
from pathlib import Path
import random
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from image_denoise_regions import SATURATION_REGIONS, BRIGHTNESS_REGIONS, region_graph
from video_upscaler_core import ImageDenoisePipeline, ImageUpscaleSettings, PipelineError, find_ffmpeg


@unittest.skipUnless(find_ffmpeg(), 'FFmpeg required')
class ImageRegionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / 'regions.png'
        self.counter = 0
        self.size = 40
        self.image = Image.new('RGBA', (120, 120))
        rng = random.Random(129)
        for yi, level in enumerate((.14, .48, .88)):
            for xi, saturation in enumerate((0, .45, .90)):
                unit = (1, 1, 1-saturation)
                scale = level / (.2126*unit[0] + .7152*unit[1] + .0722*unit[2])
                color = tuple(round(c * scale * 255) for c in unit)
                for y in range(yi*40, (yi+1)*40):
                    for x in range(xi*40, (xi+1)*40):
                        noise = rng.randint(-3, 3)
                        self.image.putpixel((x,y), (*[max(0,min(255,c+noise)) for c in color], 255))
        self.image.putpixel((0,0), (0,0,0,255))
        self.image.save(self.source)

    def tearDown(self):
        self.temp.cleanup()

    def process(self, saturation=SATURATION_REGIONS, brightness=BRIGHTNESS_REGIONS, device='cpu', keep=0):
        self.counter += 1
        output = self.root / f'out{self.counter}.png'
        ImageDenoisePipeline(ImageUpscaleSettings(str(self.source), str(output), backend='denoise', scale=1,
            denoise='high', denoise_device=device, saturation_regions=saturation,
            brightness_regions=brightness, detail_preserve=keep)).run()
        with Image.open(output) as image:
            return image.copy()

    def assert_regions(self, saturation, brightness, device='cpu'):
        full = self.process(device=device)
        selected = self.process(saturation, brightness, device)
        changed = 0
        for yi, tone in enumerate(BRIGHTNESS_REGIONS):
            for xi, color in enumerate(SATURATION_REGIONS):
                rect = (xi*40, yi*40, (xi+1)*40, (yi+1)*40)
                actual = selected.crop(rect).tobytes()
                if color in saturation and tone in brightness:
                    self.assertEqual(actual, full.crop(rect).tobytes(), (device,color,tone))
                    changed += actual != self.image.crop(rect).tobytes()
                else:
                    self.assertEqual(actual, self.image.crop(rect).tobytes(), (device,color,tone))
        self.assertGreater(changed, 0)
        self.assertEqual(selected.getchannel('A').tobytes(), self.image.getchannel('A').tobytes())
        self.assertEqual(selected.size, self.image.size)

    def test_cpu_individual_intersections(self):
        for saturation, brightness in ((('low',),('dark',)), (('medium',),('medium',)), (('high',),('bright',))):
            self.assert_regions(saturation, brightness)

    def test_multiple_selections_or_within_and_across(self):
        self.assert_regions(('low','high'), ('medium','bright'))

    @unittest.skipUnless(os.environ.get('VIDEO_UPSCALER_TEST_NVIDIA') == '1', 'Opt-in NVIDIA Vulkan integration')
    def test_nvidia_region_masks(self):
        self.assert_regions(('low',), ('dark',), 'nvidia')
        self.assert_regions(('medium','high'), ('bright',), 'nvidia')

    def test_feather_boundary_and_original_keep(self):
        source = self.root / 'ramp.png'; output = self.root / 'feather.png'
        image = Image.new('RGB',(256,16))
        for x in range(256):
            for y in range(16):
                image.putpixel((x,y),(x,x,x))
        image.save(source)
        graph = region_graph('format=rgb24,lutrgb=r=0:g=0:b=0', SATURATION_REGIONS, ('dark',), 0)
        subprocess.run([find_ffmpeg(),'-v','error','-i',str(source),'-filter_complex',graph,
                        '-map','[out]','-frames:v','1',str(output)],check=True)
        with Image.open(output) as result:
            values = [result.getpixel((x,8))[0] for x in range(256)]
        self.assertEqual(values[40], 0)
        self.assertTrue(0 < values[64] < 64)
        self.assertEqual(values[90], 90)
        self.assertTrue(all(0 <= values[x+1]-values[x] <= 7 for x in range(48,80)))
        # HSV saturation at pure black must be defined as zero, never NaN.
        black = self.root / 'black.png'; white = self.root / 'black_selected.png'
        Image.new('RGB',(16,16),(0,0,0)).save(black)
        graph = region_graph('format=rgb24,lutrgb=r=255:g=255:b=255', ('low',), ('dark',), 0)
        subprocess.run([find_ffmpeg(),'-v','error','-i',str(black),'-filter_complex',graph,
                        '-map','[out]','-frames:v','1',str(white)],check=True)
        with Image.open(white) as result:
            self.assertEqual(result.getpixel((8,8))[:3],(255,255,255))
        alpha = self.image.getchannel('A')
        for x in range(120):
            for y in range(120):
                alpha.putpixel((x,y),(x+y)%256)
        self.image.putalpha(alpha); self.image.save(self.source)
        kept = self.process(('low',), ('dark',), keep=100)
        self.assertEqual(kept.tobytes(), self.image.tobytes())

    def test_invalid_selections_and_batch(self):
        for saturation in ((), ('bad',), ('low','low'), 'low', (False,)):
            with self.assertRaises(PipelineError):
                ImageDenoisePipeline(ImageUpscaleSettings(str(self.source), str(self.root/'bad.png'),
                    backend='denoise', scale=1, denoise='high', saturation_regions=saturation)).validate()
        folder = self.root / 'inputs'; folder.mkdir()
        for name in ('a.png','b.png'):
            (folder/name).write_bytes(self.source.read_bytes())
        result = ImageDenoisePipeline(ImageUpscaleSettings(str(folder), str(self.root/'batch'), backend='denoise',
            scale=1, denoise='high', saturation_regions=('low',), brightness_regions=('dark',))).run()
        self.assertEqual(len(result),2)

    def test_gui_selection_forwarding_and_removed_checkbox(self):
        from tkinter import Tk
        from video_upscaler_gui import VideoUpscalerApp
        root=Tk(); root.withdraw()
        try:
            app=VideoUpscalerApp(root)
            self.assertFalse(hasattr(app,'denoise_image_protect'))
            self.assertTrue(all(v.get() for v in app.denoise_image_saturation.values()))
            self.assertTrue(all(v.get() for v in app.denoise_image_brightness.values()))
            for key,value in app.denoise_image_saturation.items(): value.set(key=='low')
            for key,value in app.denoise_image_brightness.items(): value.set(key=='dark')
            app.denoise_image_input.set(str(self.source))
            app.denoise_image_output.set(str(self.root/'gui.png'))
            self.assertEqual(app.denoise_image_line_width.get(),'사용 안 함')
            app.denoise_image_line_width.set('2 px')
            with patch('video_upscaler_gui.ImageDenoisePipeline') as factory:
                factory.return_value.run.return_value=[]
                app._start_image(denoise_only=True); app.worker.join(timeout=5)
                self.assertFalse(app.worker.is_alive())
                settings=factory.call_args.args[0]
                self.assertEqual(settings.saturation_regions,('low',))
                self.assertEqual(settings.brightness_regions,('dark',))
                self.assertEqual(settings.protect_line_width,2)
        finally:
            for timer in root.tk.call('after','info'):root.after_cancel(timer)
            root.destroy()
