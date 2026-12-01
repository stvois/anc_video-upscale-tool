"""Pixel composition, synchronized seeking, alpha display and viewer lifecycle."""
import subprocess
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from tkinter import Tk
from unittest.mock import patch
from PIL import Image
from comparison_viewer import (ComparisonWindow, Media, MODES, PreviewSession,
                               common_range, compose, preview_size)
from video_upscaler_core import PipelineError, find_ffmpeg


class CompositionTests(unittest.TestCase):
    def test_all_modes_and_boundaries(self):
        a=Image.new('RGB',(4,2),(20,40,60)); b=Image.new('RGB',(4,2),(40,70,100))
        for mode in MODES.values():
            result=compose(a,b,mode)
            self.assertEqual(result.mode,'RGB')
        self.assertEqual(compose(a,b,'side').size,(8,2))
        self.assertEqual(compose(a,b,'stack').size,(4,4))
        self.assertEqual(compose(a,b,'overlay').getpixel((0,0)),(30,55,80))
        self.assertEqual(compose(a,b,'difference').getpixel((0,0)),(80,120,160))
        for mode in ('wipe','horizontal'):
            self.assertEqual(compose(a,b,mode,0).tobytes(),b.tobytes())
            self.assertEqual(compose(a,b,mode,1).tobytes(),a.tobytes())
        self.assertEqual(compose(a,b,'wipe').getpixel((0,0)),a.getpixel((0,0)))
        self.assertEqual(compose(a,b,'wipe').getpixel((3,0)),b.getpixel((0,0)))
        self.assertEqual(compose(a,b,'blink',blink_b=True).tobytes(),b.tobytes())
        self.assertEqual(compose(a,b,'blink',blink_b=False).tobytes(),a.tobytes())

    def test_common_timeline_and_size(self):
        a=Media('a',3840,2160,10,24,False,False,'rgb24','x')
        b=replace(a,path='b',duration=8)
        self.assertEqual(preview_size(a,False),(960,540))
        self.assertEqual(preview_size(a,True),(3840,2160))
        self.assertEqual(common_range(a,b,2),(0,6-1/24))
        start,end=common_range(a,b,-2)
        self.assertEqual(start,2)
        self.assertAlmostEqual(end,10-1/24)
        for offset in (20,float('nan'),float('inf')):
            with self.assertRaises(PipelineError): common_range(a,b,offset)
        with self.assertRaises(PipelineError): common_range(a,replace(b,image=True),0)


@unittest.skipUnless(find_ffmpeg(),'FFmpeg required')
class DecoderTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.root=Path(self.temp.name)
        self.video=self.root/'영상.mkv'
        # Exactly known RGB intensities at each frame (12fps, one second).
        raw=b''.join(bytes((i*15,40,80))*(64*48) for i in range(12))
        subprocess.run([find_ffmpeg(),'-v','error','-f','rawvideo','-pix_fmt','rgb24',
            '-s','64x48','-r','12','-i','pipe:0','-c:v','ffv1',str(self.video)],input=raw,check=True)

    def tearDown(self):
        # Windows may briefly defer releasing a killed decoder's input handle.
        for attempt in range(10):
            try:
                self.temp.cleanup(); break
            except OSError:
                if attempt==9: raise
                time.sleep(.05)

    def test_video_seek_play_and_cancellation(self):
        media=Media.probe(str(self.video)); self.assertFalse(media.image)
        session=PreviewSession()
        reader=session.reader(media,.25,(64,48),12,False)
        try:
            frame=next(reader)
            self.assertEqual(frame.getpixel((0,0)),(45,40,80))
        finally: reader.close()
        reader=session.reader(media,common_range(media,media,0)[1],(64,48),12,False)
        try:
            self.assertEqual(next(reader).getpixel((0,0)),(165,40,80))
        finally: reader.close()
        reader=session.reader(media,.25,(64,48),12,True)
        try:
            self.assertEqual(next(reader).getpixel((0,0)),(45,40,80))
            self.assertEqual(next(reader).getpixel((0,0)),(60,40,80))
            session.cancel()
        finally: reader.close()
        self.assertTrue(all(p.poll() is not None for p in session.processes))

    def test_white_alpha_and_aspect_padding(self):
        source=self.root/'투명.png'
        Image.new('RGBA',(32,16),(10,30,50,0)).save(source)
        media=Media.probe(str(source)); self.assertTrue(media.alpha)
        reader=PreviewSession().reader(media,0,(64,64),15,False)
        try:
            frame=next(reader)
            self.assertEqual(frame.getpixel((0,0)),(255,255,255))
            self.assertEqual(frame.getpixel((32,32)),(255,255,255))
        finally: reader.close()

    def test_window_video_controls_modes_save_and_close(self):
        root=Tk(); root.withdraw(); errors=[]
        viewer=None
        def pump(condition):
            deadline=time.monotonic()+10
            while time.monotonic()<deadline:
                root.update()
                if errors: self.fail(str(errors))
                if condition(): return
                time.sleep(.02)
            self.fail('Viewer timed out')
        try:
            with patch('comparison_viewer.messagebox.showerror',side_effect=lambda *a,**kw:errors.append(a)):
                viewer=ComparisonWindow(root,str(self.video),str(self.video)); viewer.window.withdraw()
                pump(lambda:viewer.frames is not None)
                for mode in MODES:
                    viewer.mode.set(mode); viewer.render()
                    self.assertIsNotNone(viewer.photo)
                viewer.seek_text.set('.25'); viewer.seek()
                pump(lambda:abs(viewer.current-.25)<.0001)
                self.assertEqual(viewer.frames[0].tobytes(),viewer.frames[1].tobytes())
                viewer.step(1); pump(lambda:abs(viewer.current-1/3)<.0001)
                viewer.toggle_play(); pump(lambda:viewer.current>.34)
                viewer.toggle_play()
                target=self.root/'compare.png'
                with patch('comparison_viewer.filedialog.asksaveasfilename',return_value=str(target)):
                    viewer.save()
                self.assertTrue(target.is_file())
                viewer.close()
                root.update()
                self.assertTrue(viewer.closed)
                self.assertTrue(all(p.poll() is not None for p in viewer.session.processes))
        finally:
            if viewer and not viewer.closed: viewer.close()
            root.destroy()

    def test_batch_completion_links_first_new_output_to_correct_original(self):
        from video_upscaler_gui import VideoUpscalerApp
        source=self.root/'input'; source.mkdir()
        destination=self.root/'output'; destination.mkdir()
        Image.new('RGB',(32,16),(20,40,60)).save(source/'a.png')
        Image.new('RGB',(32,16),(60,40,20)).save(source/'b.png')
        Image.new('RGB',(64,32),(20,40,60)).save(destination/'a_upscaled_2x.png')
        root=Tk(); root.withdraw()
        try:
            app=VideoUpscalerApp(root)
            app.image_input_path.set(str(source)); app.image_input_kind.set('folder')
            app.image_output_path.set(str(destination)); app.image_backend.set('일반 고품질 (Lanczos)')
            with patch('video_upscaler_gui.messagebox.showinfo'), patch('video_upscaler_gui.messagebox.showerror') as errors:
                app._start_image()
                deadline=time.monotonic()+10
                while time.monotonic()<deadline:
                    root.update()
                    if not app.worker.is_alive() and app.compare_result.get(): break
                    time.sleep(.02)
                self.assertFalse(errors.called)
                self.assertEqual(app.compare_original.get(),str(source/'b.png'))
                self.assertEqual(app.compare_result.get(),str(destination/'b_upscaled_2x.png'))
        finally:
            for timer in root.tk.call('after','info'):
                root.after_cancel(timer)
            root.destroy()


if __name__ == '__main__': unittest.main()
