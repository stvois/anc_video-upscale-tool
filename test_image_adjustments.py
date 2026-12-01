"""Shared adjustment math, precision export and cached live-editor behavior."""
import array
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from tkinter import Tk
from unittest.mock import patch
from PIL import Image
from image_adjustments import CONTROLS,ImageAdjustments,transform,preview_lut
from video_upscaler_core import ImagePreparationPipeline,ImageUpscaleSettings,find_ffmpeg


class AdjustmentMathTests(unittest.TestCase):
    def test_neutral_controls_directions_and_validation(self):
        sample=(.2,.4,.6)
        for actual,expected in zip(transform(ImageAdjustments())(*sample),sample):self.assertAlmostEqual(actual,expected)
        for key in ('brightness','exposure','gamma'):
            p=ImageAdjustments(**{key:1.2 if key=='gamma' else .5 if key=='exposure' else 10})
            self.assertGreater(transform(p)(.3,.3,.3)[0],.3,key)
        for key in ('highlights','whites'):
            correct=transform(ImageAdjustments(**{key:-30}))
            self.assertGreater(.8-correct(.8,.8,.8)[0],.1-correct(.1,.1,.1)[0],key)
        for key in ('shadows','blacks','shadow_lift'):
            correct=transform(ImageAdjustments(**{key:20}))
            self.assertGreater(correct(.1,.1,.1)[0]-.1,correct(.8,.8,.8)[0]-.8,key)
        gray=transform(ImageAdjustments(saturation=0))(*sample)
        self.assertAlmostEqual(gray[0],gray[1]);self.assertAlmostEqual(gray[1],gray[2])
        warm=transform(ImageAdjustments(temperature=30))(.5,.5,.5)
        self.assertGreater(warm[0],warm[2])
        tint=transform(ImageAdjustments(tint=30))(.5,.5,.5)
        self.assertGreater(tint[0],tint[1])
        for key,label,lo,hi,*_ in CONTROLS:
            for invalid in (lo-1,hi+1,float('nan'),float('inf')):
                with self.assertRaises(ValueError):ImageAdjustments(**{key:invalid}).validate()
        for strength,amount in ImagePreparationPipeline.AMOUNTS.items():
            settings=ImageUpscaleSettings('a','b',prep_strength=strength,prep_saturation=1.1)
            p=ImagePreparationPipeline(settings).adjustments()
            self.assertEqual(transform(p)(*sample),ImagePreparationPipeline.correct_rgb(*sample,amount,1.1))

    def test_preview_lut_tracks_shared_math(self):
        p=ImageAdjustments(exposure=.3,brightness=3,contrast=8,gamma=1.1,highlights=-15,
                           shadows=12,whites=-5,blacks=-5,saturation=115,temperature=5,tint=-3,shadow_lift=8)
        color=(60,100,160)
        actual=Image.new('RGB',(1,1),color).filter(preview_lut(p)).getpixel((0,0))
        expected=transform(p)(*(v/255 for v in color))
        self.assertLess(max(abs(a/255-b) for a,b in zip(actual,expected)),.012)


@unittest.skipUnless(find_ffmpeg(),'FFmpeg required')
class AdjustmentIntegrationTests(unittest.TestCase):
    def test_16bit_export_uses_all_controls_and_preserves_alpha(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'in.png';target=root/'out.png'
            pixels=array.array('H',(v for i in range(256) for v in (10000+i*60,22000+i*30,35000+i*20,i*257)))
            subprocess.run([find_ffmpeg(),'-v','error','-f','rawvideo','-pixel_format','rgba64le',
                '-video_size','16x16','-i','pipe:0','-frames:v','1',str(source)],input=pixels.tobytes(),check=True)
            p=ImageAdjustments(exposure=.2,brightness=2,contrast=6,gamma=1.1,highlights=-10,shadows=8,
                whites=-3,blacks=-4,saturation=115,temperature=4,tint=-2,shadow_lift=8)
            settings=ImageUpscaleSettings(str(source),str(target),scale=1,backend='prep',prep_png16=True,prep_adjustments=p)
            ImagePreparationPipeline(settings).run()
            raw=subprocess.check_output([find_ffmpeg(),'-v','error','-i',str(target),'-f','rawvideo','-pix_fmt','rgba64le','-'])
            decoded=array.array('H');decoded.frombytes(raw)
            self.assertEqual(decoded[3::4],pixels[3::4])
            correct=transform(p)
            for i in (0,64,128,255):
                expected=correct(*(v/65535 for v in pixels[i*4:i*4+3]))
                self.assertLess(max(abs(decoded[i*4+c]/65535-expected[c]) for c in range(3)),.006)
            self.assertTrue(any(value%257 for value in decoded[:3]))

    def test_live_editor_latest_values_cache_resize_invalid_input_and_close(self):
        from video_upscaler_gui import VideoUpscalerApp
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'source.png'
            Image.new('RGB',(1600,900),(60,100,150)).save(source)
            root=Tk();root.withdraw();app=None;editor=None;errors=[]
            def pump(condition,timeout=10):
                end=time.monotonic()+timeout
                while time.monotonic()<end:
                    root.update();time.sleep(.01)
                    self.assertFalse(errors,errors)
                    if condition():return
                self.fail(editor.status.get() if editor else 'Editor not opened')
            try:
                with patch('video_upscaler_gui.messagebox.showerror',side_effect=lambda *a,**kw:errors.append(a)):
                    app=VideoUpscalerApp(root);app.prep_input.set(str(source));app._default_preparation_output()
                    app._preview_preparation();editor=app.prep_editor;editor.window.attributes('-alpha',0)
                    editor.mode.set('보정만');editor.schedule(0)
                    pump(lambda:editor.last_image is not None and 'ms' in editor.status.get())
                    self.assertEqual(editor.decode_count,1)
                    self.assertGreater(editor.last_image.width,640)
                    before=editor.last_image.getpixel((100,100));count=editor.render_count
                    started=time.perf_counter()
                    for i in range(30):app.prep_values['brightness'].set(str(i))
                    app.prep_values['brightness'].set('12');app.prep_values['gamma'].set('1.15')
                    pump(lambda:editor.render_count>count and 'ms' in editor.status.get() and editor.last_image.getpixel((100,100))!=before)
                    elapsed=time.perf_counter()-started
                    self.assertLess(elapsed,3)
                    self.assertEqual(editor.decode_count,1)
                    self.assertLessEqual(editor.render_count-count,2)
                    self.assertEqual(app._preparation_settings().prep_adjustments.gamma,1.15)
                    valid=editor.last_image
                    app.prep_values['gamma'].set('-')
                    pump(lambda:'숫자' in editor.status.get())
                    self.assertIs(editor.last_image,valid)
                    app.prep_values['gamma'].set('1.2');count=editor.render_count
                    pump(lambda:editor.render_count>count and 'ms' in editor.status.get())
                    editor.mode.set('원본만');editor.schedule(0);count=editor.render_count
                    pump(lambda:editor.render_count>count and 'ms' in editor.status.get())
                    self.assertEqual(editor.last_image.getpixel((100,100)),(60,100,150))
                    editor.window.geometry('1300x820');count=editor.render_count
                    pump(lambda:editor.render_count>count and 'ms' in editor.status.get())
                    self.assertEqual(editor.decode_count,1)
                    editor.close();editor.thread.join(timeout=2)
                    self.assertFalse(editor.thread.is_alive())
                    app._reset_preparation(False)
                    self.assertEqual(app._preparation_adjustments(),ImageAdjustments())
                    print(f'Live correction after rapid edits: {elapsed*1000:.0f}ms, decoded once')
            finally:
                if editor and not editor.closed:editor.close()
                for timer in root.tk.call('after','info'):root.after_cancel(timer)
                root.destroy()


if __name__=='__main__':unittest.main()
