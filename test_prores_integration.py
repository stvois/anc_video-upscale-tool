"""Verify the actual MOV codec, profile, pixel format and audio."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from video_upscaler_core import (VideoDenoiseSettings, VideoDenoisePipeline,
                                 UpscaleSettings, VideoUpscalePipeline,
                                 find_ffmpeg, find_ffprobe)


class ProResTests(unittest.TestCase):
    def test_gui_default_and_bitrate_lock_use_lt(self):
        from tkinter import Tk
        from video_upscaler_gui import VideoUpscalerApp
        root=Tk();root.withdraw()
        try:
            app=VideoUpscalerApp(root)
            self.assertEqual(app.output_format.get(),'MOV Apple ProRes 422 LT (편집용)')
            self.assertEqual(app.clean_codec.get(),'MOV Apple ProRes 422 LT')
            self.assertEqual(app._clean_suffix(),'.mov')
            self.assertEqual(app._clean_settings().codec,'prores422')
            self.assertEqual(str(app.clean_bitrate_check.cget('state')),'disabled')
            self.assertEqual(str(app.clean_bitrate_entry.cget('state')),'disabled')
            self.assertEqual(app._settings().codec,'prores422')
            for variable in (app.output_format,app.clean_codec):
                variable.set('MP4 H.264 (호환성 우선)' if variable is app.output_format else 'H.264 (호환성 우선)')
                app.upscale_preserve_bitrate.set(True);app.clean_preserve_bitrate.set(True)
                variable.set('MOV Apple ProRes 422 LT (편집용)' if variable is app.output_format else 'MOV Apple ProRes 422 LT')
            for settings in (app._settings(),app._clean_settings()):
                self.assertFalse(settings.preserve_bitrate);self.assertEqual(settings.minimum_mbps,0)
        finally:
            for timer in root.tk.call('after','info'):root.after_cancel(timer)
            root.destroy()

    @unittest.skipUnless(find_ffmpeg(),'FFmpeg required')
    def test_lt_file_is_smaller_than_standard_for_same_clip(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);source=root/'source.mp4';lt=root/'lt.mov';standard=root/'standard.mov'
            subprocess.run([find_ffmpeg(),'-v','error','-f','lavfi','-i',
                'testsrc2=size=640x360:rate=24:duration=1','-c:v','libx264',str(source)],check=True)
            VideoDenoisePipeline(VideoDenoiseSettings(str(source),str(lt),strength='none',codec='prores422')).run()
            subprocess.run([find_ffmpeg(),'-v','error','-i',str(source),'-c:v','prores_ks',
                '-profile:v','2','-pix_fmt','yuv422p10le','-tag:v','apcn',str(standard)],check=True)
            self.assertLess(lt.stat().st_size,standard.stat().st_size)
            print(f'ProRes size test: LT {lt.stat().st_size:,} / Standard {standard.stat().st_size:,} bytes')

    @unittest.skipUnless(find_ffmpeg(), 'FFmpeg required')
    def test_convert_and_upscale_prores422_mov(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'source.mp4'
            subprocess.run([find_ffmpeg(), '-v', 'error', '-f', 'lavfi', '-i',
                'testsrc2=size=256x144:rate=12:duration=1', '-f', 'lavfi', '-i',
                'sine=duration=1', '-c:v', 'libx264', '-c:a', 'aac', '-y', str(source)], check=True)
            for upscale in (False, True):
                output = root / f'prores{upscale}.mov'
                if upscale:
                    pipeline = VideoUpscalePipeline(UpscaleSettings(
                        str(source), str(output), backend='lanczos', denoise='none',
                        codec='prores422', hardware_encode=True, keep_cache=False,
                        preserve_bitrate=True))
                else:
                    pipeline = VideoDenoisePipeline(VideoDenoiseSettings(
                        str(source), str(output), strength='none', codec='prores422',
                        hardware_encode=True, preserve_bitrate=True))
                pipeline.run()
                streams = json.loads(subprocess.check_output([
                    find_ffprobe(), '-v', 'error', '-show_streams', '-of', 'json', str(output),
                ]))['streams']
                video = next(s for s in streams if s['codec_type'] == 'video')
                audio = next(s for s in streams if s['codec_type'] == 'audio')
                self.assertEqual(video['codec_name'], 'prores')
                self.assertEqual(video['codec_tag_string'], 'apcs')
                self.assertEqual(video['profile'], 'LT')
                self.assertEqual(video['pix_fmt'], 'yuv422p10le')
                self.assertEqual((video['width'], video['height']), (512,288) if upscale else (256,144))
                self.assertEqual(audio['codec_name'], 'pcm_s24le')


if __name__ == '__main__':
    unittest.main()
