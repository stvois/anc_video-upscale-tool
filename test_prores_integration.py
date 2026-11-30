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
                self.assertEqual(video['codec_tag_string'], 'apcn')
                self.assertEqual(video['profile'], 'Standard')
                self.assertEqual(video['pix_fmt'], 'yuv422p10le')
                self.assertEqual((video['width'], video['height']), (512,288) if upscale else (256,144))
                self.assertEqual(audio['codec_name'], 'pcm_s24le')


if __name__ == '__main__':
    unittest.main()
