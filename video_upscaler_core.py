# -*- coding: utf-8 -*-
"""Core pipeline for the local AI video upscaler.

The module deliberately has no third-party Python dependency.  Heavy lifting is
performed by ffmpeg, Real-ESRGAN-ncnn-vulkan and (optionally)
RIFE-ncnn-vulkan, so it is easy to run on a normal Windows Python install.
"""
from __future__ import annotations
from video_line_protection import protect_video_lines
from image_adjustments import ImageAdjustments,transform
from image_denoise_regions import (SATURATION_REGIONS, BRIGHTNESS_REGIONS, validate_regions, region_graph)

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from functools import lru_cache
from dataclasses import asdict, dataclass, replace
from fractions import Fraction
from pathlib import Path
from typing import Callable, Iterable


IS_FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR)).resolve()


def _default_user_data_dir() -> Path:
    override = os.environ.get("VIDEO_UPSCALER_DATA_DIR")
    if override:
        return Path(override).expanduser()
    local_root = Path(os.environ.get("LOCALAPPDATA", str(APP_DIR)))
    local_data = local_root / "VideoUpscalerAI"
    try:
        str(local_data).encode("ascii")
        return local_data
    except UnicodeEncodeError:
        # Older ncnn Windows binaries cannot reliably open model/cache paths
        # containing Korean or other non-ASCII account names.
        public_root = Path(os.environ.get("PUBLIC", r"C:\Users\Public"))
        return public_root / "VideoUpscalerAI"


USER_DATA_DIR = _default_user_data_dir()
TOOLS_DIR = USER_DATA_DIR / "tools"
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".ts", ".mts"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
TEXT_SUBTITLE_CODECS = {"ass", "ssa", "subrip", "srt", "mov_text", "text", "webvtt"}


def prores_lt_encoder_args(quality: str) -> list[str]:
    # Quality-based encoding avoids spending the LT frame budget on flat areas.
    # Q2 favors fine lines/gradients; Q3/Q4 offer progressively smaller files.
    quantizer = {"high": "2", "balanced": "3", "small": "4"}.get(quality, "2")
    return ["-c:v", "prores_ks", "-profile:v", "1", "-qscale:v", quantizer,
            "-pix_fmt", "yuv422p10le", "-tag:v", "apcs"]


class PipelineCancelled(RuntimeError):
    pass


class PipelineError(RuntimeError):
    pass


@dataclass(frozen=True)
class UpscaleSettings:
    input_path: str
    output_path: str
    scale: int = 2
    content_mode: str = "real"
    denoise: str = "low"
    backend: str = "ai"
    interpolation: bool = False
    codec: str = "h264"
    quality: str = "balanced"
    hardware_encode: bool = True
    keep_cache: bool = True
    detail_preserve: int = 0
    precision_device: str = "auto"
    tile_size: int = 0
    preserve_bitrate: bool = False
    minimum_mbps: float = 0.0


@dataclass
class VideoInfo:
    duration: float
    fps: float
    width: int
    height: int
    frame_count: int
    video_codec: str
    audio_streams: int
    subtitle_streams: list[dict]


@dataclass(frozen=True)
class ImageUpscaleSettings:
    input_path: str
    output_path: str
    scale: int = 2
    content_mode: str = "real"
    denoise: str = "none"
    backend: str = "ai"
    output_format: str = "png"
    quality: int = 92
    overwrite: bool = False
    tile_size: int = 0
    detail_preserve: int = 0
    denoise_device: str = "cpu"
    prep_strength: str = "balanced"
    prep_saturation: float = 1.0
    prep_png16: bool = False
    remove_alpha: bool = False
    prep_adjustments: ImageAdjustments | None = None
    saturation_regions: tuple[str, ...] = SATURATION_REGIONS
    brightness_regions: tuple[str, ...] = BRIGHTNESS_REGIONS
    protect_line_width: int = 0
    input_paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class VideoDenoiseSettings:
    input_path: str
    output_path: str
    strength: str = "balanced"
    deband: bool = False
    codec: str = "h265"
    quality: str = "high"
    hardware_encode: bool = True
    original_keep: int = 0
    shadow_only: bool = False
    glow_only: bool = False
    combined_clean: bool = False
    filter_device: str = "cpu"
    preserve_bitrate: bool = False
    minimum_mbps: float = 0.0
    glow_color: str = "blue"
    protect_line_width: int = 0


@dataclass
class ImageInfo:
    width: int
    height: int
    codec: str
    pixel_format: str
    has_alpha: bool


def find_program(name: str, extra_roots: Iterable[Path] = ()) -> str:
    found = shutil.which(name)
    if found:
        return found
    candidates: list[Path] = []
    for root in extra_roots:
        if root.exists():
            candidates.extend(root.rglob(name))
    return str(candidates[0]) if candidates else ""


def find_ffmpeg() -> str:
    local_roots = [APP_DIR, APP_DIR / "ffmpeg", APP_DIR / "bin"]
    return find_program("ffmpeg.exe", local_roots) or find_program("ffmpeg", local_roots)


def find_ffprobe() -> str:
    local_roots = [APP_DIR, APP_DIR / "ffmpeg", APP_DIR / "bin"]
    return find_program("ffprobe.exe", local_roots) or find_program("ffprobe", local_roots)


def find_realesrgan() -> str:
    roots = [APP_DIR / "tools" / "realesrgan", TOOLS_DIR / "realesrgan"]
    for root in roots:
        if not root.exists():
            continue
        for candidate in root.rglob("realesrgan-ncnn-vulkan.exe"):
            if (candidate.parent / "models" / "realesrgan-x4plus.param").is_file():
                return str(candidate)
    return ""


def find_rife() -> str:
    roots = [APP_DIR / "tools" / "rife", TOOLS_DIR / "rife"]
    for root in roots:
        if not root.exists():
            continue
        for candidate in root.rglob("rife-ncnn-vulkan.exe"):
            if (candidate.parent / "rife-v4.6").is_dir():
                return str(candidate)
    return ""


def detect_nvidia_gpu() -> str:
    command = shutil.which("nvidia-smi")
    if not command:
        return ""
    try:
        result = subprocess.run(
            [command, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if result.returncode == 0:
            return result.stdout.strip().splitlines()[0]
    except (OSError, subprocess.SubprocessError, IndexError):
        pass
    return ""


@lru_cache(maxsize=1)
def nvenc_available() -> bool:
    """Return True only when the installed FFmpeg and driver can encode."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg or not detect_nvidia_gpu():
        return False
    try:
        result = subprocess.run(
            [
                ffmpeg,
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                # Some recent NVENC generations reject 64x64 frames even when
                # the driver and encoder are otherwise healthy.
                "color=size=256x256:rate=1:duration=1",
                "-frames:v",
                "1",
                "-c:v",
                "h264_nvenc",
                "-f",
                "null",
                "-",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _rate_to_float(value: str | None) -> float:
    if not value or value in {"0/0", "N/A"}:
        return 0.0
    try:
        return float(Fraction(value))
    except (ValueError, ZeroDivisionError):
        return 0.0


def probe_video(path: str, ffprobe: str | None = None) -> VideoInfo:
    ffprobe = ffprobe or find_ffprobe()
    if not ffprobe:
        raise PipelineError("ffprobe를 찾지 못했습니다. FFmpeg를 먼저 설치해 주세요.")
    command = [
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=index,codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate,nb_frames",
        "-of",
        "json",
        path,
    ]
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    if result.returncode != 0:
        raise PipelineError(f"영상 정보를 읽지 못했습니다.\n{result.stderr.strip()}")
    data = json.loads(result.stdout)
    streams = data.get("streams", [])
    videos = [stream for stream in streams if stream.get("codec_type") == "video"]
    if not videos:
        raise PipelineError("입력 파일에 영상 트랙이 없습니다.")
    video = videos[0]
    duration = float(data.get("format", {}).get("duration") or 0.0)
    fps = _rate_to_float(video.get("avg_frame_rate")) or _rate_to_float(video.get("r_frame_rate")) or 30.0
    try:
        frame_count = int(video.get("nb_frames") or 0)
    except ValueError:
        frame_count = 0
    if frame_count <= 0:
        frame_count = max(1, round(duration * fps))
    subtitles = [stream for stream in streams if stream.get("codec_type") == "subtitle"]
    return VideoInfo(
        duration=duration,
        fps=fps,
        width=int(video.get("width") or 0),
        height=int(video.get("height") or 0),
        frame_count=frame_count,
        video_codec=str(video.get("codec_name") or "unknown"),
        audio_streams=sum(stream.get("codec_type") == "audio" for stream in streams),
        subtitle_streams=subtitles,
    )


def probe_image(path: str, ffprobe: str | None = None) -> ImageInfo:
    ffprobe = ffprobe or find_ffprobe()
    if not ffprobe:
        raise PipelineError("ffprobe를 찾지 못했습니다. FFmpeg를 먼저 설치해 주세요.")
    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_name,width,height,pix_fmt",
            "-of",
            "json",
            path,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    if result.returncode != 0:
        raise PipelineError(f"이미지 정보를 읽지 못했습니다.\n{result.stderr.strip()}")
    streams = json.loads(result.stdout).get("streams", [])
    if not streams:
        raise PipelineError("이미지 스트림을 찾지 못했습니다.")
    stream = streams[0]
    pixel_format = str(stream.get("pix_fmt") or "unknown")
    alpha_formats = {"rgba", "bgra", "argb", "abgr", "gbrap", "gbrap10le", "gbrap12le", "gbrap16le",
                     "rgba64le", "rgba64be", "bgra64le", "bgra64be", "ya8", "ya16le", "ya16be", "pal8"}
    has_alpha = pixel_format in alpha_formats or pixel_format.startswith("yuva")
    return ImageInfo(
        width=int(stream.get("width") or 0),
        height=int(stream.get("height") or 0),
        codec=str(stream.get("codec_name") or "unknown"),
        pixel_format=pixel_format,
        has_alpha=has_alpha,
    )


def format_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _parse_ffmpeg_time(value: str) -> float:
    match = re.match(r"(\d+):(\d+):(\d+(?:\.\d+)?)", value)
    if not match:
        return 0.0
    return int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3))


class VideoUpscalePipeline:
    def __init__(
        self,
        settings: UpscaleSettings,
        log: Callable[[str], None] | None = None,
        progress: Callable[[float, str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        self.settings = settings
        self.log = log or (lambda _message: None)
        self.progress = progress or (lambda _value, _message: None)
        self.cancel_event = cancel_event or threading.Event()
        self.current_process: subprocess.Popen[str] | None = None
        self.ffmpeg = find_ffmpeg()
        self.ffprobe = find_ffprobe()
        self.realesrgan = find_realesrgan()
        self.rife = find_rife()
        self.info: VideoInfo | None = None
        self.cache_dir = self._cache_dir()
        self.input_frames = self.cache_dir / "frames_input"
        self.upscaled_frames = self.cache_dir / "frames_upscaled"
        self.interpolated_frames = self.cache_dir / "frames_interpolated"
        self.manifest_path = self.cache_dir / "manifest.json"

    def _cache_dir(self) -> Path:
        source = Path(self.settings.input_path).resolve()
        stat = source.stat()
        signature = {
            "cache_schema": 3,
            "path": str(source).lower(),
            "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns,
            "scale": self.settings.scale,
            "mode": self.settings.content_mode,
            "denoise": self.settings.denoise,
            "backend": self.settings.backend,
            "detail_preserve": self.settings.detail_preserve,
        }
        digest = hashlib.sha256(json.dumps(signature, sort_keys=True).encode("utf-8")).hexdigest()[:16]
        # Several ncnn Windows builds cannot open paths containing Korean or
        # other non-ASCII characters. Keep every AI-facing path in LocalAppData.
        return USER_DATA_DIR / "cache" / digest

    def cancel(self) -> None:
        self.cancel_event.set()
        process = self.current_process
        if process and process.poll() is None:
            try:
                if self.settings.backend == 'precision_stream' and os.name == 'nt':
                    subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
                else:
                    process.terminate()
            except OSError:
                pass

    def _check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            if self.settings.backend == 'precision_stream':
                raise PipelineCancelled('스트리밍 작업을 중지했습니다. 이어하기 캐시는 없습니다.')
            raise PipelineCancelled("사용자가 작업을 중지했습니다. 캐시는 유지됩니다.")

    def _run_process(
        self,
        command: list[str],
        cwd: Path | None = None,
        line_callback: Callable[[str], None] | None = None,
    ) -> None:
        self._check_cancelled()
        startupinfo = None
        if os.name == "nt":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        self.current_process = subprocess.Popen(
            command,
            cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            startupinfo=startupinfo,
        )
        recent: list[str] = []
        assert self.current_process.stdout is not None
        for raw_line in self.current_process.stdout:
            line = raw_line.strip()
            if line:
                recent.append(line)
                recent = recent[-20:]
                if line_callback:
                    line_callback(line)
            if self.cancel_event.is_set():
                self.cancel()
                break
        return_code = self.current_process.wait()
        self.current_process.stdout.close()
        self.current_process = None
        self._check_cancelled()
        if return_code != 0:
            details = "\n".join(recent[-20:])
            raise PipelineError(f"외부 프로그램 실행이 실패했습니다 (코드 {return_code}).\n{details}")

    def _write_manifest(self) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        data = {
            "settings": asdict(self.settings),
            "video": asdict(self.info) if self.info else None,
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        self.manifest_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def validate(self) -> None:
        source = Path(self.settings.input_path)
        output = Path(self.settings.output_path)
        if not source.is_file():
            raise PipelineError("입력 영상 파일을 찾을 수 없습니다.")
        if source.suffix.lower() not in VIDEO_EXTENSIONS:
            self.log("주의: 일반적이지 않은 확장자입니다. FFmpeg가 지원하면 계속 처리합니다.")
        if source.resolve() == output.resolve():
            raise PipelineError("입력 파일과 출력 파일은 같을 수 없습니다.")
        if self.settings.codec == 'prores422' and output.suffix.lower() != '.mov':
            raise PipelineError('ProRes 422 LT 출력은 .mov 경로를 선택하세요.')
        if self.settings.scale not in {2, 4}:
            raise PipelineError("확대 배율은 2배 또는 4배여야 합니다.")
        if not 0 <= self.settings.minimum_mbps <= 1000:
            raise PipelineError("최소 비트레이트는 0~1000 Mbps로 입력하세요.")
        if not 0 <= self.settings.detail_preserve <= 100:
            raise PipelineError("원본 디테일 보존 비율은 0~100이어야 합니다.")
        if not self.ffmpeg or not self.ffprobe:
            raise PipelineError("FFmpeg/ffprobe를 찾지 못했습니다.")
        if self.settings.backend in {"precision", "precision_fp16", "precision_stream"}:
            if self.settings.backend in {'precision_fp16', 'precision_stream'} and self.settings.precision_device == 'cpu':
                raise PipelineError('고속 FP16 모드는 NVIDIA GPU 전용입니다. 고정밀 장치를 NVIDIA GPU로 선택하세요.')
            if not (USER_DATA_DIR / "precision/Scripts/python.exe").is_file():
                raise PipelineError("고정밀 엔진이 없습니다. '고정밀 엔진 설치'를 먼저 실행하세요. Python 3.10이 필요합니다.")
            if self.settings.codec not in {"h265_10", "prores422"}:
                raise PipelineError("고정밀 AI는 H.265 10비트 또는 ProRes 422 LT 출력 형식을 선택하세요.")
            model = "realesr-animevideov3" if self.settings.content_mode == "anime" else "RealESRGAN_x4plus"
            if not (USER_DATA_DIR / "precision/models" / f"{model}.pth").is_file():
                raise PipelineError("고정밀 모델이 없습니다. 고정밀 엔진 설치를 완료해 주세요.")
            if self.settings.interpolation or self.settings.denoise != "none":
                raise PipelineError("고정밀 AI에서는 RIFE를 끄고 노이즈 제거를 '사용 안 함'으로 선택하세요.")
            color = subprocess.check_output([
                self.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                "stream=color_transfer,color_primaries", "-of", "json", self.settings.input_path,
            ], creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            if any(value in color.decode() for value in ("smpte2084", "arib-std-b67", "bt2020")):
                raise PipelineError("고정밀 모드는 SDR BT.709용입니다. HDR/BT.2020 입력은 아직 지원하지 않습니다.")
        if self.settings.backend == "ai" and not self.realesrgan:
            raise PipelineError("Real-ESRGAN AI 엔진이 없습니다. 먼저 'AI 엔진 설치'를 실행해 주세요.")
        if self.settings.interpolation and not self.rife:
            raise PipelineError("RIFE 프레임 보간 엔진이 없습니다. 먼저 'AI 엔진 설치'를 실행해 주세요.")
        output.parent.mkdir(parents=True, exist_ok=True)

    def run(self) -> Path:
        self.validate()
        self.progress(0.01, "영상 정보 분석")
        self.info = probe_video(self.settings.input_path, self.ffprobe)
        self.log(
            f"입력: {self.info.width}x{self.info.height}, {self.info.fps:.3f}fps, "
            f"{format_duration(self.info.duration)}, 약 {self.info.frame_count:,}프레임"
        )
        self.log(f"예상 출력: {self.info.width * self.settings.scale}x{self.info.height * self.settings.scale}")

        if self.settings.backend == 'precision_stream':
            return self._run_streaming()
        self._write_manifest()

        self._extract_frames()
        self._upscale_frames()
        if self.settings.detail_preserve and self.settings.backend == "ai":
            self.upscaled_frames = self._preserve_details()
        final_frames = self.upscaled_frames
        final_fps = self.info.fps
        if self.settings.interpolation:
            final_frames = self._interpolate_frames()
            final_fps *= 2
        output = self._encode(final_frames, final_fps)
        self.progress(1.0, "완료")
        if not self.settings.keep_cache:
            shutil.rmtree(self.cache_dir, ignore_errors=True)
            self.log("임시 캐시를 정리했습니다.")
        return output

    def _run_streaming(self) -> Path:
        assert self.info is not None
        source, output = self.settings.input_path, Path(self.settings.output_path).resolve()
        data = json.loads(subprocess.check_output([
            self.ffprobe, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
            'stream=avg_frame_rate,r_frame_rate', '-of', 'json', source,
        ], creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0))['streams'][0]
        average, rate = _rate_to_float(data.get('avg_frame_rate')), _rate_to_float(data.get('r_frame_rate'))
        if abs(average-rate) > .01:
            raise PipelineError('스트리밍 모드는 고정 FPS 전용입니다. 가변 FPS는 기존 고정밀 모드를 사용하세요.')
        partial = output.with_name(f'{output.stem}.{uuid.uuid4().hex}.partial{output.suffix}')
        width, height, fps = self.info.width, self.info.height, self.info.fps
        decode = [self.ffmpeg, '-v', 'error', '-i', source, '-map', '0:v:0',
                  '-fps_mode', 'passthrough', '-pix_fmt', 'bgr48le', '-f', 'rawvideo', 'pipe:1']
        encode = [self.ffmpeg, '-v', 'error', '-y', '-f', 'rawvideo', '-pixel_format', 'bgr48le',
                  '-video_size', f'{width*self.settings.scale}x{height*self.settings.scale}',
                  '-framerate', f'{fps:.8f}', '-i', 'pipe:0', '-i', source,
                  '-map', '0:v:0', '-map', '1:a?']
        if output.suffix.lower() == '.mkv':
            encode += ['-map', '1:s?', '-c:a', 'copy', '-c:s', 'copy']
        else:
            subtitles = [s for s in self.info.subtitle_streams if s.get('codec_name') in TEXT_SUBTITLE_CODECS]
            for stream in subtitles:
                encode += ['-map', f"1:{stream['index']}"]
            if len(subtitles) < len(self.info.subtitle_streams):
                self.log('주의: 출력 용기와 호환되지 않는 이미지 자막은 제외됩니다.')
            if subtitles:
                encode += ['-c:s', 'mov_text']
            encode += ['-c:a', 'pcm_s24le'] if self.settings.codec == 'prores422' else ['-c:a', 'aac', '-b:a', '320k']
        encode += ['-vf', 'scale=out_color_matrix=bt709:out_range=tv'] + self._encoder_args()
        encode += ['-map_metadata', '1', '-map_chapters', '1', '-colorspace', 'bt709',
                   '-color_primaries', 'bt709', '-color_trc', 'bt709', '-color_range', 'tv']
        if output.suffix.lower() != '.mkv':
            encode += ['-movflags', '+faststart']
        encode += [str(partial)]
        model = 'realesr-animevideov3' if self.settings.content_mode == 'anime' else 'RealESRGAN_x4plus'
        job = {'width': width, 'height': height, 'scale': self.settings.scale,
               'preserve': self.settings.detail_preserve,
               'model': str(USER_DATA_DIR/'precision/models'/f'{model}.pth'),
               'decode': decode, 'encode': encode}
        directory = USER_DATA_DIR/'stream_jobs'
        directory.mkdir(parents=True, exist_ok=True)
        path = directory/f'{uuid.uuid4().hex}.json'
        self.log('스트리밍 FP16: 같은 모델/원본 혼합, PNG 프레임 저장 없음, 중단 후 이어하기 불가')
        def update(line):
            if line.startswith('STREAM_FRAME='):
                frame = int(line.split('=', 1)[1])
                self.progress(min(.99, frame/max(1, self.info.frame_count)), f'스트리밍 AI {frame}/{self.info.frame_count}')
            else:
                self.log(line)
        try:
            path.write_text(json.dumps(job), encoding='utf-8')
            self._run_process([str(USER_DATA_DIR/'precision/Scripts/python.exe'),
                               str(RESOURCE_DIR/'precision_stream.py'), str(path)], line_callback=update)
            if not partial.is_file() or not partial.stat().st_size:
                raise PipelineError('스트리밍 출력이 생성되지 않았습니다.')
            if self.settings.preserve_bitrate:
                VideoDenoisePipeline(VideoDenoiseSettings(source, str(partial),
                    codec='prores422' if self.settings.codec == 'prores422' else 'h265',
                    preserve_bitrate=True, minimum_mbps=self.settings.minimum_mbps), log=self.log)._verify_bitrate(partial)
            result = probe_video(str(partial), self.ffprobe)
            if abs(result.frame_count-self.info.frame_count) > 1:
                raise PipelineError('스트리밍 출력 프레임 수가 원본과 다릅니다.')
            os.replace(partial, output)
        finally:
            for temp in (path, partial):
                # Windows may release the killed encoder's handle after the
                # Python parent exits. Do not mask cancellation with WinError32.
                for attempt in range(50):
                    try:
                        temp.unlink(missing_ok=True)
                        break
                    except PermissionError:
                        if attempt == 49:
                            self.log(f'임시 파일 잠금이 남아 있습니다: {temp}')
                        else:
                            time.sleep(.1)
        self.progress(1, '완료')
        self.log(f'완료: {output}')
        return output

    def _preserve_details(self) -> Path:
        assert self.info is not None
        target = self.cache_dir / "frames_detail_preserved"
        marker = target / ".complete"
        expected = len(list(self.upscaled_frames.glob("*.png")))
        if marker.exists() and len(list(target.glob("*.png"))) == expected:
            self.log("원본 디테일 보존: 캐시 재사용")
            return target
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        weight = self.settings.detail_preserve / 100
        self.log(f"원본 디테일 보존: AI {100-self.settings.detail_preserve}% + 원본 Lanczos {self.settings.detail_preserve}%")
        width = self.info.width * self.settings.scale
        height = self.info.height * self.settings.scale
        command = [
            self.ffmpeg, "-hide_banner", "-y",
            "-framerate", f"{self.info.fps:.8f}", "-start_number", "1",
            "-i", str(self.upscaled_frames / "%08d.png"),
            "-i", self.settings.input_path,
            "-filter_complex",
            f"[0:v]setpts=PTS-STARTPTS,format=rgb24[ai];"
            f"[1:v:0]setpts=PTS-STARTPTS,scale={width}:{height}:flags=lanczos,format=rgb24[orig];"
            f"[ai][orig]blend=all_expr='A*{1-weight:.4f}+B*{weight:.4f}':shortest=1[out]",
            "-map", "[out]", "-frames:v", str(expected),
            "-fps_mode", "passthrough", "-start_number", "1",
            str(target / "%08d.png"), "-progress", "pipe:1", "-nostats",
        ]

        def on_line(line: str) -> None:
            if line.startswith("frame="):
                try:
                    done = int(line.split("=", 1)[1])
                    self.progress(0.72, f"원본 디테일 보존 {done:,}/{expected:,}")
                except ValueError:
                    pass

        self._run_process(command, line_callback=on_line)
        if len(list(target.glob("*.png"))) != expected:
            raise PipelineError("원본 디테일 보존 프레임 수가 예상과 다릅니다.")
        marker.touch()
        return target

    def _extract_frames(self) -> None:
        assert self.info is not None
        marker = self.input_frames / ".complete"
        existing = len(list(self.input_frames.glob("*.png"))) if self.input_frames.exists() else 0
        if marker.exists() and existing > 0:
            self.log(f"1/4 프레임 추출: 캐시 재사용 ({existing:,}장)")
            self.progress(0.15, "추출 프레임 캐시 재사용")
            return
        if self.input_frames.exists():
            shutil.rmtree(self.input_frames)
        self.input_frames.mkdir(parents=True, exist_ok=True)
        filters = []
        denoise_filters = {
            "none": "",
            "low": "hqdn3d=1.5:1.5:6:6",
            "medium": "hqdn3d=3:3:8:8",
            "high": "hqdn3d=4.5:4.5:10:10",
        }
        if denoise_filters.get(self.settings.denoise):
            filters.append(denoise_filters[self.settings.denoise])
        command = [
            self.ffmpeg,
            "-hide_banner",
            "-y",
            "-i",
            self.settings.input_path,
            "-map",
            "0:v:0",
            "-fps_mode",
            "passthrough",
        ]
        if filters:
            command.extend(["-vf", ",".join(filters)])
        if self.settings.backend in {"precision", "precision_fp16"}:
            command.extend(["-pix_fmt", "rgb48be"])
            if self.settings.backend == 'precision_fp16':
                command.extend(['-compression_level', '0'])
        command.extend(["-start_number", "1", str(self.input_frames / "%08d.png"), "-progress", "pipe:1", "-nostats"])
        self.log("1/4 원본 프레임 추출 중...")

        def on_line(line: str) -> None:
            if line.startswith("frame="):
                try:
                    value = int(line.split("=", 1)[1]) / max(1, self.info.frame_count)
                    self.progress(0.02 + min(1.0, value) * 0.13, "원본 프레임 추출")
                except ValueError:
                    pass

        self._run_process(command, line_callback=on_line)
        marker.touch()
        actual = len(list(self.input_frames.glob("*.png")))
        if actual == 0:
            raise PipelineError("영상에서 프레임을 추출하지 못했습니다.")
        self.info.frame_count = actual
        self._write_manifest()
        self.log(f"프레임 추출 완료: {actual:,}장")

    @staticmethod
    def _link_or_copy(source: Path, target: Path) -> None:
        try:
            os.link(source, target)
        except OSError:
            shutil.copy2(source, target)

    def _upscale_frames(self) -> None:
        assert self.info is not None
        self.upscaled_frames.mkdir(parents=True, exist_ok=True)
        inputs = sorted(self.input_frames.glob("*.png"))
        missing = [path for path in inputs if not (self.upscaled_frames / path.name).exists()]
        completed = len(inputs) - len(missing)
        if not missing:
            self.log(f"2/4 업스케일: 캐시 재사용 ({len(inputs):,}장)")
            self.progress(0.72, "업스케일 프레임 캐시 재사용")
            return
        self.log(f"2/4 업스케일 시작: 완료 {completed:,} / 전체 {len(inputs):,}")
        if self.settings.backend in {"precision", "precision_fp16"}:
            model = "realesr-animevideov3" if self.settings.content_mode == "anime" else "RealESRGAN_x4plus"
            command = [str(USER_DATA_DIR / "precision/Scripts/python.exe"),
                       str(RESOURCE_DIR / "precision_upscale.py"),
                       "--input", str(self.input_frames), "--output", str(self.upscaled_frames),
                       "--model", str(USER_DATA_DIR / "precision/models" / f"{model}.pth"),
                       "--scale", str(self.settings.scale), "--preserve", str(self.settings.detail_preserve)]
            fast = self.settings.backend == 'precision_fp16'
            command.extend(["--device", 'cuda' if fast else self.settings.precision_device,
                            "--precision", 'fp16' if fast else 'fp32'])
            self.log('고정밀 AI 고속: NVIDIA FP16 추론 / 16비트 프레임 / float32 원본 혼합' if fast
                     else '고정밀 AI: FP32 추론 / 16비트 프레임')
            def update(line: str) -> None:
                if line.startswith("FRAME="):
                    done = int(line.split("=", 1)[1].split("/")[0])
                    self.progress(0.15 + 0.57 * done / len(inputs), f"고정밀 AI {done}/{len(inputs)}")
                else:
                    self.log(line)
            self._run_process(command, line_callback=update)
            self.progress(0.72, "16비트 프레임 처리 완료")
            return
        if self.settings.backend == "lanczos":
            self._upscale_lanczos(inputs)
            return
        self._upscale_ai(missing, len(inputs), completed)

    def _upscale_lanczos(self, inputs: list[Path]) -> None:
        assert self.info is not None
        command = [
            self.ffmpeg,
            "-hide_banner",
            "-y",
            "-framerate",
            f"{self.info.fps:.8f}",
            "-start_number",
            "1",
            "-i",
            str(self.input_frames / "%08d.png"),
            "-vf",
            f"scale=iw*{self.settings.scale}:ih*{self.settings.scale}:flags=lanczos",
            "-start_number",
            "1",
            str(self.upscaled_frames / "%08d.png"),
            "-progress",
            "pipe:1",
            "-nostats",
        ]

        def on_line(line: str) -> None:
            if line.startswith("frame="):
                try:
                    ratio = int(line.split("=", 1)[1]) / max(1, len(inputs))
                    self.progress(0.15 + min(1.0, ratio) * 0.57, "Lanczos 업스케일")
                except ValueError:
                    pass

        self._run_process(command, line_callback=on_line)

    def _model_name(self) -> str:
        if self.settings.content_mode == "anime":
            return "realesr-animevideov3"
        return "realesrgan-x4plus"

    def _upscale_ai(self, missing: list[Path], total: int, completed: int) -> None:
        assert self.realesrgan
        batch_size = 120
        stage_root = self.cache_dir / "batch_stage"
        safe_real_2x = self.settings.content_mode == "real" and self.settings.scale == 2
        if safe_real_2x:
            self.log("실사 2배 안전 모드: AI 4배 추론 후 고품질 2배 축소를 적용합니다.")
        for offset in range(0, len(missing), batch_size):
            self._check_cancelled()
            batch = missing[offset : offset + batch_size]
            stage_input = stage_root / "input"
            if stage_root.exists():
                shutil.rmtree(stage_root)
            stage_input.mkdir(parents=True)
            if safe_real_2x:
                ai_output = stage_root / "native_4x"
                resized_output = stage_root / "resized_2x"
                ai_output.mkdir(parents=True)
                resized_output.mkdir(parents=True)
                for index, source in enumerate(batch, start=1):
                    self._link_or_copy(source, stage_input / f"{index:08d}.png")
                ai_scale = 4
            else:
                ai_output = self.upscaled_frames
                resized_output = None
                for source in batch:
                    self._link_or_copy(source, stage_input / source.name)
                ai_scale = self.settings.scale
            command = [
                self.realesrgan,
                "-i",
                str(stage_input),
                "-o",
                str(ai_output),
                "-n",
                self._model_name(),
                "-s",
                str(ai_scale),
                "-g",
                "0",
                "-j",
                "1:2:2",
                "-f",
                "png",
            ]
            if self.settings.tile_size > 0:
                command.extend(["-t", str(self.settings.tile_size)])
            self._run_process(command, cwd=Path(self.realesrgan).parent)
            if safe_real_2x:
                assert resized_output is not None
                resize_command = [
                    self.ffmpeg,
                    "-hide_banner",
                    "-y",
                    "-framerate",
                    "1",
                    "-start_number",
                    "1",
                    "-i",
                    str(ai_output / "%08d.png"),
                    "-vf",
                    "scale=iw/2:ih/2:flags=lanczos",
                    "-fps_mode",
                    "passthrough",
                    "-start_number",
                    "1",
                    str(resized_output / "%08d.png"),
                ]
                self._run_process(resize_command)
                for index, source in enumerate(batch, start=1):
                    resized = resized_output / f"{index:08d}.png"
                    if not resized.is_file():
                        raise PipelineError(f"안전 모드 축소 프레임이 누락되었습니다: {resized.name}")
                    os.replace(resized, self.upscaled_frames / source.name)
            done = completed + min(offset + len(batch), len(missing))
            self.progress(0.15 + (done / max(1, total)) * 0.57, f"AI 업스케일 {done:,}/{total:,}")
            self.log(f"AI 업스케일: {done:,}/{total:,}프레임")
        shutil.rmtree(stage_root, ignore_errors=True)

    def _interpolate_frames(self) -> Path:
        assert self.rife and self.info is not None
        inputs = sorted(self.upscaled_frames.glob("*.png"))
        if len(inputs) < 2:
            raise PipelineError("프레임 보간에 필요한 프레임이 부족합니다.")
        # Directory mode already creates 2N frames by default. Avoid -n because
        # several packaged models accept custom counts only with exact rife-v4.
        # 2N frames at 2F fps preserve the original N/F duration.
        expected = len(inputs) * 2
        existing = len(list(self.interpolated_frames.glob("*.png"))) if self.interpolated_frames.exists() else 0
        if existing >= expected:
            self.log(f"3/4 프레임 보간: 캐시 재사용 ({existing:,}장)")
            self.progress(0.88, "보간 프레임 캐시 재사용")
            return self.interpolated_frames
        if self.interpolated_frames.exists():
            shutil.rmtree(self.interpolated_frames)
        self.interpolated_frames.mkdir(parents=True)
        self.log(f"3/4 RIFE 프레임 보간 시작: {self.info.fps:.3f} → {self.info.fps * 2:.3f}fps")
        model = "rife-anime" if self.settings.content_mode == "anime" else "rife-v4.6"
        command = [
            self.rife,
            "-i",
            str(self.upscaled_frames),
            "-o",
            str(self.interpolated_frames),
            "-m",
            model,
            "-f",
            "%08d.png",
        ]
        if self.info.width * self.settings.scale >= 3840 or self.info.height * self.settings.scale >= 2160:
            command.append("-u")
        self.progress(0.73, f"RIFE GPU 배치 보간 ({expected:,}프레임 생성)")
        self._run_process(command, cwd=Path(self.rife).parent)
        actual = len(list(self.interpolated_frames.glob("*.png")))
        if actual != expected:
            raise PipelineError(f"RIFE 출력 프레임 수가 예상과 다릅니다 ({actual:,}/{expected:,}).")
        self.progress(0.88, f"RIFE 보간 완료 ({actual:,}프레임)")
        return self.interpolated_frames

    def _encoder_args(self) -> list[str]:
        if self.settings.codec == 'prores422':
            # Retain the existing settings key; all ProRes output now uses LT.
            self.log(f'ProRes 422 LT: 품질 우선 압축 ({self.settings.quality}) / 10비트 4:2:2 / CPU 인코딩')
            return prores_lt_encoder_args(self.settings.quality)
        if self.settings.preserve_bitrate:
            args = VideoDenoisePipeline(VideoDenoiseSettings(
                self.settings.input_path, self.settings.output_path,
                codec="h265" if self.settings.codec in {"h265", "h265_10"} else "h264",
                hardware_encode=self.settings.hardware_encode,
                preserve_bitrate=True, minimum_mbps=self.settings.minimum_mbps,
            ), log=self.log)._encoder_args()
            if self.settings.codec != "h265_10":
                args = ['yuv420p' if v in {'p010le', 'yuv420p10le'} else v for v in args]
                if '-profile:v' in args:
                    index = args.index('-profile:v')
                    del args[index:index+2]
            return args
        if self.settings.codec == "h265_10":
            return VideoDenoisePipeline(VideoDenoiseSettings(
                self.settings.input_path, self.settings.output_path,
                codec="h265", quality=self.settings.quality,
                hardware_encode=self.settings.hardware_encode,
            ))._encoder_args()
        quality = {
            "high": {"cpu": "17", "nv": "16"},
            "balanced": {"cpu": "20", "nv": "19"},
            "small": {"cpu": "24", "nv": "23"},
        }.get(self.settings.quality, {"cpu": "20", "nv": "19"})
        if self.settings.hardware_encode and nvenc_available():
            encoder = "hevc_nvenc" if self.settings.codec == "h265" else "h264_nvenc"
            return ["-c:v", encoder, "-preset", "p6", "-tune", "hq", "-rc", "vbr", "-cq", quality["nv"], "-b:v", "0"]
        encoder = "libx265" if self.settings.codec == "h265" else "libx264"
        return ["-c:v", encoder, "-preset", "slow", "-crf", quality["cpu"]]

    def _encode(self, frames: Path, fps: float) -> Path:
        assert self.info is not None
        output = Path(self.settings.output_path).resolve()
        self.log("4/4 최종 영상 인코딩 및 원본 오디오 결합 중...")
        command = [
            self.ffmpeg,
            "-hide_banner",
            "-y",
            "-framerate",
            f"{fps:.8f}",
            "-start_number",
            "1",
            "-i",
            str(frames / "%08d.png"),
            "-i",
            self.settings.input_path,
            "-map",
            "0:v:0",
            "-map",
            "1:a?",
        ]
        is_mkv = output.suffix.lower() == ".mkv"
        if is_mkv:
            command.extend(["-map", "1:s?", "-c:a", "copy", "-c:s", "copy"])
        else:
            supported_subtitles = [
                stream for stream in self.info.subtitle_streams if stream.get("codec_name") in TEXT_SUBTITLE_CODECS
            ]
            for stream in supported_subtitles:
                command.extend(["-map", f"1:{stream['index']}"])
            if self.info.subtitle_streams and len(supported_subtitles) < len(self.info.subtitle_streams):
                self.log("주의: MP4와 호환되지 않는 이미지 자막은 제외했습니다. 모두 보존하려면 MKV로 출력하세요.")
            command.extend(["-c:a", "pcm_s24le"] if self.settings.codec == 'prores422' else ["-c:a", "aac", "-b:a", "320k"])
            if supported_subtitles:
                command.extend(["-c:s", "mov_text"])
        command.extend(self._encoder_args())
        if self.settings.backend in {"precision", "precision_fp16"}:
            command.extend(["-vf", "scale=out_color_matrix=bt709:out_range=tv",
                            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"])
        if self.settings.codec not in {"h265_10", "prores422"}:
            command.extend(["-pix_fmt", "yuv420p"])
        command.extend(["-map_metadata", "1", "-map_chapters", "1"])
        if not is_mkv:
            command.extend(["-movflags", "+faststart"])
        command.extend([str(output), "-progress", "pipe:1", "-nostats"])

        def on_line(line: str) -> None:
            if line.startswith("out_time="):
                raw_time = line.split("=", 1)[1]
                if raw_time == "N/A":
                    return
                elapsed = _parse_ffmpeg_time(raw_time)
                ratio = elapsed / max(0.001, self.info.duration)
                self.progress(0.88 + min(1.0, ratio) * 0.12, "최종 영상 인코딩")

        self._run_process(command, line_callback=on_line)
        if not output.exists() or output.stat().st_size == 0:
            raise PipelineError("최종 영상 파일이 생성되지 않았습니다.")
        if self.settings.preserve_bitrate:
            VideoDenoisePipeline(VideoDenoiseSettings(
                self.settings.input_path, str(output), preserve_bitrate=True,
                minimum_mbps=self.settings.minimum_mbps,
                codec='prores422' if self.settings.codec == 'prores422' else 'h265',
            ), log=self.log)._verify_bitrate(output)
        self.log(f"완료: {output}")
        return output


class VideoDenoisePipeline:
    """Clean compression blotches/noise without changing resolution or FPS."""

    FILTERS = {
        "none": "null",
        "light": "hqdn3d=1.5:1.5:6:6",
        # This preset is intentionally identical to the existing medium
        # extraction filter. It best matched the supplied clean reference.
        "balanced": "hqdn3d=3:3:8:8",
        "strong": "hqdn3d=4.5:4.5:10:10",
    }

    def __init__(
        self,
        settings: VideoDenoiseSettings,
        log: Callable[[str], None] | None = None,
        progress: Callable[[float, str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        self.settings = settings
        self.log = log or (lambda _message: None)
        self.progress = progress or (lambda _value, _message: None)
        self.cancel_event = cancel_event or threading.Event()
        self.current_process: subprocess.Popen[str] | None = None
        self.ffmpeg = find_ffmpeg()
        self.ffprobe = find_ffprobe()
        self.info: VideoInfo | None = None

    def cancel(self) -> None:
        self.cancel_event.set()
        process = self.current_process
        if process and process.poll() is None:
            try:
                if self.settings.filter_device == "cuda" and os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
                else:
                    process.terminate()
            except OSError:
                pass

    def _check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise PipelineCancelled("사용자가 노이즈 제거 작업을 중지했습니다.")

    def validate(self) -> None:
        source = Path(self.settings.input_path)
        output = Path(self.settings.output_path)
        if not source.is_file():
            raise PipelineError("입력 영상 파일을 찾을 수 없습니다.")
        if source.resolve() == output.resolve():
            raise PipelineError("입력 파일과 출력 파일은 같을 수 없습니다.")
        width = self.settings.protect_line_width
        if not isinstance(width, int) or isinstance(width, bool) or not 0 <= width <= 8:
            raise PipelineError('가는 선 보호 굵기는 0(끔)~8 px 정수여야 합니다.')
        if self.settings.strength not in self.FILTERS:
            raise PipelineError("지원하지 않는 노이즈 제거 강도입니다.")
        if self.settings.glow_color not in {"blue", "red", "yellow", "magenta", "all"}:
            raise PipelineError("지원하지 않는 발광 색상입니다.")
        if self.settings.codec not in {"h264", "h265", "prores422"}:
            raise PipelineError("지원하지 않는 영상 코덱입니다.")
        if self.settings.codec == 'prores422' and output.suffix.lower() != '.mov':
            raise PipelineError('ProRes 422 LT 출력은 .mov 경로를 선택하세요.')
        if self.settings.strength == 'none' and any((self.settings.shadow_only, self.settings.glow_only, self.settings.combined_clean, self.settings.deband)):
            raise PipelineError('형식 변환만 하려면 암부·발광부·통합·밴딩 옵션을 모두 꺼주세요.')
        if not 0 <= self.settings.minimum_mbps <= 1000:
            raise PipelineError("최소 비트레이트는 0~1000 Mbps로 입력하세요.")
        if not self.ffmpeg or not self.ffprobe:
            raise PipelineError("FFmpeg/ffprobe를 찾지 못했습니다.")
        if self.settings.filter_device not in {"cpu", "cuda"}:
            raise PipelineError("지원하지 않는 필터 처리 장치입니다.")
        if self.settings.filter_device == "cuda":
            if not 0 <= self.settings.original_keep <= 100:
                raise PipelineError("원본 유지 비율은 0~100이어야 합니다.")
            if not any((self.settings.shadow_only, self.settings.glow_only, self.settings.combined_clean)):
                raise PipelineError("NVIDIA 필터를 사용하려면 암부·발광부·통합 완화 중 하나를 선택하세요.")
            if not (USER_DATA_DIR / "precision/Scripts/python.exe").is_file():
                raise PipelineError("상단의 고정밀 엔진 설치로 CUDA 엔진을 설치하세요.")
        if sum((self.settings.shadow_only, self.settings.glow_only, self.settings.combined_clean)) > 1:
            raise PipelineError("암부·발광부·통합 완화 중 하나만 선택하세요.")
        if self.settings.shadow_only or self.settings.glow_only or self.settings.combined_clean:
            metadata = subprocess.check_output([
                self.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                "stream=color_transfer,color_primaries", "-of", "json", self.settings.input_path,
            ], creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0).decode()
            if any(value in metadata for value in ("smpte2084", "arib-std-b67", "bt2020")):
                raise PipelineError("선택 영역 완화는 SDR 전용입니다. HDR/BT.2020은 지원하지 않습니다.")
        output.parent.mkdir(parents=True, exist_ok=True)

    def _video_filter(self) -> str:
        if self.settings.combined_clean:
            return self._combined_filter()
        if self.settings.glow_only:
            return self._glow_filter()
        if self.settings.shadow_only:
            return self._shadow_filter()
        filters = [self.FILTERS[self.settings.strength]]
        if self.settings.deband:
            filters.append("gradfun=strength=1.0:radius=16")
        chain = ",".join(filters)
        weight = self.settings.original_keep / 100
        if not 0 <= weight <= 1:
            raise PipelineError("원본 유지 비율은 0~100이어야 합니다.")
        if weight:
            return (f"format=yuv420p10le,split[orig][work];[work]{chain}[clean];"
                    f"[clean][orig]blend=all_expr='A*{1-weight:.4f}+B*{weight:.4f}'")
        return chain

    def _combined_filter(self) -> str:
        keep = self.settings.original_keep / 100
        if not 0 <= keep <= 1:
            raise PipelineError("원본 유지 비율은 0~100이어야 합니다.")
        # Each selective stage is reduced to 70% effect to soften overlap.
        # User original retention is applied once, against the input frame.
        stage = VideoDenoisePipeline(replace(self.settings, original_keep=30,
                                            combined_clean=False))
        def renamed(graph: str, prefix: str) -> str:
            graph = graph.removesuffix(",format=yuv420p10le")
            return re.sub(r"\[([A-Za-z0-9_]+)\]", lambda m: f"[{prefix}{m.group(1)}]", graph)
        shadow = renamed(stage._shadow_filter(), "s_")
        glow = renamed(stage._glow_filter(), "g_")
        return ("scale=in_range=auto:out_range=tv,format=yuv444p10le,split[combined_input][original_input];"
                f"[combined_input]{shadow}[shadow_done];[shadow_done]{glow}[clean_done];"
                f"[clean_done][original_input]blend=all_expr='A*{1-keep:.4f}+B*{keep:.4f}',"
                "format=yuv420p10le")

    def _glow_filter(self) -> str:
        spatial, tonal, threshold = {
            "light": (14, 0.04, 0.006), "balanced": (28, 0.065, 0.009),
            "strong": (44, 0.09, 0.012),
        }[self.settings.strength]
        keep = self.settings.original_keep / 100
        if not 0 <= keep <= 1:
            raise PipelineError("원본 유지 비율은 0~100이어야 합니다.")
        # Soft color gates in full-resolution 10-bit YUV. Brightness-only
        # selection is intentionally limited to highlights to protect midtones.
        color_masks = {
            "blue": "clip((cb(X,Y)-512)/48,0,1)*clip((556-cr(X,Y))/60,0,1)",
            "red": "clip((cr(X,Y)-536)/64,0,1)*clip((544-cb(X,Y))/96,0,1)",
            "yellow": "clip((500-cb(X,Y))/64,0,1)*clip((580-cr(X,Y))/96,0,1)*clip((cr(X,Y)-460)/48,0,1)",
            "magenta": "clip((cb(X,Y)-528)/64,0,1)*clip((cr(X,Y)-536)/64,0,1)",
            "all": "1",
        }
        brightness = "clip((lum(X,Y)-440)/260,0,1)" if self.settings.glow_color == "all" else "clip((lum(X,Y)-140)/140,0,1)"
        glow = f"1023*{color_masks[self.settings.glow_color]}*{brightness}*{1-keep:.4f}"
        edge = "1023*clip(1-lum(X,Y)/120,0,1)"
        return ("scale=in_range=auto:out_range=tv,format=yuv444p10le,split=4[base][work][color][edges];"
                f"[work]bilateral=sigmaS={spatial}:sigmaR={tonal}:planes=7,"
                f"deband=1thr={threshold}:2thr={threshold}:3thr={threshold}:range=12[clean];"
                f"[color]geq=lum='{glow}':cb='{glow}':cr='{glow}',gblur=sigma=2[glowmask];"
                f"[edges]sobel=planes=1,dilation,geq=lum='{edge}':cb='{edge}':cr='{edge}'[edgemask];"
                "[glowmask][edgemask]blend=all_expr='A*B/1023'[mask];"
                "[base][clean][mask]maskedmerge,format=yuv420p10le")

    def _shadow_filter(self) -> str:
        # Work at 10 bits, including the mask. Luma values are limited-range
        # BT.709: Y=64 black, Y=940 white. Fade the effect between Y=120..360.
        spatial, tonal = {"light": (4, 0.025), "balanced": (10, 0.04),
                          "strong": (18, 0.06)}[self.settings.strength]
        keep = self.settings.original_keep / 100
        if not 0 <= keep <= 1:
            raise PipelineError("원본 유지 비율은 0~100이어야 합니다.")
        mask = f"1023*clip((360-lum(X,Y))/240,0,1)*{1-keep:.4f}"
        clean = (f"bilateral=sigmaS={spatial}:sigmaR={tonal}:planes=7,"
                 f"{self.FILTERS[self.settings.strength]}")
        if self.settings.deband:
            clean += ",deband=1thr=0.006:2thr=0.006:3thr=0.006:range=12"
        return ("scale=in_range=auto:out_range=tv,format=yuv444p10le,split=3[base][work][masksrc];"
                f"[work]{clean}[clean];"
                f"[masksrc]geq=lum='{mask}':cb='{mask}':cr='{mask}'[mask];"
                "[base][clean][mask]maskedmerge,format=yuv420p10le")

    def _encoder_args(self) -> list[str]:
        if self.settings.codec == 'prores422':
            self.log(f'ProRes 422 LT: 품질 우선 압축 ({self.settings.quality}) / 10비트 4:2:2 / CPU 인코딩 / CBR 목표 미적용')
            return prores_lt_encoder_args(self.settings.quality)
        if self.settings.preserve_bitrate:
            return self._bitrate_encoder_args()
        quality = {
            "high": {"cpu": "17", "nv": "16"},
            "balanced": {"cpu": "20", "nv": "19"},
            "small": {"cpu": "24", "nv": "23"},
        }.get(self.settings.quality, {"cpu": "17", "nv": "16"})
        if self.settings.hardware_encode and nvenc_available():
            if self.settings.codec == "h265":
                return [
                    "-c:v",
                    "hevc_nvenc",
                    "-profile:v",
                    "main10",
                    "-pix_fmt",
                    "p010le",
                    "-preset",
                    "p7",
                    "-tune",
                    "hq",
                    "-rc:v",
                    "vbr",
                    "-cq:v",
                    quality["nv"],
                    "-b:v",
                    "0",
                    "-tag:v",
                    "hvc1",
                ]
            return [
                "-c:v",
                "h264_nvenc",
                "-pix_fmt",
                "yuv420p",
                "-preset",
                "p7",
                "-tune",
                "hq",
                "-rc:v",
                "vbr",
                "-cq:v",
                quality["nv"],
                "-b:v",
                "0",
            ]
        if self.settings.codec == "h265":
            return [
                "-c:v",
                "libx265",
                "-preset",
                "medium",
                "-crf",
                quality["cpu"],
                "-pix_fmt",
                "yuv420p10le",
                "-tag:v",
                "hvc1",
            ]
        return [
            "-c:v",
            "libx264",
            "-preset",
            "slow",
            "-crf",
            quality["cpu"],
            "-pix_fmt",
            "yuv420p",
        ]

    def _bitrate_policy(self) -> tuple[int, int]:
        cached = getattr(self, '_bitrate_cache', None)
        if cached is not None:
            return cached
        data = json.loads(subprocess.check_output([
            self.ffprobe, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
            'stream=bit_rate,duration:format=duration', '-of', 'json', self.settings.input_path,
        ], creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0))
        stream = data['streams'][0]
        bitrate = int(stream.get('bit_rate') or 0)
        if bitrate <= 0:
            duration = float(stream.get('duration') or data.get('format', {}).get('duration') or 0)
            if duration <= 0:
                raise PipelineError('원본 비트레이트를 계산할 수 없습니다.')
            sizes = subprocess.check_output([
                self.ffprobe, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                'packet=size', '-of', 'csv=p=0', self.settings.input_path,
            ], creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0).decode()
            bitrate = int(sum(int(m.group(1)) for s in sizes.splitlines()
                              if (m := re.match(r'^\s*(\d+)', s))) * 8 / duration)
        floor = max(bitrate, round(self.settings.minimum_mbps * 1_000_000))
        if floor <= 0:
            raise PipelineError('유효한 원본 영상 비트레이트가 없습니다.')
        # Startup buffering can make short-clip averages undershoot CBR targets.
        target = ((int(floor * 1.15) + 999) // 1000) * 1000
        self._bitrate_cache = (floor, target)
        if self.settings.codec == 'prores422':
            self.log(f'ProRes 자동 비트레이트 / 완료 시 최소 {floor/1e6:.3f} Mbps 이상 검사')
        else:
            self.log(f'비트레이트 유지: 최소 {floor/1e6:.3f} Mbps / CBR 목표 {target/1e6:.3f} Mbps')
        return self._bitrate_cache

    def _bitrate_encoder_args(self) -> list[str]:
        _, target = self._bitrate_policy()
        rate = ['-b:v', str(target), '-minrate', str(target), '-maxrate', str(target), '-bufsize', str(target//2)]
        if self.settings.hardware_encode and nvenc_available():
            encoder = 'hevc_nvenc' if self.settings.codec == 'h265' else 'h264_nvenc'
            pixel = 'p010le' if self.settings.codec == 'h265' else 'yuv420p'
            args = ['-c:v', encoder, '-pix_fmt', pixel, '-preset', 'p7', '-tune', 'hq', '-rc:v', 'cbr', '-cbr_padding', '1'] + rate
            if self.settings.codec == 'h265':
                args += ['-profile:v', 'main10', '-tag:v', 'hvc1']
            return args
        if self.settings.codec == 'h265':
            kbps = target // 1000
            return ['-c:v', 'libx265', '-pix_fmt', 'yuv420p10le', '-preset', 'medium',
                    '-tag:v', 'hvc1'] + rate + ['-x265-params', f'strict-cbr=1:hrd=1:vbv-maxrate={kbps}:vbv-bufsize={kbps//2}']
        return ['-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-preset', 'slow'] + rate + ['-x264-params', 'nal-hrd=cbr:filler=1']

    def _verify_bitrate(self, path: Path) -> None:
        if not self.settings.preserve_bitrate:
            return
        floor, _ = self._bitrate_policy()
        data = json.loads(subprocess.check_output([
            self.ffprobe, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
            'stream=bit_rate', '-of', 'json', str(path),
        ], creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0))
        rate = int(data['streams'][0].get('bit_rate') or 0)
        if rate <= 0:
            # Matroska generally does not store a per-stream bitrate field.
            duration = probe_video(str(path), self.ffprobe).duration
            packets = subprocess.check_output([
                self.ffprobe, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                'packet=size', '-of', 'csv=p=0', str(path),
            ], creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0).decode()
            rate = int(sum(int(m.group(1)) for s in packets.splitlines()
                           if (m := re.match(r'^\s*(\d+)', s))) * 8 / max(.001, duration))
        if rate < floor:
            raise PipelineError(f'출력 비트레이트 {rate/1e6:.3f} Mbps가 설정 최소 {floor/1e6:.3f} Mbps보다 낮습니다. 결과를 완료로 처리하지 않았습니다.')
        self.log(f'출력 비트레이트 확인: {rate/1e6:.3f} Mbps (최소 {floor/1e6:.3f} 이상)')

    def _run_process(self, command: list[str]) -> None:
        self._check_cancelled()
        startupinfo = None
        if os.name == "nt":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        self.current_process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            startupinfo=startupinfo,
        )
        recent: list[str] = []
        assert self.current_process.stdout is not None
        for raw_line in self.current_process.stdout:
            line = raw_line.strip()
            if line:
                recent.append(line)
                recent = recent[-20:]
                if line.startswith("out_time=") and self.info is not None:
                    raw_time = line.split("=", 1)[1]
                    if raw_time != "N/A":
                        ratio = _parse_ffmpeg_time(raw_time) / max(0.001, self.info.duration)
                        self.progress(min(0.99, ratio), "노이즈 제거 및 인코딩")
                elif line.startswith("frame_gpu=") and self.info is not None:
                    frame = int(line.split("=", 1)[1])
                    self.progress(min(.99, frame / max(1, self.info.frame_count)), "NVIDIA 필터 처리")
                elif line.startswith(("CUDA cleanup", "CUDA filter")):
                    self.log(line)
            if self.cancel_event.is_set():
                self.cancel()
                break
        return_code = self.current_process.wait()
        self.current_process.stdout.close()
        self.current_process = None
        self._check_cancelled()
        if return_code != 0:
            raise PipelineError(
                f"노이즈 제거 프로그램 실행이 실패했습니다 (코드 {return_code}).\n" + "\n".join(recent[-20:])
            )

    def run(self) -> Path:
        self.validate()
        self.progress(0.0, "영상 정보 분석")
        self.info = probe_video(self.settings.input_path, self.ffprobe)
        output = Path(self.settings.output_path).resolve()
        partial = output.with_name(f"{output.stem}.partial{output.suffix}")
        if partial.exists():
            partial.unlink()
        self.log(
            f"입력: {self.info.width}x{self.info.height}, {self.info.fps:.3f}fps, "
            f"{format_duration(self.info.duration)}"
        )
        self.log("해상도와 FPS를 유지하며 형식만 변환합니다." if self.settings.strength == 'none'
                 else "해상도와 FPS를 유지하며 노이즈만 제거합니다.")
        if self.settings.filter_device == "cuda":
            mode_name = "암부" if self.settings.shadow_only else "발광부" if self.settings.glow_only else "통합"
            self.log(f"{mode_name} 필터: NVIDIA CUDA / 최종 인코딩 장치는 별도 설정입니다.")
            try:
                self._run_gpu(partial)
                if not partial.is_file() or partial.stat().st_size == 0:
                    raise PipelineError("GPU 통합 처리 결과가 생성되지 않았습니다.")
                self._verify_bitrate(partial)
                os.replace(partial, output)
            finally:
                if partial.exists():
                    partial.unlink()
            self.progress(1.0, "완료")
            self.log(f"완료: {output}")
            return output
        self.log(f"필터: {self._video_filter()}")
        command = [
            self.ffmpeg,
            "-hide_banner",
            "-y",
            "-i",
            self.settings.input_path,
            "-map",
            "[vl_out]" if self.settings.protect_line_width and self.settings.strength != "none" else "0:v:0",
            "-map",
            "0:a?",
        ]
        supported_subtitles = [
            stream for stream in self.info.subtitle_streams if stream.get("codec_name") in TEXT_SUBTITLE_CODECS
        ]
        for stream in supported_subtitles:
            command.extend(["-map", f"0:{stream['index']}"])
        if self.info.subtitle_streams and len(supported_subtitles) < len(self.info.subtitle_streams):
            self.log("주의: MP4와 호환되지 않는 이미지 자막은 제외했습니다.")
        if self.settings.protect_line_width and self.settings.strength != 'none':
            self.log(f'가는 선 보호: {self.settings.protect_line_width} px / 16비트 마스크·합성 CPU')
            command.extend(['-filter_complex', protect_video_lines(self.settings.protect_line_width, self._video_filter())])
        else:
            command.extend(["-vf", self._video_filter()])
        command.extend(['-c:a', 'pcm_s24le'] if self.settings.codec == 'prores422' else ["-c:a", "aac", "-b:a", "320k"])
        if supported_subtitles:
            command.extend(["-c:s", "mov_text"])
        command.extend(self._encoder_args())
        command.extend(
            [
                "-map_metadata",
                "0",
                "-map_chapters",
                "0",
                "-movflags",
                "+faststart",
                str(partial),
                "-progress",
                "pipe:1",
                "-nostats",
            ]
        )
        try:
            self._run_process(command)
            if not partial.is_file() or partial.stat().st_size == 0:
                raise PipelineError("노이즈 제거 결과 파일이 생성되지 않았습니다.")
            self._verify_bitrate(partial)
            os.replace(partial, output)
        finally:
            if partial.exists():
                partial.unlink()
        self.progress(1.0, "완료")
        self.log(f"완료: {output}")
        return output


    def _run_gpu(self, output: Path) -> None:
        assert self.info is not None
        metadata = json.loads(subprocess.check_output([
            self.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
            "stream=avg_frame_rate,r_frame_rate,color_transfer,color_primaries,color_space",
            "-of", "json", self.settings.input_path,
        ], creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0))['streams'][0]
        average = _rate_to_float(metadata.get('avg_frame_rate'))
        rate = _rate_to_float(metadata.get('r_frame_rate'))
        if abs(average-rate) > .01:
            raise PipelineError("NVIDIA 필터는 고정 FPS 영상용입니다. 가변 FPS는 CPU 필터를 사용하세요.")
        width, height, fps = self.info.width, self.info.height, self.info.fps
        decode = [self.ffmpeg, '-v', 'error', '-i', self.settings.input_path,
                  '-map', '0:v:0', '-fps_mode', 'passthrough', '-pix_fmt', 'rgb48le',
                  '-f', 'rawvideo', 'pipe:1']
        encode = [self.ffmpeg, '-v', 'error', '-y', '-f', 'rawvideo', '-pixel_format', 'rgb48le',
                  '-video_size', f'{width}x{height}', '-framerate', f'{fps:.8f}', '-i', 'pipe:0',
                  '-i', self.settings.input_path, '-map', '[vl_out]' if self.settings.protect_line_width else '0:v:0', '-map', '1:a?']
        subtitles = [s for s in self.info.subtitle_streams if s.get('codec_name') in TEXT_SUBTITLE_CODECS]
        for stream in subtitles:
            encode += ['-map', f"1:{stream['index']}"]
        if len(subtitles) < len(self.info.subtitle_streams):
            self.log("주의: MP4 비호환 이미지 자막은 제외됩니다.")
        if subtitles:
            encode += ['-c:s', 'mov_text']
        if self.settings.protect_line_width:
            encode += ['-filter_complex', protect_video_lines(self.settings.protect_line_width)]
        else:
            encode += ['-vf', 'scale=out_color_matrix=bt709:out_range=tv']
        encode += ['-c:a', 'pcm_s24le'] if self.settings.codec == 'prores422' else ['-c:a', 'aac', '-b:a', '320k']
        encode += self._encoder_args()
        encode += ['-map_metadata', '1', '-map_chapters', '1', '-colorspace', 'bt709',
                   '-color_primaries', metadata.get('color_primaries', 'bt709'),
                   '-color_trc', metadata.get('color_transfer', 'bt709'),
                   '-color_range', 'tv', '-movflags', '+faststart', str(output)]
        job = {'width': width, 'height': height, 'strength': self.settings.strength,
               'mode': 'shadow' if self.settings.shadow_only else 'glow' if self.settings.glow_only else 'combined',
               'keep': self.settings.original_keep, 'banding': self.settings.deband,
               'glow_color': self.settings.glow_color,
               'decode': decode, 'encode': encode}
        directory = USER_DATA_DIR / 'gpu_jobs'
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f'{uuid.uuid4().hex}.json'
        try:
            path.write_text(json.dumps(job), encoding='utf-8')
            self._run_process([str(USER_DATA_DIR / 'precision/Scripts/python.exe'),
                               str(RESOURCE_DIR / 'gpu_clean.py'), str(path)])
        finally:
            if path.exists():
                path.unlink()


class ImageUpscalePipeline:
    """Single-image and batch-folder upscaling pipeline."""

    def __init__(
        self,
        settings: ImageUpscaleSettings,
        log: Callable[[str], None] | None = None,
        progress: Callable[[float, str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        self.settings = settings
        self.log = log or (lambda _message: None)
        self.progress = progress or (lambda _value, _message: None)
        self.item_event = lambda source,target,state: None
        self.cancel_event = cancel_event or threading.Event()
        self.current_process: subprocess.Popen[str] | None = None
        self.ffmpeg = find_ffmpeg()
        self.ffprobe = find_ffprobe()
        self.realesrgan = find_realesrgan()
        self.work_root = USER_DATA_DIR / "image_work" / uuid.uuid4().hex

    def cancel(self) -> None:
        self.cancel_event.set()
        if self.current_process and self.current_process.poll() is None:
            try:
                self.current_process.terminate()
            except OSError:
                pass

    def _check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise PipelineCancelled("사용자가 이미지 작업을 중지했습니다.")

    def _run_process(self, command: list[str], cwd: Path | None = None) -> None:
        self._check_cancelled()
        startupinfo = None
        if os.name == "nt":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        self.current_process = subprocess.Popen(
            command,
            cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            startupinfo=startupinfo,
        )
        recent: list[str] = []
        assert self.current_process.stdout is not None
        for raw_line in self.current_process.stdout:
            line = raw_line.strip()
            if line:
                recent.append(line)
                recent = recent[-20:]
            if self.cancel_event.is_set():
                self.cancel()
                break
        return_code = self.current_process.wait()
        self.current_process.stdout.close()
        self.current_process = None
        self._check_cancelled()
        if return_code != 0:
            raise PipelineError(
                f"이미지 처리 프로그램 실행이 실패했습니다 (코드 {return_code}).\n" + "\n".join(recent[-20:])
            )

    def is_batch(self) -> bool:
        return bool(self.settings.input_paths) or Path(self.settings.input_path).is_dir()

    @staticmethod
    def _unique_targets(targets):
        seen, result = set(), []
        for target in targets:
            candidate, number = target, 2
            while str(candidate).casefold() in seen:
                candidate = target.with_name(f'{target.stem}_{number}{target.suffix}')
                number += 1
            seen.add(str(candidate).casefold()); result.append(candidate)
        return result

    def _collect_inputs(self) -> list[Path]:
        if self.settings.input_paths:
            inputs = list(dict.fromkeys(Path(p).resolve() for p in self.settings.input_paths))
            if any(not p.is_file() or p.suffix.lower() not in IMAGE_EXTENSIONS for p in inputs):
                raise PipelineError('선택 목록에는 지원하는 이미지 파일만 넣어주세요.')
            return inputs
        source = Path(self.settings.input_path)
        if source.is_file():
            return [source]
        if source.is_dir():
            return sorted(
                path
                for path in source.iterdir()
                if path.is_file()
                and path.suffix.lower() in IMAGE_EXTENSIONS
                and "_upscaled_" not in path.stem.lower()
            )
        return []

    def validate(self) -> list[Path]:
        inputs = self._collect_inputs()
        if not inputs:
            raise PipelineError("처리할 이미지 파일을 찾지 못했습니다.")
        if self.settings.scale not in ({1} if self.settings.backend in {"denoise", "prep"} else {2, 4}):
            raise PipelineError("확대 배율은 2배 또는 4배여야 합니다.")
        if self.settings.content_mode not in {"real", "anime"}:
            raise PipelineError("지원하지 않는 이미지 종류입니다.")
        if self.settings.output_format not in {"png", "jpg", "webp"}:
            raise PipelineError("출력 형식은 PNG, JPG 또는 WebP여야 합니다.")
        if not self.ffmpeg or not self.ffprobe:
            raise PipelineError("FFmpeg/ffprobe를 찾지 못했습니다.")
        if self.settings.backend == "ai" and not self.realesrgan:
            raise PipelineError("Real-ESRGAN AI 엔진이 없습니다. 먼저 'AI 엔진 설치'를 실행해 주세요.")
        output = Path(self.settings.output_path)
        if not self.is_batch():
            if inputs[0].resolve() == output.resolve():
                raise PipelineError("입력 이미지와 출력 이미지는 같을 수 없습니다.")
            output.parent.mkdir(parents=True, exist_ok=True)
        else:
            output.mkdir(parents=True, exist_ok=True)
        originals = {p.resolve() for p in inputs}
        if any(p.resolve() in originals for p in self._targets(inputs)):
            raise PipelineError('출력 파일이 입력 이미지를 덮어쓸 수 없습니다.')
        return inputs

    def _targets(self, inputs: list[Path]) -> list[Path]:
        source = Path(self.settings.input_path)
        if not self.is_batch():
            return [Path(self.settings.output_path)]
        output_dir = Path(self.settings.output_path)
        seen: dict[str, int] = {}
        targets: list[Path] = []
        suffix = ".jpg" if self.settings.output_format == "jpg" else f".{self.settings.output_format}"
        for image in inputs:
            key = image.stem.lower()
            seen[key] = seen.get(key, 0) + 1
            stem = image.stem if seen[key] == 1 else f"{image.stem}_{image.suffix.lstrip('.').lower()}"
            targets.append(output_dir / f"{stem}_upscaled_{self.settings.scale}x{suffix}")
        return self._unique_targets(targets)

    @staticmethod
    def _denoise_filter(level: str) -> str:
        return {
            "none": "",
            "low": "hqdn3d=1.5:1.5:6:6",
            "medium": "hqdn3d=3:3:8:8",
            "high": "hqdn3d=4.5:4.5:10:10",
        }.get(level, "")

    def _normalize(self, source: Path, target: Path, info: ImageInfo) -> None:
        filters: list[str] = []
        denoise = self._denoise_filter(self.settings.denoise)
        if self.settings.remove_alpha:
            command = [self.ffmpeg, '-hide_banner', '-y', '-i', str(source)]
            if info.has_alpha:
                # Composite in RGB so opaque colors avoid a YUV round trip.
                graph = (f'color=white:s={info.width}x{info.height},format=rgb24[bg];'
                         '[0:v]format=rgba[fg];[bg][fg]overlay=shortest=1:format=rgb,'
                         'format=rgb24')
                if denoise:
                    graph += ',' + denoise + ',format=rgb24'
                command += ['-filter_complex', graph]
                self.log('알파 제거: AI 처리 전에 흰 배경으로 합성합니다 (RGB PNG).')
            else:
                command += ['-vf', (denoise + ',' if denoise else '') + 'format=rgb24']
            command += ['-frames:v', '1', '-c:v', 'png', str(target)]
            self._run_process(command)
            return
        if info.has_alpha:
            filters.append("format=rgba")
            if denoise:
                self.log(f"알파 보존: {source.name}의 노이즈 제거를 생략합니다.")
        elif denoise:
            filters.append(denoise)
        command = [self.ffmpeg, "-hide_banner", "-y", "-i", str(source), "-frames:v", "1"]
        if filters:
            command.extend(["-vf", ",".join(filters)])
        command.extend(["-c:v", "png", str(target)])
        self._run_process(command)

    def _model_name(self) -> str:
        return "realesr-animevideov3" if self.settings.content_mode == "anime" else "realesrgan-x4plus"

    def _upscale(self, normalized: Path, stage: Path) -> Path:
        result = stage / "upscaled.png"
        if self.settings.backend == "lanczos":
            self._run_process(
                [
                    self.ffmpeg,
                    "-hide_banner",
                    "-y",
                    "-i",
                    str(normalized),
                    "-vf",
                    f"scale=iw*{self.settings.scale}:ih*{self.settings.scale}:flags=lanczos",
                    "-frames:v",
                    "1",
                    "-c:v",
                    "png",
                    str(result),
                ]
            )
            return result

        assert self.realesrgan
        safe_real_2x = self.settings.content_mode == "real" and self.settings.scale == 2
        ai_result = stage / "ai_native.png"
        ai_scale = 4 if safe_real_2x else self.settings.scale
        command = [
            self.realesrgan,
            "-i",
            str(normalized),
            "-o",
            str(ai_result),
            "-n",
            self._model_name(),
            "-s",
            str(ai_scale),
            "-g",
            "0",
            "-j",
            "1:2:2",
            "-f",
            "png",
        ]
        if self.settings.tile_size > 0:
            command.extend(["-t", str(self.settings.tile_size)])
        self._run_process(command, cwd=Path(self.realesrgan).parent)
        if safe_real_2x:
            self._run_process(
                [
                    self.ffmpeg,
                    "-hide_banner",
                    "-y",
                    "-i",
                    str(ai_result),
                    "-vf",
                    "scale=iw/2:ih/2:flags=lanczos",
                    "-frames:v",
                    "1",
                    "-c:v",
                    "png",
                    str(result),
                ]
            )
        else:
            shutil.copy2(ai_result, result)
        return result

    def _preserve_details(self, source: Path, upscaled: Path, stage: Path, info: ImageInfo) -> Path:
        weight = self.settings.detail_preserve / 100
        result = stage / "detail_preserved.png"
        width, height = info.width * self.settings.scale, info.height * self.settings.scale
        self.log(f"원본 보존: AI {100-self.settings.detail_preserve}% + 원본 {self.settings.detail_preserve}%")
        if self.settings.remove_alpha:
            self._run_process([
                self.ffmpeg, '-hide_banner', '-y', '-i', str(upscaled), '-i', str(source),
                '-filter_complex', f'[0:v]format=gbrp[ai];'
                f'[1:v]scale={width}:{height}:flags=lanczos,format=gbrp[orig];'
                f"[ai][orig]blend=all_expr='A*{1-weight:.4f}+B*{weight:.4f}',format=rgb24[out]",
                '-map', '[out]', '-frames:v', '1', '-c:v', 'png', str(result),
            ])
            return result
        self._run_process([
            self.ffmpeg, "-hide_banner", "-y", "-i", str(upscaled), "-i", str(source),
            "-filter_complex",
            f"[0:v]format=gbrap[ai];"
            f"[1:v]scale={width}:{height}:flags=lanczos,format=gbrap[orig];"
            f"[ai][orig]blend=all_expr='A*{1-weight:.4f}+B*{weight:.4f}':c3_expr=B,format=rgba[out]",
            "-map", "[out]", "-frames:v", "1", "-c:v", "png", str(result),
        ])
        return result

    def _write_output(self, source: Path, target: Path, info: ImageInfo) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        quality = max(1, min(100, int(self.settings.quality)))
        if self.settings.output_format == "png":
            shutil.copy2(source, target)
            return
        if self.settings.output_format == "webp":
            self._run_process(
                [
                    self.ffmpeg,
                    "-hide_banner",
                    "-y",
                    "-i",
                    str(source),
                    "-frames:v",
                    "1",
                    "-c:v",
                    "libwebp",
                    "-quality",
                    str(quality),
                    "-compression_level",
                    "6",
                    str(target),
                ]
            )
            return

        jpeg_q = max(2, min(31, round(2 + (100 - quality) * 0.29)))
        if info.has_alpha:
            width = info.width * self.settings.scale
            height = info.height * self.settings.scale
            command = [
                self.ffmpeg,
                "-hide_banner",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"color=c=white:s={width}x{height}",
                "-i",
                str(source),
                "-filter_complex",
                "[0:v][1:v]overlay=shortest=1,format=yuvj420p",
                "-frames:v",
                "1",
                "-q:v",
                str(jpeg_q),
                str(target),
            ]
        else:
            command = [
                self.ffmpeg,
                "-hide_banner",
                "-y",
                "-i",
                str(source),
                "-frames:v",
                "1",
                "-q:v",
                str(jpeg_q),
                str(target),
            ]
        self._run_process(command)

    def run(self) -> list[Path]:
        inputs = self.validate()
        targets = self._targets(inputs)
        self.work_root.mkdir(parents=True, exist_ok=True)
        completed: list[Path] = []
        skipped = 0
        active = None
        try:
            for index, (source, target) in enumerate(zip(inputs, targets), start=1):
                self._check_cancelled()
                active = (source,target)
                if target.exists() and not self.settings.overwrite:
                    self.item_event(source,target,'건너뜀'); active = None
                    skipped += 1
                    self.log(f"건너뜀 (이미 존재): {target.name}")
                    self.progress(index / len(inputs), f"이미지 {index}/{len(inputs)}")
                    continue
                self.item_event(source,target,'처리 중')
                stage = self.work_root / f"{index:06d}"
                stage.mkdir(parents=True, exist_ok=True)
                info = probe_image(str(source), self.ffprobe)
                self.log(
                    f"{index}/{len(inputs)} {source.name}: {info.width}x{info.height} → "
                    f"{info.width * self.settings.scale}x{info.height * self.settings.scale}"
                )
                normalized = stage / "input.png"
                self._normalize(source, normalized, info)
                if self.settings.remove_alpha:
                    info = replace(info, has_alpha=False, pixel_format='rgb24')
                upscaled = self._upscale(normalized, stage)
                if not 0 <= self.settings.detail_preserve <= 100:
                    raise PipelineError("원본 보존 비율은 0~100이어야 합니다.")
                if self.settings.detail_preserve and self.settings.backend == "ai":
                    reference = normalized if self.settings.remove_alpha else source
                    upscaled = self._preserve_details(reference, upscaled, stage, info)
                self._write_output(upscaled, target, info)
                if not target.is_file() or target.stat().st_size == 0:
                    raise PipelineError(f"결과 이미지가 생성되지 않았습니다: {target}")
                completed.append(target)
                self.item_event(source,target,'완료'); active = None
                self.progress(index / len(inputs), f"이미지 {index}/{len(inputs)}")
                shutil.rmtree(stage, ignore_errors=True)
            self.log(f"이미지 처리 완료: 생성 {len(completed):,}개, 건너뜀 {skipped:,}개")
            return completed
        except PipelineCancelled:
            if active: self.item_event(*active,'중지')
            raise
        except Exception:
            if active: self.item_event(*active,'오류')
            raise
        finally:
            shutil.rmtree(self.work_root, ignore_errors=True)


class ImageDenoisePipeline(ImageUpscalePipeline):
    """Spatial denoising at original resolution; preserve alpha separately."""

    def validate(self) -> list[Path]:
        if self.settings.backend != "denoise" or self.settings.scale != 1:
            raise PipelineError("이미지 노이즈 제거는 원본 해상도 모드로 실행해야 합니다.")
        if self.settings.denoise not in {"low", "medium", "high"}:
            raise PipelineError("노이즈 제거 강도를 선택하세요.")
        if self.settings.denoise_device not in {"cpu", "nvidia"}:
            raise PipelineError("지원하지 않는 이미지 노이즈 제거 장치입니다.")
        if not 0 <= self.settings.detail_preserve <= 100:
            raise PipelineError("원본 유지 비율은 0~100이어야 합니다.")
        try:
            validate_regions(self.settings.saturation_regions, SATURATION_REGIONS, '채도 영역')
            validate_regions(self.settings.brightness_regions, BRIGHTNESS_REGIONS, '밝기 영역')
        except ValueError as exc:
            raise PipelineError(str(exc)) from exc
        width = self.settings.protect_line_width
        if not isinstance(width, int) or isinstance(width, bool) or not 0 <= width <= 8:
            raise PipelineError('가는 선 보호 굵기는 0(끔)~8 px 정수여야 합니다.')
        return super().validate()

    def _collect_inputs(self) -> list[Path]:
        if self.settings.input_paths:
            return super()._collect_inputs()
        source = Path(self.settings.input_path)
        if source.is_file():
            return [source]
        if source.is_dir():
            return sorted(p for p in source.iterdir() if p.is_file()
                          and p.suffix.lower() in IMAGE_EXTENSIONS and not p.stem.lower().endswith("_clean"))
        return []

    def _targets(self, inputs: list[Path]) -> list[Path]:
        if not self.is_batch():
            return [Path(self.settings.output_path)]
        # Include original extension to avoid collisions between a.jpg/a.png.
        return self._unique_targets([Path(self.settings.output_path) / f"{p.stem}_{p.suffix[1:].lower()}_clean.{self.settings.output_format}"
                for p in inputs])

    def _normalize(self, source: Path, target: Path, info: ImageInfo) -> None:
        strength = {"low": 1.5, "medium": 3.0, "high": 5.0}[self.settings.denoise]
        denoise = f"nlmeans=s={strength}:p=7:r=15"
        command = [self.ffmpeg, "-hide_banner", "-y"]
        if self.settings.denoise_device == "nvidia":
            command.extend(["-init_hw_device", "vulkan=gpu:NVIDIA", "-filter_hw_device", "gpu"])
            denoise = f"hwupload,nlmeans_vulkan=s={strength}:p=7:r=15,hwdownload,format=rgba"
            self.log("이미지 노이즈 제거: NVIDIA GPU (Vulkan)")
        else:
            denoise = "format=rgb24," + denoise
            self.log("이미지 노이즈 제거: CPU")
        command.extend(["-i", str(source)])
        weight = self.settings.detail_preserve / 100
        graph = (f"[0:v]format=rgba,split=3[c][orig][a];[c]{denoise},format=rgb24[clean];"
                 f"[orig]format=rgb24[original];[clean][original]blend=all_expr='A*{1-weight:.4f}+B*{weight:.4f}'[rgb];"
                 "[a]alphaextract[alpha];[rgb][alpha]alphamerge[out]")
        saturation = validate_regions(self.settings.saturation_regions, SATURATION_REGIONS, '채도 영역')
        brightness = validate_regions(self.settings.brightness_regions, BRIGHTNESS_REGIONS, '밝기 영역')
        if saturation != SATURATION_REGIONS or brightness != BRIGHTNESS_REGIONS or self.settings.protect_line_width:
            graph = region_graph(denoise, saturation, brightness, self.settings.detail_preserve,
                                 self.settings.protect_line_width)
            self.log(f'노이즈 적용 영역: 채도 {", ".join(saturation)} AND 밝기 {", ".join(brightness)}')
            self.log('선택 밖 원본 유지 / 경계 ±5% 부드럽게 / 영역 계산·합성 CPU')
            if self.settings.protect_line_width:
                self.log(f'가는 선 보호: 원본 {self.settings.protect_line_width} px 기준 / 8방향 선 후보 검사 CPU')
        command.extend(["-filter_complex", graph, "-map", "[out]"])
        self.log(f"원본 유지: {self.settings.detail_preserve}%")
        command.extend(["-frames:v", "1", "-c:v", "png", str(target)])
        self._run_process(command)

    def _upscale(self, normalized: Path, stage: Path) -> Path:
        return normalized


class ImagePreparationPipeline(ImageUpscalePipeline):
    """Deterministic SDR/sRGB shadow lift for generation reference preparation.

    This is a controllable tone treatment, not a Seedance-specific noise cure.
    All images in one job use the same LUT to avoid per-frame exposure drift.
    """
    AMOUNTS = {'light': .045, 'balanced': .08, 'strong': .14}

    def adjustments(self):
        return self.settings.prep_adjustments or ImageAdjustments(
            shadow_lift=self.AMOUNTS[self.settings.prep_strength]*100,
            saturation=self.settings.prep_saturation*100)

    def validate(self) -> list[Path]:
        if self.settings.backend != 'prep' or self.settings.scale != 1:
            raise PipelineError('생성용 이미지 보정은 원본 해상도로 실행해야 합니다.')
        if self.settings.prep_strength not in self.AMOUNTS:
            raise PipelineError('지원하지 않는 생성용 보정 강도입니다.')
        try:self.adjustments().validate()
        except ValueError as exc:raise PipelineError(str(exc)) from exc
        return super().validate()

    def _collect_inputs(self) -> list[Path]:
        if self.settings.input_paths:
            return super()._collect_inputs()
        source = Path(self.settings.input_path)
        if source.is_file():
            return [source]
        if source.is_dir():
            return sorted(p for p in source.iterdir() if p.is_file() and
                          p.suffix.lower() in IMAGE_EXTENSIONS and '_seedprep_' not in p.stem.lower())
        return []

    def _targets(self, inputs: list[Path]) -> list[Path]:
        if not self.is_batch():
            return [Path(self.settings.output_path)]
        return self._unique_targets([Path(self.settings.output_path) /
                f'{p.stem}_{p.suffix[1:].lower()}_seedprep_{self.settings.prep_strength}.{self.settings.output_format}'
                for p in inputs])

    @staticmethod
    def correct_rgb(r: float, g: float, b: float, amount: float, saturation: float) -> tuple[float, float, float]:
        # RGB signal-domain treatment (not exposure in linear light). A common
        # offset lifts dark regions without independently bending RGB channels.
        return transform(ImageAdjustments(shadow_lift=amount*100,saturation=saturation*100))(r,g,b)

    def _lut(self) -> Path:
        path = self.work_root/'prep.cube'
        if path.exists():
            return path
        size = 33
        lines = ['TITLE "Generation reference shadow preparation"', f'LUT_3D_SIZE {size}',
                 'DOMAIN_MIN 0 0 0', 'DOMAIN_MAX 1 1 1']
        correct=transform(self.adjustments())
        for b in range(size):
            for g in range(size):
                for r in range(size):
                    value = correct(r/(size-1),g/(size-1),b/(size-1))
                    lines.append(' '.join(f'{v:.8f}' for v in value))
        path.write_text('\n'.join(lines), encoding='ascii')
        return path

    def check_source_color(self,source:Path):
        metadata = subprocess.check_output([
            self.ffprobe, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
            'stream=color_transfer,color_primaries', '-of', 'json', str(source),
        ], creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0).decode()
        if any(v in metadata for v in ('smpte2084', 'arib-std-b67', 'bt2020')):
            raise PipelineError('생성용 보정은 SDR/sRGB 이미지용입니다. HDR/광색역은 먼저 sRGB로 변환하세요.')

    def _normalize(self, source: Path, target: Path, info: ImageInfo) -> None:
        self.check_source_color(source)
        self._lut()
        command = [self.ffmpeg, '-hide_banner', '-y', '-i', str(source.resolve())]
        if info.has_alpha:
            graph = ('[0:v]format=rgba64le,split[c][a];[c]format=rgb48le,'
                     'lut3d=file=prep.cube:interp=tetrahedral,format=gbrp16le[rgb];'
                     '[a]alphaextract,format=gray16le[alpha];'
                     '[rgb][alpha]mergeplanes=0x00010210:format=gbrap16le,format=rgba64le[out]')
            command += ['-filter_complex', graph, '-map', '[out]']
        else:
            command += ['-vf', 'format=rgb48le,lut3d=file=prep.cube:interp=tetrahedral']
        command += ['-frames:v','1','-c:v','png','-color_trc','iec61966-2-1',
                    '-color_primaries','bt709',str(target.resolve())]
        self.log(f'생성용 보정: {self.adjustments()} / 원본 크기 유지')
        self._run_process(command, cwd=self.work_root)

    def _upscale(self, normalized: Path, stage: Path) -> Path:
        return normalized

    def _write_output(self, source: Path, target: Path, info: ImageInfo) -> None:
        if self.settings.output_format == 'png' and not self.settings.prep_png16:
            self._run_process([self.ffmpeg,'-hide_banner','-y','-i',str(source),'-vf',
                'format=rgba' if info.has_alpha else 'format=rgb24','-frames:v','1','-c:v','png',
                '-color_trc','iec61966-2-1','-color_primaries','bt709',str(target)])
        else:
            super()._write_output(source,target,info)

    def make_preview(self, original: Path, corrected: Path, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        graph = ("[0:v]scale=640:640:force_original_aspect_ratio=decrease,setsar=1,format=rgb24[a];"
                 "[1:v]scale=640:640:force_original_aspect_ratio=decrease,setsar=1,format=rgb24[b];"
                 "[a][b]hstack=2[out]")
        self._run_process([self.ffmpeg,'-hide_banner','-y','-i',str(original),'-i',str(corrected),
                           '-filter_complex',graph,'-map','[out]','-frames:v','1',str(target)])


def engine_status() -> dict[str, str]:
    return {
        "ffmpeg": find_ffmpeg(),
        "ffprobe": find_ffprobe(),
        "realesrgan": find_realesrgan(),
        "rife": find_rife(),
        "gpu": detect_nvidia_gpu(),
        "nvenc": "ready" if nvenc_available() else "unavailable",
    }
