"""Validated, GUI-independent processing jobs shared by the CLI and stdio MCP."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid

import video_upscaler_core as core
from image_adjustments import CONTROLS, ImageAdjustments
from processing_lock import file_lock, processing_lock

VERSION = '1.4.0'
TERMINAL = {'completed', 'failed', 'cancelled'}
VIDEO_FORMATS = {
    'prores-lt': ('prores422', '.mov'),
    'mp4-h264': ('h264', '.mp4'), 'mp4-h265': ('h265', '.mp4'),
    'mp4-h265-10': ('h265_10', '.mp4'), 'mkv-h265': ('h265', '.mkv'),
    'mkv-h265-10': ('h265_10', '.mkv'),
}


def choice(values, default):
    return {'type': 'string', 'enum': list(values), 'default': default}


def number(low, high, default, integer=False):
    return {'type': 'integer' if integer else 'number', 'minimum': low, 'maximum': high, 'default': default}


def flag(default=False):
    return {'type': 'boolean', 'default': default}


def regions(values, description):
    return {'type': 'array', 'items': {'type': 'string', 'enum': list(values)}, 'minItems': 1,
            'uniqueItems': True, 'default': list(values), 'description': description}


def obj(properties):
    return {'type': 'object', 'properties': properties, 'additionalProperties': False}


VIDEO = {
    'format': choice(VIDEO_FORMATS, 'prores-lt'), 'quality': choice(['high', 'balanced', 'small'], 'high'),
    'hardware_encode': flag(True), 'preserve_bitrate': flag(), 'minimum_mbps': number(0, 1000, 0),
}
IMAGE = {'format': choice(['png', 'jpg', 'webp'], 'png'), 'quality': number(1, 100, 96, True)}
SCHEMAS = {
    'upscale-video': obj({**VIDEO, 'scale': {'type': 'integer', 'enum': [2, 4], 'default': 2},
        'model': choice(['anime', 'real'], 'anime'), 'denoise': choice(['none', 'low', 'medium', 'high'], 'none'),
        'backend': choice(['ai', 'lanczos', 'precision', 'precision_fp16', 'precision_stream'], 'ai'),
        'preserve': number(0, 100, 70, True), 'interpolate': flag(), 'keep_cache': flag(),
        'precision_device': choice(['auto', 'cpu', 'cuda'], 'auto'), 'tile_size': number(0, 4096, 0, True)}),
    'upscale-image': obj({**IMAGE, 'quality': number(1, 100, 92, True),
        'scale': {'type': 'integer', 'enum': [2, 4], 'default': 2}, 'model': choice(['anime', 'real'], 'anime'),
        'backend': choice(['ai', 'lanczos'], 'ai'), 'denoise': choice(['none', 'low', 'medium', 'high'], 'none'),
        'preserve': number(0, 100, 70, True), 'alpha': choice(['remove', 'preserve'], 'remove'),
        'tile_size': number(0, 4096, 0, True)}),
    'denoise-video': obj({**VIDEO, 'format': choice(['prores-lt', 'mp4-h264', 'mp4-h265-10'], 'prores-lt'),
        'strength': choice(['none', 'light', 'balanced', 'strong'], 'balanced'),
        'protect_line_width': {**number(0, 8, 2, True), 'description': 'Original-frame thin-line width in pixels, 0 off. CPU mask/16-bit merge with CPU or CUDA denoising. Ignored for strength none.'},
        'mode': choice(['general', 'shadow', 'glow', 'combined'], 'general'), 'deband': flag(),
        'filter_device': choice(['auto', 'cpu', 'cuda'], 'auto'),
        'glow_color': choice(['blue', 'red', 'yellow', 'magenta', 'all'], 'blue'), 'preserve': number(0, 100, 0, True)}),
    'denoise-image': obj({**IMAGE, 'strength': choice(['low', 'medium', 'high'], 'high'),
        'device': choice(['nvidia', 'cpu'], 'nvidia'), 'preserve': number(0, 100, 0, True),
        'saturation_regions': regions(['low', 'medium', 'high'], 'HSV saturation regions to denoise. Multiple selections are OR. Combined with brightness_regions by AND. All by default.'),
        'brightness_regions': regions(['dark', 'medium', 'bright'], 'Display-luma regions to denoise. Multiple selections are OR. Combined with saturation_regions by AND. All by default.'),
        'protect_line_width': {**number(0, 8, 2, True),
            'description': 'Thin-line protection scale in original-image pixels. 0 off; try 1-3. Detects narrow bright/dark strokes with directional continuity; limits denoising on those strokes. CPU mask computation, with CPU or NVIDIA noise filtering. Heuristic, not exact semantic line measurement.'},
        'alpha': choice(['remove', 'preserve'], 'preserve')}),
    'prepare-image': obj({**IMAGE, 'format': choice(['png', 'png16', 'jpg', 'webp'], 'png'),
        'adjustments': obj({k: number(low, high, default) for k, _, low, high, default, _ in CONTROLS})}),
}
JOB_SCHEMA = dict(obj({
    'action': {'type': 'string', 'enum': list(SCHEMAS)},
    'input': {'anyOf': [{'type': 'string', 'minLength': 1}, {'type': 'array', 'minItems': 1, 'uniqueItems': True, 'items': {'type': 'string', 'minLength': 1}}], 'description': 'Local file, image directory, or explicit image-file list. Lists produce an output directory. Absolute paths required in MCP.'},
    'output': {'type': 'string', 'minLength': 1, 'description': 'New output file or new output directory. Original input is always protected.'},
    'options': {'anyOf': list(SCHEMAS.values()),
                'description': 'Options for the selected action; call upscaler_options for action-specific defaults.'},
    'overwrite': flag(),
}), required=['action', 'input', 'output'])


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def load_json(path):
    with Path(path).open(encoding='utf-8-sig') as handle:
        return json.load(handle, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f'Invalid number: {value}')))


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temp.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2), encoding='utf-8')
        # Antivirus/indexers can briefly hold a JSON file on Windows.
        for attempt in range(10):
            try:
                os.replace(temp, path)
                break
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(.02)
    finally:
        temp.unlink(missing_ok=True)


def validate_value(value, schema, name):
    kind = schema['type']
    if kind == 'array':
        if not isinstance(value, list) or len(value) < schema.get('minItems', 0):
            raise ValueError(f'{name}: select at least one region')
        checked = [validate_value(item, schema['items'], name) for item in value]
        if len(set(checked)) != len(checked):
            raise ValueError(f'{name}: duplicate regions')
        return checked
    if kind == 'object':
        if not isinstance(value, dict):
            raise ValueError(f'{name} must be an object')
        unknown = set(value) - set(schema['properties'])
        if unknown:
            raise ValueError(f'{name}: unknown options: {", ".join(sorted(unknown))}')
        return {key: validate_value(value.get(key, prop.get('default', {})), prop, f'{name}.{key}')
                for key, prop in schema['properties'].items()}
    valid = (isinstance(value, bool) if kind == 'boolean' else
             isinstance(value, str) if kind == 'string' else
             isinstance(value, int) and not isinstance(value, bool) if kind == 'integer' else
             isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value))
    if not valid or ('enum' in schema and value not in schema['enum']):
        raise ValueError(f'{name}: invalid value {value!r}')
    if 'minimum' in schema and not schema['minimum'] <= value <= schema['maximum']:
        raise ValueError(f'{name}: expected {schema["minimum"]}..{schema["maximum"]}')
    return value


def validate_job(spec, base=None, absolute=False):
    if not isinstance(spec, dict) or set(spec) - {'action', 'input', 'output', 'options', 'overwrite'}:
        raise ValueError('Job must contain action, input, output, optional options and overwrite only')
    action = spec.get('action')
    if action not in SCHEMAS:
        raise ValueError(f'Unknown action: {action!r}')
    options = validate_value(spec.get('options', {}), SCHEMAS[action], 'options')
    overwrite = spec.get('overwrite', False)
    if not isinstance(overwrite, bool):
        raise ValueError('overwrite must be boolean')
    explicit = isinstance(spec.get('input'), list)
    sources = spec.get('input') if explicit else [spec.get('input')]
    if not sources or explicit and action.endswith('-video'):
        raise ValueError('Input lists require at least one image and an image action')
    paths = []
    for key, value in [('input', item) for item in sources] + [('output', spec.get('output'))]:
        if not isinstance(value, str) or not value.strip() or '\x00' in value:
            raise ValueError(f'{key} must be a nonempty local path')
        path = Path(value).expanduser()
        if absolute and not path.is_absolute():
            raise ValueError(f'MCP requires an absolute {key} path')
        paths.append((Path(base or Path.cwd()) / path).resolve())
    sources, target = paths[:-1], paths[-1]
    source = sources[0]
    if explicit:
        if len(set(sources)) != len(sources): raise ValueError('Duplicate input images')
        if any(not p.is_file() or p.suffix.lower() not in core.IMAGE_EXTENSIONS for p in sources):
            raise ValueError('Every listed input must be a supported image file')
        if any(p == target or target.exists() and p.samefile(target) for p in sources):
            raise ValueError('The original input cannot be overwritten')
    batch = explicit or source.is_dir()
    if not source.exists():
        raise ValueError(f'Input not found: {source}')
    is_video = action.endswith('-video')
    if is_video and (not source.is_file() or source.suffix.lower() not in core.VIDEO_EXTENSIONS):
        raise ValueError('A supported video file is required')
    if not is_video and not (source.is_dir() or source.is_file() and source.suffix.lower() in core.IMAGE_EXTENSIONS):
        raise ValueError('A supported image file or directory is required')
    if source == target or target.exists() and source.samefile(target):
        raise ValueError('The original input cannot be overwritten')
    if source.is_dir() and (source in target.parents or target in source.parents):
        raise ValueError('Input and output image directories must be separate, without nesting')
    if target.exists() and (not overwrite or batch):
        raise ValueError('Output already exists; use a new path (overwrite is for single files only)')
    if target.exists() and not target.is_file():
        raise ValueError('Output must be a file')
    if is_video:
        codec, suffix = VIDEO_FORMATS[options['format']]
        if target.suffix.lower() != suffix:
            raise ValueError(f'Output extension must be {suffix} for {options["format"]}')
        if codec == 'prores422' and (options['preserve_bitrate'] or options['minimum_mbps']):
            raise ValueError('ProRes LT uses quality compression; preserve_bitrate must be false and minimum_mbps 0')
        if action == 'upscale-video':
            backend = options['backend']
            if backend.startswith('precision') and codec not in {'h265_10', 'prores422'}:
                raise ValueError('Precision AI requires a 10-bit output format')
            if backend in {'precision_fp16', 'precision_stream'}:
                if options['denoise'] != 'none' or options['interpolate']:
                    raise ValueError('FP16/streaming require denoise none and interpolate false')
                options['precision_device'] = 'cuda'
                if backend == 'precision_stream':
                    options['keep_cache'] = False
        else:
            if options['strength'] == 'none' and (options['mode'] != 'general' or options['deband'] or options['preserve']):
                raise ValueError('Format-only denoising requires general mode, deband false and preserve 0')
            if options['filter_device'] == 'auto':
                options['filter_device'] = 'cuda' if options['mode'] in {'glow', 'combined'} else 'cpu'
            if options['filter_device'] == 'cuda' and options['mode'] == 'general':
                raise ValueError('CUDA filtering requires shadow, glow or combined mode')
    elif source.is_file() and not batch:
        suffix = '.png' if options['format'] == 'png16' else '.' + options['format']
        if target.suffix.lower() not in ({'.jpg', '.jpeg'} if suffix == '.jpg' else {suffix}):
            raise ValueError(f'Output extension must match {options["format"]}')
    return {'action': action, 'input': [str(p) for p in sources] if explicit else str(source), 'output': str(target), 'options': options, 'overwrite': overwrite}


def make_pipeline(spec, output, log, progress, cancel_event):
    action, o = spec['action'], spec['options']
    common = dict(input_path=spec['input'][0] if isinstance(spec['input'], list) else spec['input'], output_path=str(output))
    if action.endswith('-video'):
        codec = VIDEO_FORMATS[o['format']][0]
        if action == 'denoise-video' and codec == 'h265_10':
            codec = 'h265'
        common.update(codec=codec, quality=o['quality'], hardware_encode=o['hardware_encode'],
                      preserve_bitrate=o['preserve_bitrate'], minimum_mbps=o['minimum_mbps'])
    if action == 'upscale-video':
        settings = core.UpscaleSettings(**common, scale=o['scale'], content_mode=o['model'], denoise=o['denoise'],
            backend=o['backend'], detail_preserve=o['preserve'], interpolation=o['interpolate'],
            keep_cache=o['keep_cache'], precision_device=o['precision_device'], tile_size=o['tile_size'])
        cls = core.VideoUpscalePipeline
    elif action == 'denoise-video':
        if common['codec'] == 'h265' and not o['format'].endswith('-10'):
            raise ValueError('Video denoising HEVC is 10-bit; choose mp4-h265-10 or mkv-h265-10')
        settings = core.VideoDenoiseSettings(**common, strength=o['strength'], deband=o['deband'],
            original_keep=o['preserve'], shadow_only=o['mode'] == 'shadow', glow_only=o['mode'] == 'glow',
            combined_clean=o['mode'] == 'combined', filter_device=o['filter_device'], glow_color=o['glow_color'],
            protect_line_width=o['protect_line_width'])
        cls = core.VideoDenoisePipeline
    else:
        common.update(input_paths=tuple(spec['input']) if isinstance(spec['input'], list) else ())
        common.update(output_format='png' if o['format'] == 'png16' else o['format'], quality=o['quality'], overwrite=False)
        if action == 'upscale-image':
            settings = core.ImageUpscaleSettings(**common, scale=o['scale'], content_mode=o['model'],
                backend=o['backend'], denoise=o['denoise'], detail_preserve=o['preserve'],
                remove_alpha=o['alpha'] == 'remove', tile_size=o['tile_size'])
            cls = core.ImageUpscalePipeline
        elif action == 'denoise-image':
            settings = core.ImageUpscaleSettings(**common, scale=1, backend='denoise', denoise=o['strength'],
                denoise_device=o['device'], detail_preserve=o['preserve'], remove_alpha=o['alpha'] == 'remove',
                saturation_regions=tuple(o['saturation_regions']), brightness_regions=tuple(o['brightness_regions']),
                protect_line_width=o['protect_line_width'])
            cls = core.ImageDenoisePipeline
        else:
            settings = core.ImageUpscaleSettings(**common, scale=1, backend='prep', prep_png16=o['format'] == 'png16',
                prep_adjustments=ImageAdjustments(**o['adjustments']).validate())
            cls = core.ImagePreparationPipeline
    return cls(settings, log, progress, cancel_event)


def probe_media(path):
    source = Path(path).expanduser().resolve()
    if not source.is_file() or source.suffix.lower() not in core.IMAGE_EXTENSIONS | core.VIDEO_EXTENSIONS:
        raise ValueError('A supported local video/image file is required')
    ffprobe = core.find_ffprobe()
    if not ffprobe:
        raise ValueError('FFprobe is not installed')
    result = subprocess.run([ffprobe, '-v', 'error', '-show_entries',
        'format=duration,size,bit_rate:stream=index,codec_type,codec_name,profile,width,height,pix_fmt,bits_per_raw_sample,avg_frame_rate,bit_rate,color_range,color_space,color_transfer,color_primaries',
        '-of', 'json', str(source)], stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8', errors='replace', timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    if result.returncode:
        raise ValueError(result.stderr[-2000:])
    return {'path': str(source), **json.loads(result.stdout)}


def worker_command(job_id):
    return ([sys.executable] if getattr(sys, 'frozen', False) else
            [sys.executable, str(Path(__file__).with_name('upscaler_cli.py'))]) + ['_worker', job_id]


def pid_alive(pid):
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes as w
        user = ctypes.WinDLL('kernel32', use_last_error=True)
        user.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]; user.OpenProcess.restype = w.HANDLE
        user.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
        user.CloseHandle.argtypes = [w.HANDLE]
        handle = user.OpenProcess(0x1000, False, pid)
        if not handle:
            return ctypes.get_last_error() == 5
        try:
            code = w.DWORD()
            return bool(user.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
        finally:
            user.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


class JobStore:
    def __init__(self, root=None):
        self.root = Path(root or os.environ.get('VIDEO_UPSCALER_JOB_DIR') or core.USER_DATA_DIR / 'external_jobs').resolve()

    def directory(self, job_id):
        if not isinstance(job_id, str) or not re.fullmatch('[0-9a-f]{32}', job_id):
            raise ValueError('Invalid job ID')
        path = self.root / job_id
        if not path.is_dir():
            raise ValueError('Job not found')
        return path

    def status(self, job_id, log_limit=20):
        folder = self.directory(job_id)
        state = load_json(folder / 'status.json')
        pid_file = folder / 'pid.json'
        pid = state.get('worker_pid') or (load_json(pid_file)['pid'] if pid_file.exists() else None)
        abandoned = pid is None and time.time() - datetime.fromisoformat(state['created_at']).timestamp() > 30
        if state['state'] not in TERMINAL and (abandoned or pid is not None and not pid_alive(pid)):
            # The worker may have published its final status after our first read.
            state = load_json(folder / 'status.json')
            if state['state'] not in TERMINAL:
                state.update(state='failed', error='Worker exited unexpectedly; inspect output and logs before retrying.', finished_at=utc_now())
                atomic_json(folder / 'status.json', state)
        state['cancel_requested'] = (folder / 'cancel').exists()
        state['log_path'] = str(folder / 'events.jsonl')
        # Only the tail is read: full-resolution jobs can generate large logs.
        event_file = folder / 'events.jsonl'
        if event_file.exists() and log_limit:
            with event_file.open('rb') as handle:
                handle.seek(0, 2); size = handle.tell(); handle.seek(max(0, size - 65536))
                lines = handle.read().decode('utf-8', errors='replace').splitlines()
            state['recent_events'] = []
            for line in lines[-log_limit:]:
                try:
                    state['recent_events'].append(json.loads(line))
                except ValueError:
                    pass
        return state

    def list_jobs(self, limit=20):
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
            raise ValueError('limit must be an integer from 1 to 100')
        if not self.root.exists():
            return []
        paths = sorted((p for p in self.root.iterdir() if re.fullmatch('[0-9a-f]{32}', p.name)),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        return [self.status(p.name, 0) for p in paths[:limit]]

    def submit(self, spec, base=None, absolute=False):
        spec = validate_job(spec, base=base, absolute=absolute)
        self.root.mkdir(parents=True, exist_ok=True)
        with file_lock(self.root / 'submission.lock'):
            # Execution is intentionally serial, not a hidden GPU job queue.
            for state in self.list_jobs(100):
                if state['state'] not in TERMINAL:
                    raise core.PipelineError(f'External job {state["job_id"]} is still active')
            with processing_lock():
                pass
            job_id = uuid.uuid4().hex
            folder = self.root / job_id
            folder.mkdir()
            atomic_json(folder / 'job.json', spec)
            atomic_json(folder / 'status.json', {'job_id': job_id, 'state': 'queued', 'action': spec['action'],
                'input': spec['input'], 'output': spec['output'], 'options': spec['options'],
                'created_at': utc_now(), 'progress': 0.0, 'message': 'Waiting for worker', 'outputs': []})
            env = os.environ.copy(); env['VIDEO_UPSCALER_JOB_DIR'] = str(self.root)
            try:
                with (folder / 'worker.log').open('ab') as errors:
                    process = subprocess.Popen(worker_command(job_id), stdin=subprocess.DEVNULL,
                        stdout=errors, stderr=errors, env=env,
                        creationflags=(subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == 'nt' else 0,
                        start_new_session=os.name != 'nt')
                atomic_json(folder / 'pid.json', {'pid': process.pid})
            except Exception as exc:
                state = load_json(folder / 'status.json')
                state.update(state='failed', error=str(exc), finished_at=utc_now())
                atomic_json(folder / 'status.json', state)
                raise
        return self.status(job_id)

    def cancel(self, job_id):
        folder = self.directory(job_id)
        if self.status(job_id, 0)['state'] not in TERMINAL:
            (folder / 'cancel').touch()
        return self.status(job_id)

    def run_worker(self, job_id):
        folder = self.directory(job_id)
        state = load_json(folder / 'status.json')
        if state['state'] != 'queued':
            return 2
        mutex = threading.Lock()
        cancel = threading.Event(); done = threading.Event()
        pipeline = None
        last_saved = 0.0

        def update(**values):
            nonlocal last_saved
            with mutex:
                state.update(values)
                atomic_json(folder / 'status.json', state)
                last_saved = time.monotonic()

        def event(kind, **values):
            with mutex:
                with (folder / 'events.jsonl').open('a', encoding='utf-8') as handle:
                    handle.write(json.dumps({'time': utc_now(), 'type': kind, **values}, ensure_ascii=False) + '\n')

        def progress(value, message):
            value = max(0.0, min(1.0, float(value)))
            if time.monotonic() - last_saved >= .25 or value >= 1:
                update(progress=value, message=message)
                event('progress', progress=value, message=message)

        def watch_cancel():
            while not done.wait(.1):
                if (folder / 'cancel').exists():
                    cancel.set()
                    if pipeline:
                        # Precision/CUDA workers can own FFmpeg grandchildren.
                        # Limit tree termination to this worker's live pipeline child.
                        process = pipeline.current_process
                        if os.name == 'nt' and process and process.poll() is None:
                            taskkill = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/taskkill.exe'
                            try:
                                subprocess.run([str(taskkill), '/PID', str(process.pid), '/T', '/F'],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
                            except (OSError, subprocess.TimeoutExpired):
                                pass
                        pipeline.cancel()
                    return

        watcher = threading.Thread(target=watch_cancel, daemon=True)
        watcher.start()
        try:
            with processing_lock():
                spec = validate_job(load_json(folder / 'job.json'))
                if (folder / 'cancel').exists():
                    raise core.PipelineCancelled('Cancelled before processing')
                update(state='running', worker_pid=os.getpid(), started_at=utc_now(), message='Preparing pipeline')
                target = Path(spec['output'])
                target.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(prefix='.upscaler-' + job_id + '-', dir=target.parent) as scratch:
                    scratch = Path(scratch).resolve()
                    if scratch.parent != target.parent:
                        raise ValueError('Invalid staging directory')
                    is_folder = isinstance(spec['input'], list) or Path(spec['input']).is_dir()
                    staged = scratch / ('images' if is_folder else target.name)
                    pipeline = make_pipeline(spec, staged, lambda text: event('log', message=text), progress, cancel)
                    results = pipeline.run()
                    if cancel.is_set() or (folder / 'cancel').exists():
                        raise core.PipelineCancelled('Cancelled before output publication')
                    result_paths = [results] if isinstance(results, Path) else results
                    if not result_paths:
                        raise core.PipelineError('No output files were produced')
                    # Recheck paths after processing; preserve existing output unless explicitly requested.
                    validate_job(spec)
                    if spec['overwrite']:
                        os.replace(staged, target)
                    elif os.name == 'nt' or is_folder:
                        os.rename(staged, target)
                    else:
                        os.link(staged, target); staged.unlink()
                    outputs = [str(target / Path(p).relative_to(staged)) for p in result_paths] if is_folder else [str(target)]
                    update(state='completed', progress=1.0, message='Completed', outputs=outputs, finished_at=utc_now())
        except core.PipelineCancelled as exc:
            update(state='cancelled', message=str(exc), finished_at=utc_now())
        except Exception as exc:
            update(state='failed', error=str(exc), message='Failed', finished_at=utc_now())
            event('error', message=str(exc))
        finally:
            done.set(); watcher.join(timeout=1)
        return 0 if state['state'] == 'completed' else 130 if state['state'] == 'cancelled' else 1
