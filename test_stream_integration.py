"""Manual CUDA integration: no production PNG cache, output formats, cancellation."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from video_upscaler_core import (USER_DATA_DIR, RESOURCE_DIR, UpscaleSettings,
                                 VideoUpscalePipeline, PipelineCancelled, find_ffmpeg, find_ffprobe)


class StreamingTests(unittest.TestCase):
    def make_source(self, path, duration=1, width=128, height=96, fps=12):
        subprocess.run([find_ffmpeg(), '-v', 'error', '-f', 'lavfi', '-i',
            f'testsrc2=size={width}x{height}:rate={fps}:duration={duration}', '-f', 'lavfi', '-i',
            f'sine=duration={duration}', '-c:v', 'libx265', '-pix_fmt', 'yuv420p10le',
            '-c:a', 'aac', '-y', str(path)], check=True, capture_output=True)

    def test_formats_audio_bitrate_and_no_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root/'input.mp4'
            self.make_source(source)
            for codec, suffix, expected in [('h265_10','mp4','yuv420p10le'),
                                            ('h265_10','mkv','yuv420p10le'),
                                            ('prores422','mov','yuv422p10le')]:
                with self.subTest(suffix=suffix):
                    output = root/f'output.{suffix}'
                    p = VideoUpscalePipeline(UpscaleSettings(str(source), str(output),
                        backend='precision_stream', content_mode='anime', denoise='none',
                        codec=codec, precision_device='cuda', detail_preserve=70, preserve_bitrate=True))
                    p.run()
                    self.assertFalse(p.cache_dir.exists())
                    data = json.loads(subprocess.check_output([find_ffprobe(), '-v', 'error',
                        '-count_frames', '-show_streams', '-of', 'json', str(output)]))['streams']
                    video = next(s for s in data if s['codec_type']=='video')
                    self.assertEqual((video['width'],video['height']), (256,192))
                    self.assertEqual(video['pix_fmt'], expected)
                    self.assertEqual(int(video['nb_read_frames']), 12)
                    self.assertTrue(any(s['codec_type']=='audio' for s in data))

    def test_png_and_pipe_frame_math_are_identical(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root/'input.mp4'
            self.make_source(source, width=64, height=48, fps=2)
            png = root/'reference.png'
            subprocess.run([find_ffmpeg(), '-v','error','-i',str(source),'-frames:v','1',
                            '-pix_fmt','rgb48be',str(png)], check=True)
            raw = root/'decoded.raw'
            subprocess.run([find_ffmpeg(),'-v','error','-i',str(source),'-frames:v','1',
                            '-pix_fmt','bgr48le','-f','rawvideo',str(raw)], check=True)
            script = (
                "import cv2,numpy as np,sys; from precision_upscale import load_precision_model,upscale_bgr16; "
                "a=cv2.imdecode(np.fromfile(sys.argv[1],dtype=np.uint8),-1); "
                "b=np.fromfile(sys.argv[2],dtype='<u2').reshape(48,64,3); "
                "np.testing.assert_array_equal(a,b); "
                "m,d=load_precision_model(sys.argv[3],'cuda','fp16'); "
                "x=upscale_bgr16(a,m,'cuda',d,2,70); y=upscale_bgr16(b,m,'cuda',d,2,70); "
                "np.testing.assert_array_equal(x,y); assert x.dtype==np.uint16; assert np.any(x%257!=0); "
                "print('PNG/PIPE UINT16 PIXEL EQUALITY PASS')"
            )
            subprocess.run([str(USER_DATA_DIR/'precision/Scripts/python.exe'), '-c', script,
                str(png),str(raw),str(USER_DATA_DIR/'precision/models/realesr-animevideov3.pth')],
                check=True, cwd=str(RESOURCE_DIR))

    def test_cancel_preserves_existing_output_and_removes_partial(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, output = root/'input.mp4', root/'existing.mp4'
            self.make_source(source, duration=3, width=512, height=288, fps=24)
            output.write_bytes(b'existing-user-file')
            p = VideoUpscalePipeline(UpscaleSettings(str(source),str(output),
                backend='precision_stream',content_mode='anime',denoise='none',codec='h265_10'))
            def progress(value, message):
                if message.startswith('스트리밍 AI ') and value > 0:
                    p.cancel()
            p.progress = progress
            with self.assertRaises(PipelineCancelled):
                p.run()
            self.assertEqual(output.read_bytes(), b'existing-user-file')
            self.assertFalse(list(root.glob('*.partial.mp4')))
            self.assertFalse(p.cache_dir.exists())


if __name__ == '__main__':
    unittest.main()
