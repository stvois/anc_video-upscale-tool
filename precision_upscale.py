"""External FP32/FP16 SDR worker; uint16 frames and float32 output blending."""
import argparse
import time
from pathlib import Path
import cv2
import numpy as np
import torch
from spandrel import ModelLoader


def load_precision_model(path, device, precision):
    if device == 'cuda' and not torch.cuda.is_available():
        raise RuntimeError('NVIDIA CUDA unavailable. Run precision engine setup and check driver.')
    if precision == 'fp16' and device != 'cuda':
        raise RuntimeError('FP16 mode requires NVIDIA CUDA.')
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.allow_tf32 = False
    torch.set_num_threads(4)
    model = ModelLoader().load_from_file(str(path)).to(device).float().eval()
    dtype = torch.float32
    if precision == 'fp16':
        if not model.supports_half:
            raise RuntimeError('Selected model does not support FP16. Use FP32 mode.')
        model = model.half()
        dtype = torch.float16
    print(f'Device: {device}; inference={precision}; frames=uint16; blending=float32', flush=True)
    if device == 'cuda':
        print('NVIDIA GPU: ' + torch.cuda.get_device_name(0), flush=True)
    return model, dtype


def upscale_bgr16(image, model, device, dtype, scale, preserve, tile=None):
    """Shared math for PNG and streaming modes; returns uint16 BGR."""
    if image is None or image.dtype != np.uint16 or image.ndim != 3:
        raise ValueError('Expected uint16 RGB input')
    rgb = image[:, :, :3][:, :, ::-1].astype(np.float32) / 65535.0
    height, width = rgb.shape[:2]
    native = np.empty((height * model.scale, width * model.scale, 3), np.float32)
    if tile is None:
        free_memory = torch.cuda.mem_get_info()[0] if device == 'cuda' else 0
        tile = 256 if dtype == torch.float16 and free_memory >= 6 * 1024**3 else 128
    pad = 24
    with torch.inference_mode():
        for y in range(0, height, tile):
            for x in range(0, width, tile):
                y1, x1 = max(0, y-pad), max(0, x-pad)
                y2, x2 = min(height, y+tile+pad), min(width, x+tile+pad)
                patch = np.ascontiguousarray(rgb[y1:y2, x1:x2].transpose(2, 0, 1))
                tensor = torch.from_numpy(patch).unsqueeze(0).to(device=device, dtype=dtype)
                result = model(tensor)[0].float().cpu().numpy().transpose(1, 2, 0)
                if not np.isfinite(result).all():
                    raise RuntimeError('Non-finite AI result. Retry with FP32 precision mode.')
                result = np.clip(result, 0, 1)
                s = model.scale
                h, w = min(tile, height-y), min(tile, width-x)
                native[y*s:(y+h)*s, x*s:(x+w)*s] = result[(y-y1)*s:(y-y1+h)*s, (x-x1)*s:(x-x1+w)*s]
    size = (width * scale, height * scale)
    enhanced = cv2.resize(native, size, interpolation=cv2.INTER_LANCZOS4)
    original = cv2.resize(rgb, size, interpolation=cv2.INTER_LANCZOS4)
    mixed = enhanced * (1-preserve/100) + original * (preserve/100)
    return np.ascontiguousarray(np.round(np.clip(mixed, 0, 1) * 65535).astype(np.uint16)[:, :, ::-1])


def main():
    parser = argparse.ArgumentParser()
    for name in ('input', 'output', 'model'):
        parser.add_argument('--' + name, required=True)
    parser.add_argument('--scale', type=int, default=2)
    parser.add_argument('--preserve', type=int, default=70)
    parser.add_argument('--device', choices=('auto', 'cuda', 'cpu'), default='auto')
    parser.add_argument('--precision', choices=('fp32', 'fp16'), default='fp32')
    args = parser.parse_args()
    device = ('cuda' if torch.cuda.is_available() else 'cpu') if args.device == 'auto' else args.device
    model, dtype = load_precision_model(args.model, device, args.precision)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    files = sorted(Path(args.input).glob('*.png'))
    for index, path in enumerate(files, 1):
        target = output / path.name
        if target.exists():
            continue
        started = time.perf_counter()
        image = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        encoded = upscale_bgr16(image, model, device, dtype, args.scale, args.preserve)
        png_options = [cv2.IMWRITE_PNG_COMPRESSION, 0] if args.precision == 'fp16' else []
        ok, data = cv2.imencode('.png', encoded, png_options)
        if not ok:
            raise RuntimeError('PNG encode failed')
        temp = target.with_suffix('.tmp')
        data.tofile(temp)
        temp.replace(target)
        print(f'Frame seconds: {time.perf_counter()-started:.3f}', flush=True)
        print(f'FRAME={index}/{len(files)}', flush=True)


if __name__ == '__main__':
    main()
