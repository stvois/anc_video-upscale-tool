"""PNG-free uint16 streaming using the same FP16 model and frame math."""
import json
import subprocess
import sys
import tempfile
import time
import numpy as np
from precision_upscale import load_precision_model, upscale_bgr16


def main():
    with open(sys.argv[1], encoding='utf-8') as handle:
        job = json.load(handle)
    model, dtype = load_precision_model(job['model'], 'cuda', 'fp16')
    print('Streaming AI: uint16 BGR pipes; no PNG frames; no resume cache', flush=True)
    count = job['width'] * job['height'] * 6
    decoder = encoder = None
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
    with tempfile.TemporaryFile() as errors:
        try:
            decoder = subprocess.Popen(job['decode'], stdout=subprocess.PIPE, stderr=errors, creationflags=flags)
            encoder = subprocess.Popen(job['encode'], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                       stderr=errors, creationflags=flags)
            frame = 0
            started = time.perf_counter()
            while True:
                data = bytearray()
                while len(data) < count:
                    chunk = decoder.stdout.read(count - len(data))
                    if not chunk:
                        break
                    data.extend(chunk)
                if not data:
                    break
                if len(data) != count:
                    raise RuntimeError('Incomplete decoded frame')
                image = np.frombuffer(data, dtype='<u2').reshape(job['height'], job['width'], 3)
                output = upscale_bgr16(image, model, 'cuda', dtype, job['scale'], job['preserve'])
                encoder.stdin.write(output.astype('<u2', copy=False).tobytes())
                frame += 1
                print(f'STREAM_FRAME={frame}', flush=True)
            encoder.stdin.close()
            if decoder.wait() or encoder.wait():
                raise RuntimeError('FFmpeg decode/encode failed')
            if not frame:
                raise RuntimeError('No frames decoded')
            print(f'Streaming AI completed: {frame} frames, {time.perf_counter()-started:.2f}s', flush=True)
        except Exception as exc:
            errors.seek(0)
            details = errors.read().decode('utf-8', errors='replace')[-4000:]
            raise RuntimeError(f'{exc}\n{details}') from exc
        finally:
            for process in (decoder, encoder):
                if process and process.poll() is None:
                    process.terminate()
                    process.wait()
            if decoder and decoder.stdout:
                decoder.stdout.close()
            if encoder and encoder.stdin and not encoder.stdin.closed:
                try:
                    encoder.stdin.close()
                except OSError:
                    pass


if __name__ == '__main__':
    main()
