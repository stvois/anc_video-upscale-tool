"""Run manually after precision CUDA setup; tests real FP16 model inference."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from video_upscaler_core import (USER_DATA_DIR, UpscaleSettings, VideoUpscalePipeline,
                                 find_ffmpeg, find_ffprobe)


class FP16IntegrationTests(unittest.TestCase):
    def test_anime_and_real_fp16_uint16_frames_and_10bit_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'source.mp4'
            subprocess.run([find_ffmpeg(), '-v', 'error', '-f', 'lavfi', '-i',
                'testsrc2=size=64x48:rate=2:duration=1', '-c:v', 'libx265',
                '-pix_fmt', 'yuv420p10le', '-y', str(source)], check=True, capture_output=True)
            for content, codec, suffix, expected in [('anime','h265_10','mp4','yuv420p10le'),
                                                       ('real','prores422','mov','yuv422p10le')]:
                with self.subTest(content=content, codec=codec):
                    output = root / f'{content}.{suffix}'
                    pipeline = VideoUpscalePipeline(UpscaleSettings(
                        str(source), str(output), backend='precision_fp16', denoise='none',
                        content_mode=content, codec=codec, precision_device='cuda',
                        detail_preserve=70, hardware_encode=False, keep_cache=True,
                        preserve_bitrate=True), log=print)
                    try:
                        pipeline.run()
                        metadata = json.loads(subprocess.check_output([
                            find_ffprobe(), '-v', 'error', '-select_streams', 'v:0',
                            '-show_entries', 'stream=width,height,pix_fmt', '-of', 'json', str(output),
                        ]))['streams'][0]
                        self.assertEqual(metadata, {'width':128,'height':96,'pix_fmt':expected})
                        frame = next(pipeline.upscaled_frames.glob('*.png'))
                        check = ("import cv2,numpy as np,sys; "
                                 "a=cv2.imdecode(np.fromfile(sys.argv[1],dtype=np.uint8),-1); "
                                 "assert a.dtype==np.uint16; assert np.any(a%257!=0); "
                                 "print('UINT16 FRAME PASS')")
                        subprocess.run([str(USER_DATA_DIR/'precision/Scripts/python.exe'), '-c', check, str(frame)], check=True)
                    finally:
                        import shutil
                        if pipeline.cache_dir.is_relative_to(USER_DATA_DIR/'cache'):
                            shutil.rmtree(pipeline.cache_dir, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
