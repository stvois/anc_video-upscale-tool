"""GUI work-list management and real per-file outcomes for all five tabs."""
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from tkinter import Tk
from PIL import Image

from video_upscaler_core import find_ffmpeg, PipelineError, PipelineCancelled
from video_upscaler_gui import VideoUpscalerApp


class WorkListTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
        self.images=[];self.videos=[]
        for name in ('a','b'):
            folder=self.base/name;folder.mkdir();image=folder/'same.png';Image.new('RGB',(32,24),(40,45,50)).save(image)
            self.images.append(str(image));self.videos.append(str(folder/'same.mp4'))
        subprocess.run([find_ffmpeg(),'-v','error','-f','lavfi','-i','testsrc2=size=64x48:rate=6:duration=0.5',
                        '-c:v','libx264',self.videos[0]],check=True)
        Path(self.videos[1]).write_bytes(Path(self.videos[0]).read_bytes())
        self.root=Tk();self.root.withdraw();self.app=VideoUpscalerApp(self.root)
        self.errors=[]
        self.patches=[patch('tkinter.messagebox.showinfo'),patch('tkinter.messagebox.showerror',side_effect=lambda *a,**kw:self.errors.append(a))]
        for p in self.patches:p.start()

    def tearDown(self):
        if self.app.worker:self.app.worker.join(timeout=10)
        for timer in self.root.tk.call('after','info'):self.root.after_cancel(timer)
        self.root.destroy()
        for p in self.patches:p.stop()
        self.temp.cleanup()

    def pump(self,condition=lambda:True):
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            self.root.update();time.sleep(.01)
            if condition():return
        self.fail('GUI work-list timeout')

    def process(self):
        self.pump(lambda:self.app.worker is not None and not self.app.worker.is_alive() and self.app._active_queue is None)
        self.assertFalse(self.errors,self.errors)

    def test_add_deduplicate_remove_clear_and_format_targets_all_tabs(self):
        app=self.app
        for key in app.work_lists:
            paths=self.videos if key in app.video_selections else self.images
            self.assertTrue(app._append_queue_files(key,paths))
            self.pump();view=app.work_lists[key]
            self.assertEqual(len(view['pairs']),2)
            self.assertEqual(len({b for a,b in view['pairs']}),2)
            output=self.base/(key+'_custom')
            app._queue_variables()[key][1].set(str(output));self.pump()
            app._append_queue_files(key,[paths[1]]);self.pump()
            self.assertEqual(len(view['pairs']),2)
            self.assertEqual(app._queue_variables()[key][1].get(),str(output))
            view['tree'].selection_set('0');app._remove_queue_files(key);self.pump()
            self.assertEqual(len(view['pairs']),1)
            self.assertEqual(view['pairs'][0][0],paths[1])
            self.assertEqual(Path(view['pairs'][0][1]).parent,output)
            app._clear_queue_files(key);self.pump()
            self.assertEqual(view['pairs'],[])
            self.assertEqual(app._queue_variables()[key][0].get(),'')
        app._append_queue_files('video',self.videos);app.output_format.set('MP4 H.264 (호환성 우선)');self.pump()
        self.assertTrue(all(b.endswith('.mp4') for a,b in app.work_lists['video']['pairs']))
        self.assertFalse(app.output_path.get().endswith('.mp4'))

    def test_image_status_complete_skipped_and_error(self):
        app=self.app
        for key in ('image','denoise','prep'):
            app._append_queue_files(key,self.images);self.pump()
            if key=='image':app.image_backend.set('일반 고품질 (Lanczos)')
            if key=='denoise':app.denoise_image_device.set('CPU')
            app._start_image(denoise_only=key=='denoise',prep_only=key=='prep');self.process()
            self.assertEqual(set(app.work_lists[key]['states'].values()),{'완료'})
            app._start_image(denoise_only=key=='denoise',prep_only=key=='prep');self.process()
            self.assertEqual(set(app.work_lists[key]['states'].values()),{'건너뜀'})
        app._clear_queue_files('image');app._append_queue_files('image',self.images);self.pump()
        app.image_output_path.set(str(self.base/'failed'));self.pump()
        with patch('video_upscaler_core.ImageUpscalePipeline._normalize',side_effect=PipelineError('test failure')):
            app._start_image();self.pump(lambda:not app.worker.is_alive() and app._active_queue is None)
        self.assertEqual(list(app.work_lists['image']['states'].values()),['오류','미처리'])
        self.assertEqual(len(self.errors),1)

    def test_video_batches_real_results_and_cancellation(self):
        app=self.app
        for key in ('video','clean'):
            app._append_queue_files(key,self.videos);self.pump()
            if key=='video':app.backend.set('일반 고품질 (Lanczos)')
            app._start_video_queue(key);self.process()
            self.assertEqual(set(app.work_lists[key]['states'].values()),{'완료'})
            self.assertTrue(all(Path(b).is_file() for a,b in app.work_lists[key]['pairs']))
        app.output_path.set(str(self.base/'cancelled'));self.pump()
        def cancel(pipeline):
            app.cancel_event.set();raise PipelineCancelled('test stop')
        with patch('batch_queue.VideoUpscalePipeline.run',cancel):
            app._start_video_queue('video')
            self.pump(lambda:not app.worker.is_alive() and app._active_queue is None)
        self.assertEqual(list(app.work_lists['video']['states'].values()),['중지','미처리'])
        self.assertFalse((self.base/'cancelled').exists())

    def test_small_window_keeps_processing_buttons_visible(self):
        self.root.deiconify();self.root.geometry('980x800')
        app=self.app;app.notebook.select(app.prep_tab)
        self.pump();self.root.geometry('980x800');self.pump()
        app._resize_tab_viewport();self.pump()
        bottom=app.run_button.winfo_rooty()+app.run_button.winfo_height()
        self.assertLessEqual(bottom,self.root.winfo_rooty()+self.root.winfo_height())
        app.tab_canvas.yview_moveto(1);self.pump()
        tree=app.work_lists['prep']['tree']
        self.assertLess(tree.winfo_rooty(),app.run_button.winfo_rooty())


if __name__=='__main__':unittest.main()
