"""Explicit image batches and full-depth video line protection integration."""
from pathlib import Path
import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
import external_control as control
from video_upscaler_core import (ImageUpscaleSettings, ImageUpscalePipeline, ImageDenoisePipeline,
    ImagePreparationPipeline, VideoDenoisePipeline, VideoDenoiseSettings, find_ffmpeg, find_ffprobe)
from video_line_protection import protect_video_lines


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.inputs=[]
        for folder in ('a','b','c'):
            directory=self.root/folder;directory.mkdir()
            image=directory/'same.png';Image.new('RGB',(32,24),(35,40,45)).save(image)
            self.inputs.append(str(image))

    def tearDown(self):self.temp.cleanup()

    def test_all_image_actions_batch_collision_and_cli(self):
        from upscaler_cli import parser
        for action,cls,kwargs in (
            ('upscale-image',ImageUpscalePipeline,dict(backend='lanczos',scale=2)),
            ('denoise-image',ImageDenoisePipeline,dict(backend='denoise',scale=1,denoise='high',protect_line_width=2)),
            ('prepare-image',ImagePreparationPipeline,dict(backend='prep',scale=1))):
            output=self.root/action
            args=parser().parse_args([action,'--input',*self.inputs,'--output',str(output)])
            self.assertEqual(args.input,self.inputs)
            spec=control.validate_job(dict(action=action,input=self.inputs,output=str(output)))
            self.assertEqual(spec['input'],self.inputs)
            pipeline=cls(ImageUpscaleSettings(self.inputs[0],str(output),input_paths=tuple(self.inputs),**kwargs))
            results=pipeline.run()
            self.assertEqual(len(results),3);self.assertEqual(len(set(results)),3)
            self.assertTrue(all(p.is_file() for p in results))
        for invalid in ([],self.inputs+[self.inputs[0]],[str(self.root)]):
            with self.assertRaises(ValueError):
                control.validate_job(dict(action='denoise-image',input=invalid,output=str(self.root/'invalid')))
        with self.assertRaises(ValueError):
            control.validate_job(dict(action='denoise-video',input=self.inputs,output=str(self.root/'bad.mov')))

    def test_gui_selection_defaults_reset_and_outputs(self):
        from tkinter import Tk
        from video_upscaler_gui import VideoUpscalerApp
        root=Tk();root.withdraw()
        try:
            app=VideoUpscalerApp(root)
            self.assertEqual(app.denoise_image_strength.get(),'강하게')
            self.assertEqual(app.denoise_image_line_width.get(),'2 px')
            self.assertEqual(app._clean_settings().protect_line_width,2)
            for key,get_settings,variable in (
                ('image',app._image_settings,app.image_input_path),
                ('prep',app._preparation_settings,app.prep_input)):
                with patch('video_upscaler_gui.filedialog.askopenfilenames',return_value=self.inputs):
                    app._choose_image_files(key)
                settings=get_settings()
                self.assertEqual(settings.input_paths,tuple(self.inputs))
                self.assertNotEqual(Path(settings.output_path).suffix,'.png')
                variable.set(self.inputs[1])
                self.assertEqual(app.image_selections[key],())
        finally:
            for timer in root.tk.call('after','info'):root.after_cancel(timer)
            root.destroy()


class VideoLineTests(unittest.TestCase):
    def test_cpu_modes_and_cuda_merge_keep_ten_bit_audio_and_frame_count(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source=root/'input.mov'
            subprocess.run([find_ffmpeg(),'-v','error','-f','lavfi','-i','testsrc2=size=128x96:rate=6:duration=0.5',
                '-f','lavfi','-i','sine=duration=0.5','-c:v','prores_ks','-profile:v','1','-pix_fmt','yuv422p10le',
                '-c:a','pcm_s16le',str(source)],check=True)
            for mode in ('general','shadow','glow','combined','none'):
                output=root/f'{mode}.mov'
                settings=VideoDenoiseSettings(str(source),str(output),codec='prores422',protect_line_width=2,
                    strength='none' if mode=='none' else 'strong',shadow_only=mode=='shadow',glow_only=mode=='glow',combined_clean=mode=='combined')
                VideoDenoisePipeline(settings).run()
                streams=json.loads(subprocess.check_output([find_ffprobe(),'-v','error','-show_streams','-of','json',str(output)]))['streams']
                self.assertEqual(streams[0]['pix_fmt'],'yuv422p10le')
                self.assertEqual(streams[0]['nb_frames'],'3')
                self.assertEqual(streams[1]['codec_type'],'audio')
            # Exercise the paired-original graph used by CUDA without requiring CUDA on CI.
            subprocess.run([find_ffmpeg(),'-v','error','-i',str(source),'-i',str(source),
                '-filter_complex',protect_video_lines(2),'-map','[vl_out]','-pix_fmt','gbrp16le',
                '-c:v','rawvideo','-f','rawvideo',str(root/'paired.raw')],check=True)
            self.assertEqual((root/'paired.raw').stat().st_size,128*96*6*3)


if __name__=='__main__':unittest.main()
