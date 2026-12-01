"""High precision composition and actual native GPU/IPC regression checks."""
import array
import math
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from tkinter import Tk
from unittest.mock import patch
from PIL import Image
from precision_comparison import (PrecisionComparisonWindow, aspect_ratio, filter_graph,
                                  find_mpv, number, divider_ass, divider_geometry)
from comparison_viewer import MODES
from video_upscaler_core import find_ffmpeg, probe_image


class PrecisionMathTests(unittest.TestCase):
    def test_divider_tracks_video_bounds_and_mode(self):
        dimensions={'w':1000,'h':800,'ml':0,'mr':0,'mt':100,'mb':100}
        self.assertEqual(divider_geometry('wipe',dimensions,.5),(500,100,700,1000,800))
        self.assertEqual(divider_geometry('horizontal',dimensions,.25),(250,0,1000,1000,800))
        self.assertIn(r'\p1',divider_ass('wipe',dimensions,.5))
        self.assertEqual(divider_ass('side',dimensions,.5),'')
        self.assertEqual(divider_ass('wipe',{},.5),'')

    def test_precise_controls_and_no_8bit_filter(self):
        self.assertIsNone(aspect_ratio('원본'))
        self.assertAlmostEqual(aspect_ratio('2.35'),2.35)
        self.assertAlmostEqual(aspect_ratio('239:100'),2.39)
        for value in ('nan','inf','1:0','1:2:3','-1'):
            with self.assertRaises(ValueError): aspect_ratio(value)
        self.assertEqual(number('37.125',0,100),37.125)
        for mode in MODES.values():
            graph=filter_graph(mode,64,32,.37125)
            self.assertIn('gbrp16le',graph)
            self.assertNotIn('rgb24',graph)
            self.assertNotIn('yuv420p',graph)

    @unittest.skipUnless(find_ffmpeg(),'FFmpeg required')
    def test_all_graphs_are_valid_and_retain_sub_8bit_values(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            source=root/'source.png'
            pixels=array.array('H',(v for y in range(16) for x in range(64) for v in (1000+x*37,2000+x*29,3000+x*17)))
            subprocess.run([find_ffmpeg(),'-v','error','-f','rawvideo','-pix_fmt','rgb48le','-s','64x16',
                '-i','pipe:0','-frames:v','1',str(source)],input=pixels.tobytes(),check=True)
            for mode,alpha in [(m,False) for m in MODES.values()]+[('difference',True)]:
                graph=filter_graph(mode,64,16,alpha=alpha).replace('[vid1]','[0:v]').replace('[vid2]','[1:v]')
                result=subprocess.check_output([find_ffmpeg(),'-v','error','-i',str(source),'-i',str(source),
                    '-filter_complex',graph,'-map','[vo]','-frames:v','1','-f','rawvideo','-pix_fmt','rgb48le','-'])
                if mode!='difference':
                    values=array.array('H'); values.frombytes(result)
                    self.assertTrue(any(v%257 for v in values),mode)


@unittest.skipUnless(find_mpv() and find_ffmpeg(),'Native player/FFmpeg required')
class NativeTests(unittest.TestCase):
    def test_gpu_output_full_resolution_controls_playback_and_16bit_snapshot(self):
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)
            source=folder/'10bit.mkv'
            pixels=array.array('H',(x*64 for y in range(16) for x in range(1024) for _ in range(3)))
            subprocess.run([find_ffmpeg(),'-v','error','-f','rawvideo','-pix_fmt','rgb48le','-s','1024x16',
                '-r','12','-i','pipe:0','-vf','format=gbrp10le','-c:v','ffv1',str(source)],input=pixels.tobytes()*24,check=True)
            root=Tk(); root.withdraw(); errors=[]; viewer=None
            def pump(condition):
                deadline=time.monotonic()+15
                while time.monotonic()<deadline:
                    root.update(); time.sleep(.02)
                    if errors: self.fail(str(errors))
                    if condition(): return
                self.fail('Native viewer timed out')
            try:
                with patch('precision_comparison.messagebox.showerror',side_effect=lambda *a,**kw:errors.append(a)):
                    viewer=PrecisionComparisonWindow(root,str(source),str(source))
                    viewer.window.attributes('-alpha',0)
                    pump(lambda:viewer.native_format in ('gbrp16','gbrp16le') and viewer.output_verified)
                    self.assertEqual(viewer._size(),(1024,16))
                    self.assertIn('gbrp16',viewer.native_format)
                    target=folder/'precision.png'
                    with patch('precision_comparison.filedialog.asksaveasfilename',return_value=str(target)):
                        viewer.save()
                    pump(lambda:target.exists() and target.stat().st_size>0)
                    self.assertIn(probe_image(str(target)).pixel_format,('rgb48le','rgb48be','rgba64le','rgba64be'))
                    raw=subprocess.check_output([find_ffmpeg(),'-v','error','-i',str(target),'-f','rawvideo','-pix_fmt','rgb48le','-'])
                    values=array.array('H'); values.frombytes(raw)
                    self.assertGreater(len(set(values[::3])),256)
                    self.assertTrue(all(abs(values[i]-values[i+1])<=1 and abs(values[i]-values[i+2])<=1
                                        for i in range(0,len(values),3)), 'Guide must not be burned into precision PNG')
                    dimensions=viewer.osd
                    x=int(dimensions['ml']+(dimensions['w']-dimensions['ml']-dimensions['mr'])*.25)
                    y=int(dimensions['h']/2)
                    viewer.native.command('mouse',x,y,0,'single')
                    pump(lambda:abs(viewer.position.get()-25)<1)
                    viewer.native.command('keydown','MBTN_LEFT')
                    pump(lambda:viewer.divider_drag)
                    x=int(dimensions['ml']+(dimensions['w']-dimensions['ml']-dimensions['mr'])*.75)
                    viewer.native.command('mouse',x,y)
                    pump(lambda:abs(viewer.position.get()-75)<1)
                    pump(lambda:viewer.last_graph==viewer.graph() and viewer.rebuild_id is None)
                    viewer.native.command('keyup','MBTN_LEFT')
                    pump(lambda:not viewer.divider_drag)
                    overlay=folder/'window.png'
                    viewer.native.command('screenshot-to-file',str(overlay),'window',request=931)
                    pump(lambda:overlay.exists() and overlay.stat().st_size>0)
                    with Image.open(overlay) as image:
                        pixels=image.convert('RGB').tobytes()
                    yellow=sum(1 for i in range(0,len(pixels),3)
                               if pixels[i]>150 and pixels[i+1]>100 and pixels[i+2]<120 and pixels[i]>pixels[i+2]+50)
                    self.assertGreater(yellow,20,'GPU divider/handle must be visibly rendered')
                    for name in MODES:
                        viewer.mode.set(name); viewer.render()
                        pump(lambda:viewer.rebuild_id is None and viewer.native.commands.empty())
                        self.assertIsNone(viewer.native.process.poll(),name)
                    viewer.mode.set('세로 슬라이더')
                    viewer.split_percent.set('37.125'); viewer.apply_split()
                    self.assertAlmostEqual(viewer.position.get(),37.125)
                    viewer.scale_percent.set('125.5'); viewer.apply_scale()
                    viewer.aspect.set('직접 입력'); viewer.aspect_custom.set('239:100'); viewer.apply_view()
                    viewer.native.command('get_property','video-zoom',request=910)
                    viewer.native.command('get_property','video-aspect-override',request=911)
                    pump(lambda:910 in viewer.responses and 911 in viewer.responses)
                    self.assertAlmostEqual(float(viewer.responses[910]['data']),math.log2(1.255),places=5)
                    self.assertAlmostEqual(float(viewer.responses[911]['data']),2.39,places=5)
                    old_width=viewer.osd['w']
                    viewer.window.geometry('1400x950')
                    pump(lambda:viewer.osd.get('w')!=old_width)
                    viewer.reset_view()
                    viewer.start(.5); pump(lambda:abs(viewer.current-.5)<.05)
                    viewer.toggle_play(); pump(lambda:viewer.current>.7)
                    viewer.toggle_play()
                    self.assertFalse(viewer.command_errors,viewer.command_errors)
                    player=viewer.native
                    viewer.close(); root.update()
                    self.assertIsNotNone(player.process.poll())
            finally:
                if viewer and not viewer.closed: viewer.close()
                for timer in root.tk.call('after','info'): root.after_cancel(timer)
                root.destroy()


if __name__=='__main__': unittest.main()
