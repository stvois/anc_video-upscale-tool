"""High precision composition and actual native GPU/IPC regression checks."""
import array
import math
from contextlib import nullcontext
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from tkinter import Tk
from unittest.mock import patch
from PIL import Image
from precision_comparison import (PrecisionComparisonWindow, aspect_ratio, filter_graph,
                                  find_mpv, number, divider_ass, divider_geometry, output_format, OUTPUT_MODES, packing_for_size)
from comparison_viewer import MODES
from video_upscaler_core import find_ffmpeg, probe_image


class PrecisionMathTests(unittest.TestCase):
    def test_source_aware_output_selection(self):
        self.assertEqual(output_format(OUTPUT_MODES[0],8),'rgba8')
        self.assertEqual(output_format(OUTPUT_MODES[0],10),'rgb10_a2')
        self.assertEqual(output_format(OUTPUT_MODES[0],16),'rgb10_a2')
        self.assertEqual(output_format(OUTPUT_MODES[1],10),'rgba8')
        self.assertEqual(output_format(OUTPUT_MODES[3],10),'rgba16f')
        self.assertEqual(packing_for_size(4412,1892),'side')
        self.assertEqual(packing_for_size(8824,3784),'stack')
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
    def test_gpu_wipe_pixels_and_alpha_matte(self):
        cases=[('RGB',(200,20,20),(20,20,200),False),('RGBA',(100,150,200,128),(177,202,227),False),
               ('RGB',(200,20,20),(20,20,200),True)]
        for mode,first,second,vertical in cases:
            with self.subTest(mode=mode,vertical=vertical),tempfile.TemporaryDirectory() as temp, \
                 (patch('precision_comparison.packing_for_size',return_value='stack') if vertical else nullcontext()):
                folder=Path(temp); a=folder/'a.png'; b=folder/'b.png'
                Image.new(mode,(320,180),first).save(a)
                Image.new('RGB',(320,180),second).save(b)
                root=Tk();root.withdraw(); viewer=None
                def pump(condition):
                    end=time.monotonic()+12
                    while time.monotonic()<end:
                        root.update();time.sleep(.01)
                        if condition():return
                    self.fail('GPU color check timed out')
                try:
                    viewer=PrecisionComparisonWindow(root,str(a),str(b));viewer.window.attributes('-alpha',0)
                    pump(lambda:viewer.output_verified)
                    self.assertEqual(viewer.applied_output,'rgba8')
                    viewer.split_percent.set('25');viewer.apply_split()
                    screen=folder/'screen.png'
                    viewer.native.command('screenshot-to-file',str(screen),'window',request=946)
                    pump(lambda:viewer.responses.get(946,{}).get('error')=='success')
                    d=viewer.osd; left=d['ml'];width=d['w']-left-d['mr']
                    with Image.open(screen) as raw:
                        image=raw.convert('RGB')
                        c1=image.getpixel((round(left+width*.1),round(d['h']/2)))
                        c2=image.getpixel((round(left+width*.9),round(d['h']/2)))
                    if mode=='RGB':
                        self.assertGreater(c1[0]-c1[2],100)
                        self.assertGreater(c2[2]-c2[0],100)
                    else:
                        self.assertTrue(all(abs(x-y)<=2 for x,y in zip(c1,c2)),(c1,c2))
                    self.assertFalse(viewer.command_errors)
                finally:
                    if viewer and not viewer.closed:viewer.close()
                    for timer in root.tk.call('after','info'):root.after_cancel(timer)
                    root.destroy()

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
                    self.assertEqual(viewer.a.bit_depth,10)
                    self.assertEqual(viewer.applied_output,'rgb10_a2')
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
                    original_graph=viewer.last_graph
                    original_time=viewer.current
                    peak_queue=0
                    with patch.object(viewer.native,'command',wraps=viewer.native.command) as commands:
                        for i in range(60):
                            viewer.split_percent.set(str(10+i*1.25)); viewer.apply_split()
                            root.update(); time.sleep(.002)
                            peak_queue=max(peak_queue,viewer.native.commands.qsize())
                        viewer.split_percent.set('87.5'); viewer.apply_split()
                        viewer.native.command('get_property','glsl-shader-opts',request=940)
                        pump(lambda:940 in viewer.responses)
                        self.assertAlmostEqual(float(viewer.responses[940]['data']['cmp_position']),.875)
                        self.assertFalse(any(call.args and call.args[0]=='seek' for call in commands.call_args_list))
                        self.assertFalse(any(len(call.args)>1 and call.args[1]=='lavfi-complex' for call in commands.call_args_list))
                    self.assertEqual(viewer.last_graph,original_graph)
                    self.assertAlmostEqual(viewer.current,original_time)
                    self.assertLessEqual(peak_queue,5,'Slider requests must not build up a backlog')
                    viewer.mode.set('단독 보기 (A/B)'); viewer.single_side.set('A'); viewer.zoom.set('결과 100% (드래그 이동)')
                    viewer.start(viewer.current); viewer.render()
                    pump(lambda:viewer.osd.get('w',0)-viewer.osd.get('ml',0)-viewer.osd.get('mr',0)==1024)
                    gpu_gradient=folder/'gpu-gradient.png'
                    viewer.native.command('screenshot-to-file',str(gpu_gradient),'window',request=942)
                    pump(lambda:viewer.responses.get(942,{}).get('error')=='success')
                    raw_gpu=subprocess.check_output([find_ffmpeg(),'-v','error','-i',str(gpu_gradient),
                        '-f','rawvideo','-pix_fmt','rgb48le','-'])
                    gpu_values=array.array('H'); gpu_values.frombytes(raw_gpu)
                    dims=viewer.osd; midrow=int(dims['h']/2)
                    visible=[gpu_values[(midrow*dims['w']+x)*3]
                             for x in range(int(dims['ml']),int(dims['w']-dims['mr']))]
                    self.assertGreater(len(set(visible)),256,'GPU shader must retain more than 8-bit gradations')
                    # A/B is one menu item; switching and wheel/pan only change
                    # GPU display properties, preserving the cached 10-bit frame.
                    saved_graph=viewer.last_graph;saved_time=viewer.current
                    with patch.object(viewer.native,'command',wraps=viewer.native.command) as commands:
                        viewer.single_button.invoke()
                        self.assertEqual(viewer.comparison_mode(),'result')
                        viewer.native.command('get_property','glsl-shader-opts',request=950)
                        pump(lambda:950 in viewer.responses)
                        self.assertEqual(int(viewer.responses[950]['data']['cmp_mode']),8)
                        viewer.single_button.invoke()
                        self.assertEqual(viewer.comparison_mode(),'original')
                        viewer.native.command('get_property','glsl-shader-opts',request=951)
                        pump(lambda:951 in viewer.responses)
                        self.assertEqual(int(viewer.responses[951]['data']['cmp_mode']),7)
                        viewer.scale_percent.set('150');viewer.apply_scale()
                        pump(lambda:viewer.osd.get('w',0)-viewer.osd.get('ml',0)-viewer.osd.get('mr',0)==1536)
                        dims=dict(viewer.osd);x=int(dims['w']*.3);y=int(dims['h']*.5)
                        old_width=dims['w']-dims['ml']-dims['mr']
                        anchor=(x-dims['ml'])/old_width
                        viewer.native.command('mouse',x,y)
                        viewer.native.command('keypress','WHEEL_UP')
                        pump(lambda:abs(float(viewer.scale_percent.get())-165)<.001)
                        pump(lambda:abs((viewer.osd['w']-viewer.osd['ml']-viewer.osd['mr'])/old_width-1.1)<.005)
                        self.assertAlmostEqual((x-viewer.osd['ml'])/(viewer.osd['w']-viewer.osd['ml']-viewer.osd['mr']),anchor,delta=.003)
                        left=viewer.osd['ml'];top=viewer.osd['mt']
                        viewer.native.command('mouse',100,100)
                        viewer.native.command('keydown','MBTN_LEFT')
                        pump(lambda:getattr(viewer,'drag_origin',())[:2]==(100,100))
                        viewer.native.command('mouse',180,140)
                        pump(lambda:abs(viewer.osd['ml']-left-80)<=2)
                        self.assertAlmostEqual(viewer.osd['mt']-top,40,delta=2)
                        viewer.native.command('keyup','MBTN_LEFT')
                        viewer.native.command('keypress','WHEEL_DOWN')
                        pump(lambda:abs(float(viewer.scale_percent.get())-150)<.001)
                        viewport=(viewer.zoom.get(),viewer.scale_percent.get(),viewer.pan_x.get(),viewer.pan_y.get())
                        for side in ('B','A'):
                            viewer.native.command('keypress','TAB')
                            pump(lambda:viewer.single_side.get()==side)
                            self.assertEqual((viewer.zoom.get(),viewer.scale_percent.get(),viewer.pan_x.get(),viewer.pan_y.get()),viewport)
                        state=(viewer.mode.get(),viewer.single_side.get(),viewer.current,viewer.playing)
                        viewer.native.command('keypress','MBTN_MID')
                        pump(lambda:viewer.zoom.get()=='화면 맞춤' and all(viewer.osd.get(k,-2)>=-1 for k in ('ml','mr','mt','mb')))
                        self.assertEqual(float(viewer.scale_percent.get()),100)
                        self.assertEqual(float(viewer.pan_x.get()),0)
                        self.assertEqual(float(viewer.pan_y.get()),0)
                        self.assertEqual((viewer.mode.get(),viewer.single_side.get(),viewer.current,viewer.playing),state)
                        self.assertFalse(any(c.args and c.args[0]=='seek' for c in commands.call_args_list))
                        self.assertFalse(any(len(c.args)>1 and c.args[1]=='lavfi-complex' for c in commands.call_args_list))
                    self.assertEqual(viewer.last_graph,saved_graph)
                    self.assertAlmostEqual(viewer.current,saved_time)
                    self.assertEqual(viewer.applied_output,'rgb10_a2')
                    viewer.zoom.set('화면 맞춤');viewer.change_zoom()
                    self.assertEqual(float(viewer.pan_x.get()),0)
                    self.assertEqual(float(viewer.pan_y.get()),0)
                    viewer.reset_view()
                    viewer.quality.set('창 맞춤 고속');viewer.render()
                    pump(lambda:viewer.rebuild_id is None)
                    cached_graph=viewer.last_graph
                    for name in MODES:
                        viewer.mode.set(name); viewer.render()
                        pump(lambda:viewer.rebuild_id is None and viewer.native.commands.empty())
                        self.assertIsNone(viewer.native.process.poll(),name)
                        self.assertEqual(viewer.last_graph,cached_graph,name)
                    viewer.mode.set('세로 슬라이더')
                    viewer.split_percent.set('37.125'); viewer.apply_split()
                    self.assertAlmostEqual(viewer.position.get(),37.125)
                    viewer.scale_percent.set('125.5'); viewer.apply_scale()
                    viewer.aspect.set('직접 입력'); viewer.aspect_custom.set('239:100'); viewer.apply_view()
                    viewer.native.command('get_property','video-zoom',request=910)
                    viewer.native.command('get_property','video-scale-x',request=911)
                    pump(lambda:910 in viewer.responses and 911 in viewer.responses)
                    self.assertAlmostEqual(float(viewer.responses[910]['data']),math.log2(1.255),places=5)
                    self.assertAlmostEqual(float(viewer.responses[911]['data']),16*2.39/(1024*2),places=5)
                    old_width=viewer.osd['w']
                    viewer.window.geometry('1400x950')
                    pump(lambda:viewer.osd.get('w')!=old_width)
                    viewer.reset_view()
                    viewer.start(.5); pump(lambda:abs(viewer.current-.5)<.05)
                    viewer.toggle_play(); pump(lambda:viewer.current>.7)
                    viewer.toggle_play()
                    for choice,expected in ((OUTPUT_MODES[1],'8비트'),(OUTPUT_MODES[3],'16F'),(OUTPUT_MODES[2],'10비트')):
                        viewer.output_mode.set(choice); viewer.restart_output()
                        pump(lambda:viewer.output_verified and viewer.actual_output==expected)
                    self.assertFalse(viewer.command_errors,viewer.command_errors)
                    player=viewer.native
                    viewer.close(); root.update()
                    self.assertIsNotNone(player.process.poll())
            finally:
                if viewer and not viewer.closed: viewer.close()
                for timer in root.tk.call('after','info'): root.after_cancel(timer)
                root.destroy()


if __name__=='__main__': unittest.main()
