"""IN/OUT selection, frame boundaries, offset validation and real playback."""
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from dataclasses import replace
from tkinter import Tk
from unittest.mock import patch
from types import SimpleNamespace
from tkinter import ttk
from comparison_viewer import ComparisonWindow, Media, parse_time, clip_bounds, frame_time
from precision_comparison import PrecisionComparisonWindow, find_mpv
from video_upscaler_core import PipelineError, find_ffmpeg


class RangeMathTests(unittest.TestCase):
    def test_time_formats_and_validation(self):
        self.assertEqual(parse_time('125.5'),125.5)
        self.assertEqual(parse_time('02:05.5'),125.5)
        self.assertEqual(parse_time('01:02:05.5'),3725.5)
        for text in ('','nan','inf','-1','00:60:00','01:60','1:2:3:4','a:b'):
            with self.assertRaises(ValueError):parse_time(text)

    def test_exclusive_out_and_shifted_common_interval(self):
        a=Media('a',64,48,2,12,False,False,'rgb24','x')
        b=Media('b',64,48,1,12,False,False,'rgb24','x')
        self.assertEqual(clip_bounds(a,b,0,(.25,.75)),(.25,8/12,.75))
        self.assertEqual(clip_bounds(a,b,0,(.25,4/12)),(.25,.25,4/12))
        self.assertEqual(clip_bounds(a,b,-.5,(.5,1.25)),(.5,14/12,1.25))
        for selection in ((.5,.25),(.2,.2),(-.1,.5),(.5,1.5),(.01,.02),(float('nan'),.5)):
            with self.assertRaises(PipelineError):clip_bounds(a,b,0,selection)
        with self.assertRaises(PipelineError):clip_bounds(a,b,.5,(.25,.75))
        # Matroska millisecond timestamps: nominal 7/12 is actually 0.583.
        rounded=replace(a,time_base=.001,frame_count=24)
        self.assertEqual(frame_time(rounded,7),.583)
        self.assertEqual(clip_bounds(rounded,rounded,0,(.167,.25)),(.167,.167,.25))
        self.assertEqual(clip_bounds(rounded,rounded,0,(.5,.583)),(.5,.5,.583))


@unittest.skipUnless(find_ffmpeg(),'FFmpeg required')
class RangePlaybackTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.source=Path(self.temp.name)/'video.mkv'
        data=b''.join(bytes((i*8,40,80))*(64*48) for i in range(24))
        subprocess.run([find_ffmpeg(),'-v','error','-f','rawvideo','-pix_fmt','rgb24',
            '-s','64x48','-r','12','-i','pipe:0','-c:v','ffv1',str(self.source)],input=data,check=True)
        self.root=Tk();self.root.withdraw();self.viewer=None;self.errors=[]

    def tearDown(self):
        if self.viewer and not self.viewer.closed:self.viewer.close()
        for timer in self.root.tk.call('after','info'):self.root.after_cancel(timer)
        self.root.destroy()
        for attempt in range(10):
            try:self.temp.cleanup();break
            except OSError:
                if attempt==9:raise
                time.sleep(.05)

    def pump(self,condition,timeout=12):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            self.root.update();time.sleep(.01)
            if self.errors:self.fail(str(self.errors))
            if condition():return
        self.fail(('Playback timed out',self.viewer.current,self.viewer.playing,self.viewer.status.get()))

    def run_checks(self,viewer_type):
        with patch('comparison_viewer.messagebox.showerror',side_effect=lambda *a,**kw:self.errors.append(a)):
            self.viewer=v=viewer_type(self.root,str(self.source),str(self.source))
            v.window.attributes('-alpha',0)
            self.pump(lambda:v.loaded and (v.native_ready if isinstance(v,PrecisionComparisonWindow) else v.frames is not None))
            ruler=v.time_scale
            theme=ttk.Style(self.root).theme_use()
            self.assertEqual(str(v.window.cget('background')),'#25282e')
            self.assertEqual(str(v.seek_entry.cget('style')),'Comparison.TEntry')
            # Drag IN and OUT over the full ruler, not a zoomed selection.
            for which,target,y in (('in',.25,17),('out',.75,62)):
                old=v._clip_range or (0,2)
                event=SimpleNamespace(x=ruler.x(old[0 if which=='in' else 1]),y=y)
                ruler.press(event)
                self.assertEqual(ruler.drag,which)
                with patch.object(v,'start',wraps=v.start) as start:
                    moved=SimpleNamespace(x=ruler.x(target),y=y)
                    ruler.motion(moved)
                    self.assertFalse(start.called,'Dragging must not restart decoders on each movement')
                    ruler.release(moved)
                    self.assertEqual(start.call_count,1)
            self.assertEqual(v._clip_range,(.25,.75))
            self.assertEqual((ruler.low,ruler.high),(0,2))
            old=v._clip_range
            ruler.press(SimpleNamespace(x=ruler.x(.25),y=17))
            ruler.motion(SimpleNamespace(x=ruler.x(1.5),y=17))
            self.assertLess(ruler.preview[0],ruler.preview[1])
            ruler.cancel();self.assertEqual(v._clip_range,old)
            # Resizing keeps time mapping stable; seeking remains range-clamped.
            self.assertAlmostEqual(ruler.timestamp(ruler.x(.5)),.5)
            ruler.press(SimpleNamespace(x=ruler.x(1.5),y=39))
            self.assertEqual(ruler.drag,'seek')
            ruler.release(SimpleNamespace(x=ruler.x(1.5),y=39))
            self.pump(lambda:not v.playing and v.current<.75)
            self.assertEqual(ttk.Style(self.root).theme_use(),theme)
            v.clear_clip()
            # Transport keys precede Entry cursor edits, Button invocation and
            # Scale movement, and are consumed once regardless of focus.
            for widget in (v.seek_entry,v.offset_entry,v.play_button,v.next_button,v.time_scale,v.canvas):
                widget.focus_force();self.root.update()
                original_text=v.seek_text.get();original_offset=v.offset.get()
                with patch.object(v,'toggle_play') as play,patch.object(v,'step') as step:
                    for key in ('space','Left','Right'):
                        widget.event_generate('<KeyPress-'+key+'>')
                        widget.event_generate('<KeyRelease-'+key+'>')
                        # Generated keys dispatch synchronously. Do not pump
                        # asynchronous player clock updates into the text check.
                    self.assertEqual(play.call_count,1,(widget,play.call_count))
                    self.assertEqual([call.args for call in step.call_args_list],[(-1,),(1,)],widget)
                self.assertEqual(v.seek_text.get(),original_text)
                self.assertEqual(v.offset.get(),original_offset)
            # Holding Space does not rapidly toggle playback on auto-repeat.
            with patch.object(v,'toggle_play') as play:
                v.canvas.focus_force();self.root.update()
                v.canvas.event_generate('<KeyPress-space>')
                v.canvas.event_generate('<KeyPress-space>')
                v.canvas.event_generate('<KeyRelease-space>');self.root.update()
                self.assertEqual(play.call_count,1)
            if isinstance(v,PrecisionComparisonWindow):
                v.start(.5);self.pump(lambda:abs(v.current-.5)<1e-5)
                # start() sets the UI clock optimistically; wait for the actual
                # native seek to finish before testing an independent frame key.
                deadline=time.monotonic()+3
                while True:
                    v.responses.pop(920,None);v.native.command('get_property','seeking',request=920)
                    self.pump(lambda:920 in v.responses)
                    if v.responses[920].get('data') is False:break
                    self.assertLess(time.monotonic(),deadline)
                v.native.command('keypress','RIGHT')
                self.pump(lambda:v.current>.55 and not v.playing)
                self.assertAlmostEqual(v.current,frame_time(v.a,7),places=5)
                v.native.command('keypress','LEFT')
                self.pump(lambda:abs(v.current-.5)<1e-5)
                v.native.command('keypress','SPACE');self.pump(lambda:v.playing and v.current>.6)
                v.native.command('keypress','SPACE');self.pump(lambda:not v.playing)
                v.start(0)
            v.clip_in.set('00:00:00.250');v.clip_out.set('00:00:00.750')
            v.clip_loop.set(False);v.apply_clip()
            self.pump(lambda:abs(v.current-.25)<1e-5)
            self.assertTrue(v.clip_enabled.get())
            self.assertEqual(v._clip_range,(.25,.75))
            self.assertAlmostEqual(v.start_time,.25)
            self.assertAlmostEqual(v.end_time,frame_time(v.a,8))
            v.toggle_play()
            self.pump(lambda:not v.playing and v.current>=.6)
            self.assertLess(v.current,.75)
            v.step(1)
            self.pump(lambda:not v.playing)
            self.assertLess(v.current,.75)
            v.start(0);self.pump(lambda:abs(v.current-.25)<1e-5)
            v.clip_loop.set(True);v.change_clip_loop();v.toggle_play()
            seen=[];wraps=0;last=v.current;end=time.monotonic()+4
            while time.monotonic()<end and wraps<2:
                self.root.update();time.sleep(.01)
                if v.current<last-.15:wraps+=1
                if v.playing:seen.append(v.current)
                last=v.current
            self.assertGreaterEqual(wraps,2,seen)
            self.assertTrue(all(.25-1e-5<=t<.75 for t in seen),seen)
            if v.playing:v.toggle_play()
            # Current→OUT includes the marked frame, while OUT itself is exclusive.
            v.start(.5);self.pump(lambda:abs(v.current-.5)<1e-5)
            v.mark_clip('out')
            self.assertAlmostEqual(v._clip_range[1],frame_time(v.a,7))
            # Bad edits must not replace a valid committed range.
            previous=v._clip_range
            with patch('comparison_viewer.messagebox.showerror') as error:
                v.clip_in.set('2');v.apply_clip();self.assertTrue(error.called)
            self.assertEqual(v._clip_range,previous)
            v.clear_clip()
            self.assertIsNone(v._clip_range)
            v.start(.9,True);self.pump(lambda:v.current>1)
            v.toggle_play()
            # A range ending at the actual file end must repeat too.
            v.clip_in.set('1.5');v.clip_out.set('2');v.clip_loop.set(True);v.apply_clip()
            v.toggle_play();wraps=0;last=v.current;deadline=time.monotonic()+4
            while time.monotonic()<deadline and wraps<2:
                self.root.update();time.sleep(.01)
                if v.current<last-.15:wraps+=1
                last=v.current
            self.assertGreaterEqual(wraps,2)
            v.toggle_play()
            # Single-frame selections and replay after OUT should not get stuck at EOF.
            v.clip_in.set('.5');v.clip_out.set(str(7/12));v.clip_loop.set(False);v.apply_clip()
            v.toggle_play();self.pump(lambda:not v.playing)
            self.assertAlmostEqual(v.current,.5,places=5)
            v.toggle_play();self.pump(lambda:not v.playing)
            self.assertAlmostEqual(v.current,.5,places=5)
            if isinstance(v,PrecisionComparisonWindow):
                v.clear_clip();v.start(.25);self.pump(lambda:abs(v.current-.25)<1e-5)
                v.native.command('keypress','i')
                self.pump(lambda:v._clip_range is not None and abs(v._clip_range[0]-.25)<1e-5)
                v.start(.5);self.pump(lambda:abs(v.current-.5)<1e-5)
                v.native.command('keypress','o')
                self.pump(lambda:abs(v._clip_range[1]-frame_time(v.a,7))<1e-5)
                self.assertFalse(v.command_errors,v.command_errors)

    def test_cpu_range_stop_loop_marks_and_reset(self):
        self.run_checks(ComparisonWindow)

    @unittest.skipUnless(find_mpv(),'GPU player required')
    def test_gpu_range_stop_loop_marks_and_reset(self):
        self.run_checks(PrecisionComparisonWindow)


if __name__=='__main__':unittest.main()
