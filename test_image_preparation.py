"""Reference preparation: tone behavior, precision, alpha and batch safety."""
import array
import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from video_upscaler_core import (ImagePreparationPipeline, ImageUpscaleSettings,
                                 PipelineError, find_ffmpeg, find_ffprobe, probe_image)


class PreparationTests(unittest.TestCase):
    def test_tone_and_color(self):
        correct = ImagePreparationPipeline.correct_rgb
        values = [correct(i/255, i/255, i/255, .08, 1)[0] for i in range(256)]
        self.assertTrue(all(a < b for a, b in zip(values, values[1:])))
        self.assertEqual(values[-1], 1)
        self.assertGreater(values[25] - 25/255, values[200] - 200/255)
        result = correct(.1, .2, .3, .08, 1)
        self.assertAlmostEqual(result[1]-result[0], .1)
        self.assertAlmostEqual(result[2]-result[1], .1)

    @unittest.skipUnless(find_ffmpeg(), 'FFmpeg required')
    def test_precision_alpha_batch_and_preview(self):
        ffmpeg = find_ffmpeg()
        def execute(*args, data=None):
            return subprocess.run([ffmpeg, '-v', 'error', *map(str, args)],
                                  input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  check=True).stdout
        def decode(path):
            result = array.array('H')
            result.frombytes(execute('-i', path, '-f', 'rawvideo', '-pix_fmt', 'rgba64le', '-'))
            return result
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root/'원본.png'
            pixels = array.array('H', (v for y in range(32) for x in range(64)
                                      for v in (6000, 4000, 10000, x*900+y*17)))
            execute('-f','rawvideo','-pixel_format','rgba64le','-video_size','64x32',
                    '-i','pipe:0','-frames:v','1',source,data=pixels.tobytes())
            before = hashlib.sha256(source.read_bytes()).digest()
            target = root/'16bit.png'
            settings = ImageUpscaleSettings(str(source),str(target),scale=1,
                backend='prep',output_format='png',prep_png16=True)
            pipeline = ImagePreparationPipeline(settings)
            self.assertEqual(pipeline.run(), [target])
            decoded = decode(target)
            self.assertEqual(decoded[3::4], pixels[3::4])
            self.assertGreater(decoded[0], pixels[0])
            self.assertTrue(any(v % 257 for v in decoded[:3]))
            self.assertEqual(hashlib.sha256(source.read_bytes()).digest(), before)
            self.assertEqual((probe_image(str(target)).width, probe_image(str(target)).height), (64,32))
            preview = root/'preview.png'
            pipeline.make_preview(source,target,preview)
            self.assertEqual(probe_image(str(preview)).width, 1280)
            with self.assertRaises(PipelineError):
                ImagePreparationPipeline(ImageUpscaleSettings(str(source),str(source),
                    scale=1,backend='prep')).validate()
            folder = root/'batch'
            folder.mkdir()
            (folder/'same.png').write_bytes(source.read_bytes())
            execute('-i',source,'-frames:v','1',folder/'same.jpg')
            (folder/'ignored_seedprep_light.png').write_bytes(source.read_bytes())
            batch = ImagePreparationPipeline(ImageUpscaleSettings(str(folder),str(root/'out'),
                scale=1,backend='prep',output_format='png'))
            outputs = batch.run()
            self.assertEqual(len(outputs),2)
            self.assertEqual(len(set(outputs)),2)
            self.assertEqual(probe_image(str(next(p for p in outputs if '_png_' in p.name))).has_alpha, True)
            self.assertEqual(batch.run(), [])
            metadata = json.loads(subprocess.check_output([find_ffprobe(), '-v','error',
                '-show_entries','stream=pix_fmt','-of','json',str(outputs[0])]))
            self.assertIn(metadata['streams'][0]['pix_fmt'], ('rgb24', 'rgba'))


if __name__ == '__main__':
    unittest.main()
