"""Check opaque RGB preparation before AI and lossless PNG output."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from tkinter import Tk
from video_upscaler_core import (ImageUpscalePipeline, ImageUpscaleSettings,
                                 find_ffmpeg, find_realesrgan, probe_image)
from video_upscaler_gui import VideoUpscalerApp, IMAGE_RGB_PNG


@unittest.skipUnless(find_ffmpeg(), 'FFmpeg required')
class AlphaTests(unittest.TestCase):
    def ffmpeg(self, *args, data=None):
        return subprocess.run([find_ffmpeg(), '-v', 'error', *map(str, args)],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True).stdout

    def image(self, path, alpha):
        raw = bytes((40, 80, 160, alpha)) * (32*32)
        self.ffmpeg('-f','rawvideo','-pixel_format','rgba','-video_size','32x32',
                    '-i','pipe:0','-frames:v','1',path,data=raw)

    def rgb(self, path):
        return self.ffmpeg('-i',path,'-f','rawvideo','-pix_fmt','rgb24','-')

    def test_flatten_preserves_opaque_colors_and_white_background(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            for alpha in (0,128,255):
                source=root/f'input{alpha}.png'
                self.image(source,alpha)
                output=root/f'output{alpha}.png'
                pipeline=ImageUpscalePipeline(ImageUpscaleSettings(str(source),str(output),
                    backend='lanczos', remove_alpha=True))
                normalized=root/f'normal{alpha}.png'
                pipeline._normalize(source,normalized,probe_image(str(source)))
                expected=bytes(round(c*alpha/255+255-alpha) for c in (40,80,160))
                actual=self.rgb(normalized)[:3]
                self.assertTrue(all(abs(a-b)<=1 for a,b in zip(actual,expected)), (actual,expected))
                self.assertFalse(probe_image(str(normalized)).has_alpha)
                pipeline.run()
                self.assertFalse(probe_image(str(output)).has_alpha)
                self.assertEqual((probe_image(str(output)).width,probe_image(str(output)).height),(64,64))
            keep=root/'keep.png'
            ImageUpscalePipeline(ImageUpscaleSettings(str(source),str(keep),backend='lanczos')).run()
            self.assertTrue(probe_image(str(keep)).has_alpha)

    @unittest.skipUnless(find_realesrgan(), 'AI engine required')
    def test_ai_rgb_and_opaque_rgba_have_identical_brightness_with_original_blend(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            rgba=root/'rgba.png'; rgb=root/'rgb.png'
            self.image(rgba,255)
            self.ffmpeg('-i',rgba,'-vf','format=rgb24','-frames:v','1',rgb)
            outputs=[]
            for source in (rgba,rgb):
                output=root/f'{source.stem}_out.png'
                ImageUpscalePipeline(ImageUpscaleSettings(str(source),str(output),
                    content_mode='anime',remove_alpha=True,detail_preserve=70)).run()
                self.assertFalse(probe_image(str(output)).has_alpha)
                outputs.append(self.rgb(output))
            self.assertEqual(*outputs)

    def test_gui_default_and_transparency_selection(self):
        root=Tk(); root.withdraw()
        try:
            app=VideoUpscalerApp(root)
            self.assertEqual(app.image_output_format.get(),IMAGE_RGB_PNG)
            self.assertTrue(app._image_settings().remove_alpha)
            self.assertEqual(app._image_suffix(),'.png')
            app.image_output_format.set('PNG (투명도/무손실)')
            self.assertFalse(app._image_settings().remove_alpha)
        finally:
            root.destroy()


if __name__ == '__main__':
    unittest.main()
