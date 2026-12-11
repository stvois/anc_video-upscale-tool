"""Width-sensitive line protection, noise suppression and region compatibility."""
import os
from pathlib import Path
import random
import statistics
import subprocess
import tempfile
import unittest

from PIL import Image, ImageDraw
from image_line_mask import line_mask_graph
from video_upscaler_core import ImageDenoisePipeline, ImageUpscaleSettings, PipelineError, find_ffmpeg


@unittest.skipUnless(find_ffmpeg(), 'FFmpeg required')
class LineWidthTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.root=Path(self.temp.name); self.counter=0
        ideal=Image.new('RGB',(256,128),(45,45,45)); draw=ImageDraw.Draw(ideal)
        draw.line((40,16,40,112),fill=(35,35,35),width=1)
        draw.rectangle((80,16,81,112),fill=(55,55,55))
        draw.line((170,20,220,70),fill=(35,35,35),width=1)
        rng=random.Random(71);self.image=Image.new('RGBA',ideal.size)
        for y in range(128):
            for x in range(256):
                v=max(0,min(255,ideal.getpixel((x,y))[0]+rng.randint(-3,3)))
                self.image.putpixel((x,y),(v,v,v,255))
        self.source=self.root/'noisy.png';self.image.save(self.source)

    def tearDown(self): self.temp.cleanup()

    def process(self, width, device='cpu', **options):
        self.counter+=1; path=self.root/f'out{self.counter}.png'
        ImageDenoisePipeline(ImageUpscaleSettings(str(self.source),str(path),backend='denoise',scale=1,
            denoise='high',denoise_device=device,protect_line_width=width,**options)).run()
        with Image.open(path) as image:return image.copy()

    def check_quality(self, device):
        off=self.process(0,device); one=self.process(1,device); two=self.process(2,device)
        def error(image,x,target):
            return statistics.mean(abs(image.getpixel((x,y))[0]-target) for y in range(25,103))
        self.assertLess(error(one,40,35),error(off,40,35)*.4)
        self.assertGreater(error(one,80,55),error(off,80,55)*.8)
        self.assertLess(error(two,40,35),error(off,40,35)*.4)
        self.assertLess(error(two,80,55),error(off,80,55)*.4)
        noise=statistics.pstdev(two.getpixel((x,y))[0] for x in range(8,24) for y in range(16,110))
        self.assertLess(noise,.6)
        self.assertEqual(two.size,self.image.size)
        self.assertEqual(two.getchannel('A').tobytes(),self.image.getchannel('A').tobytes())
        print(f'{device} line protection: 1px error {error(off,40,35):.2f}->{error(two,40,35):.2f}; '
              f'2px {error(off,80,55):.2f}->{error(two,80,55):.2f}; flat noise SD {noise:.3f}')

    def test_cpu_line_retention_and_flat_noise(self): self.check_quality('cpu')

    @unittest.skipUnless(os.environ.get('VIDEO_UPSCALER_TEST_NVIDIA')=='1','Opt-in NVIDIA Vulkan integration')
    def test_nvidia_line_retention_and_flat_noise(self): self.check_quality('nvidia')

    def test_mask_widths_specks_and_broad_edge(self):
        source=self.root/'strokes.png';im=Image.new('RGB',(180,100),(80,80,80));draw=ImageDraw.Draw(im)
        for x,width in ((20,1),(40,2),(70,4),(110,7)):
            draw.rectangle((x,10,x+width-1,90),fill=(70,70,70))
        draw.point((140,50),fill=(60,60,60));draw.rectangle((160,0,179,99),fill=(100,100,100));im.save(source)
        values={}
        for width in (1,2,4):
            path=self.root/f'mask{width}.png';graph='[0:v]null[linesrc];'+line_mask_graph(width)
            subprocess.run([find_ffmpeg(),'-v','error','-i',str(source),'-filter_complex',graph,
                            '-map','[inverse_line]','-frames:v','1',str(path)],check=True)
            with Image.open(path) as mask:
                mask=mask.convert('L');values[width]=[mask.getpixel((x,50)) for x in (20,40,71,113)]
                self.assertGreater(mask.getpixel((140,50)),250)
                self.assertGreater(mask.getpixel((160,50)),250)
        self.assertLess(values[1][0],10);self.assertGreater(values[1][1],250)
        self.assertLess(values[2][0],10);self.assertLess(values[2][1],10);self.assertGreater(values[2][2],250)
        self.assertLess(values[4][2],10);self.assertGreater(values[4][3],250)

    def test_region_exclusion_alpha_original_keep_and_validation(self):
        excluded=self.process(2,brightness_regions=('bright',))
        self.assertEqual(excluded.tobytes(),self.image.tobytes())
        alpha=self.image.getchannel('A')
        for x in range(256):
            for y in range(128):alpha.putpixel((x,y),x)
        self.image.putalpha(alpha);self.image.save(self.source)
        kept=self.process(2,detail_preserve=100)
        self.assertEqual(kept.tobytes(),self.image.tobytes())
        for width in (-1,9,True,1.5):
            with self.assertRaises(PipelineError):
                ImageDenoisePipeline(ImageUpscaleSettings(str(self.source),str(self.root/'invalid.png'),
                    backend='denoise',scale=1,denoise='high',protect_line_width=width)).validate()
