# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from tkinter import (
    BOTH,
    END,
    LEFT,
    RIGHT,
    X,
    BooleanVar,
    Button,
    Checkbutton,
    DoubleVar,
    Entry,
    Frame,
    Label,
    LabelFrame,
    OptionMenu,
    StringVar,
    Tk,
    ttk,
)
from tkinter import filedialog, messagebox, scrolledtext
from image_adjustments import CONTROLS,ImageAdjustments
from preparation_presets import PreparationPresets
from windows_file_drop import WindowsFileDrop
from processing_lock import processing_lock

from video_upscaler_core import (
    APP_DIR,
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    ImageUpscalePipeline,
    ImageDenoisePipeline,
    ImagePreparationPipeline,
    ImageUpscaleSettings,
    PipelineCancelled,
    PipelineError,
    RESOURCE_DIR,
    USER_DATA_DIR,
    UpscaleSettings,
    VideoDenoisePipeline,
    VideoDenoiseSettings,
    VideoUpscalePipeline,
    engine_status,
    format_duration,
    probe_image,
    probe_video,
)


SCALES = {"2배": 2, "4배": 4}
DETAIL_PRESERVE = {"사용 안 함 (AI 100%)": 0, "원본 30% (권장 시작값)": 30, "원본 50%": 50, "원본 70% (형태 우선)": 70}
CONTENT_MODES = {"실사 / 범용": "real", "애니메이션 / 일러스트": "anime"}
DENOISE_MODES = {"사용 안 함": "none", "약하게": "low", "보통": "medium", "강하게": "high"}
BACKENDS = {"AI (Real-ESRGAN)": "ai", "일반 고품질 (Lanczos)": "lanczos"}
VIDEO_BACKENDS = {**BACKENDS, "고정밀 AI (16비트 SDR)": "precision",
                  "고정밀 AI 고속 (NVIDIA FP16)": "precision_fp16",
                  "고정밀 AI 스트리밍 고속 (PNG 없음)": "precision_stream"}
PRECISION_DEVICES = {"자동 (NVIDIA 우선)": "auto", "NVIDIA GPU (CUDA)": "cuda", "CPU": "cpu"}
ORIGINAL_KEEP = {"사용 안 함": 0, "원본 30%": 30, "원본 50%": 50, "원본 70% (형태 우선)": 70}
IMAGE_DENOISE_DEVICES = {"NVIDIA GPU (Vulkan)": "nvidia", "CPU": "cpu"}
SATURATION_LABELS = {'고채도': 'high', '중채도': 'medium', '저채도': 'low'}
BRIGHTNESS_LABELS = {'밝음': 'bright', '중간': 'medium', '어두움': 'dark'}
LINE_WIDTH_OPTIONS = {'사용 안 함': 0, **{f'{width} px': width for width in range(1,9)}}
CLEAN_FILTER_DEVICES = {"CPU (기존 방식)": "cpu", "NVIDIA GPU (CUDA)": "cuda"}
GLOW_COLORS = {"청색·시안 (기존)": "blue", "적색·주황": "red", "황색·금색": "yellow",
               "보라·자홍": "magenta", "흰색·전체 (밝기 기준)": "all"}
PREP_STRENGTHS = {"약하게 (분위기 우선)": "light", "보통 (비교 시작값)": "balanced", "강하게 (암부 더 올림)": "strong"}
PREP_FORMATS = {"PNG 8비트 (생성 입력용)": ('png', False), "PNG 16비트 (보관용)": ('png', True),
                "JPG": ('jpg', False), "WebP": ('webp', False)}
OUTPUT_FORMATS = {
    "MOV Apple ProRes 422 LT (편집용)": ("prores422", ".mov"),
    "MP4 H.265 10비트": ("h265_10", ".mp4"),
    "MKV H.265 10비트": ("h265_10", ".mkv"),
    "MP4 H.264 (호환성 우선)": ("h264", ".mp4"),
    "MP4 H.265 (용량 절약)": ("h265", ".mp4"),
    "MKV H.265 (모든 트랙 보존)": ("h265", ".mkv"),
}
QUALITY_MODES = {"고화질 / 큰 용량": "high", "균형": "balanced", "작은 용량": "small"}
IMAGE_OUTPUT_FORMATS = {"PNG (투명도/무손실)": "png", "JPG (작은 용량)": "jpg", "WebP": "webp"}
IMAGE_RGB_PNG = 'PNG (알파 없음/무손실)'
IMAGE_UPSCALE_FORMATS = {IMAGE_RGB_PNG: 'png', **IMAGE_OUTPUT_FORMATS}
IMAGE_QUALITY = {"최고 품질": 96, "고품질": 92, "균형": 85, "작은 용량": 75}
CLEAN_STRENGTHS = {
    "처리 안 함 (형식 변환만)": "none",
    "약하게 (디테일 우선)": "light",
    "균형 (클린 영상 권장)": "balanced",
    "강하게 (심한 노이즈)": "strong",
}
CLEAN_CODECS = {"H.265 10비트 (권장)": "h265", "H.264 (호환성 우선)": "h264", "MOV Apple ProRes 422 LT": "prores422"}


class VideoUpscalerApp:
    def __init__(self, root: Tk) -> None:
        self.root = root
        self.root.title("AI 영상 클린·업스케일러")
        self.root.geometry("980x820")
        self.root.minsize(860, 740)

        self.input_path = StringVar()
        self.output_path = StringVar()
        self.scale = StringVar(value="2배")
        self.content_mode = StringVar(value="애니메이션 / 일러스트")
        self.denoise = StringVar(value="사용 안 함")
        self.backend = StringVar(value="AI (Real-ESRGAN)")
        self.output_format = StringVar(value="MOV Apple ProRes 422 LT (편집용)")
        self.quality = StringVar(value="고화질 / 큰 용량")
        self.upscale_preserve_bitrate = BooleanVar(value=False)
        self.upscale_minimum_mbps = StringVar(value="0")
        self.interpolation = BooleanVar(value=False)
        self.hardware_encode = BooleanVar(value=True)
        self.keep_cache = BooleanVar(value=False)
        self.detail_preserve = StringVar(value="원본 70% (형태 우선)")
        self.precision_device = StringVar(value="자동 (NVIDIA 우선)")
        self.status_text = StringVar(value="준비")
        self.progress_value = DoubleVar(value=0.0)
        self.time_text = StringVar(value="작업을 시작하면 경과 시간과 완료 시간을 표시합니다.")
        self._clock_started: float | None = None
        self._clock_progress = 0.0
        self._clock_last_tick = -1
        self.engine_text = StringVar()
        self.video_info_text = StringVar(value="영상을 선택하면 해상도와 예상 출력 정보를 표시합니다.")

        self.image_input_path = StringVar()
        self.image_output_path = StringVar()
        self.image_input_kind = StringVar(value="file")
        self.image_scale = StringVar(value="2배")
        self.image_content_mode = StringVar(value="애니메이션 / 일러스트")
        self.image_denoise = StringVar(value="사용 안 함")
        self.image_backend = StringVar(value="AI (Real-ESRGAN)")
        self.image_output_format = StringVar(value=IMAGE_RGB_PNG)
        self.image_quality = StringVar(value="고품질")
        self.image_detail_preserve = StringVar(value="원본 70% (형태 우선)")
        self.image_overwrite = BooleanVar(value=False)
        self.image_info_text = StringVar(value="이미지 파일 또는 폴더를 선택하세요.")
        self.denoise_image_input = StringVar()
        self.denoise_image_output = StringVar()
        self.denoise_image_strength = StringVar(value="강하게")
        self.denoise_image_format = StringVar(value="PNG (투명도/무손실)")
        self.denoise_image_quality = StringVar(value="최고 품질")
        self.denoise_image_device = StringVar(value="NVIDIA GPU (Vulkan)")
        self.denoise_image_original = StringVar(value="사용 안 함")
        self.denoise_image_saturation = {value: BooleanVar(value=True) for value in SATURATION_LABELS.values()}
        self.denoise_image_brightness = {value: BooleanVar(value=True) for value in BRIGHTNESS_LABELS.values()}
        self.denoise_image_line_width = StringVar(value='2 px')
        self.denoise_image_overwrite = BooleanVar(value=False)
        self.denoise_image_format.trace_add("write", lambda *_: self._default_denoise_image_output())
        self.prep_input = StringVar()
        self.prep_output = StringVar()
        self.prep_strength = StringVar(value='보통 (비교 시작값)')
        self.prep_values={key:StringVar(value=str(default)) for key,_,_,_,default,_ in CONTROLS}
        self.prep_saturation = self.prep_values['saturation']
        self.prep_editor=None
        self.prep_preset_store=PreparationPresets(USER_DATA_DIR/'preparation_presets.json')
        self.prep_preset_name=StringVar(value='새 보정 프리셋')
        self.prep_preset_status=StringVar(value='이름 입력 후 저장 · 다른 이미지에도 같은 보정값 적용')
        self.prep_preset_boxes=[]
        self.prep_strength.trace_add('write',lambda *_:self.prep_values['shadow_lift'].set(
            str(ImagePreparationPipeline.AMOUNTS[PREP_STRENGTHS[self.prep_strength.get()]]*100)))
        self.prep_format = StringVar(value='PNG 8비트 (생성 입력용)')
        self.prep_overwrite = BooleanVar(value=False)
        self.compare_original = StringVar()
        self.compare_result = StringVar()
        self.compare_job = StringVar(value='영상 업스케일')
        self.compare_engine = StringVar(value='고정밀 GPU (정밀도 선택)')
        self.comparison_windows = []

        self.clean_input_path = StringVar()
        self.clean_output_path = StringVar()
        self.clean_line_width = StringVar(value='2 px')
        self.clean_strength = StringVar(value="균형 (클린 영상 권장)")
        self.clean_deband = BooleanVar(value=False)
        self.clean_codec = StringVar(value="MOV Apple ProRes 422 LT")
        self.clean_quality = StringVar(value="고화질 / 큰 용량")
        self.clean_preserve_bitrate = BooleanVar(value=False)
        self.clean_minimum_mbps = StringVar(value="0")
        self.clean_original = StringVar(value="사용 안 함")
        self.clean_shadow_only = BooleanVar(value=False)
        self.clean_glow_only = BooleanVar(value=False)
        self.clean_glow_color = StringVar(value="청색·시안 (기존)")
        self.clean_combined = BooleanVar(value=False)
        self.clean_filter_device = StringVar(value="CPU (기존 방식)")
        self.clean_hardware_encode = BooleanVar(value=True)
        self.clean_info_text = StringVar(value="영상을 선택하면 원본 해상도와 FPS를 표시합니다.")

        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.worker: threading.Thread | None = None
        self.pipeline: VideoUpscalePipeline | ImageUpscalePipeline | VideoDenoisePipeline | None = None
        self.cancel_event = threading.Event()
        self.install_process: subprocess.Popen[str] | None = None

        self.image_selections = {key: () for key in ('image', 'denoise', 'prep')}
        self.image_selection_counts = {key: StringVar(value='파일 선택: Ctrl/Shift 다중 선택 · 여러 이미지 드래그 가능') for key in self.image_selections}
        for key, variable in (('image', self.image_input_path), ('denoise', self.denoise_image_input), ('prep', self.prep_input)):
            variable.trace_add('write', lambda *_, key=key: self._clear_image_selection(key))
        self._build_ui()
        self._sync_bitrate_controls()
        self.notebook.bind("<<NotebookTabChanged>>", lambda _event: self.root.after_idle(self._fit_layout))
        self.root.after_idle(self._fit_layout)
        self.scale.trace_add("write", self._refresh_output_hint)
        self.output_format.trace_add("write", self._on_output_format_change)
        self.backend.trace_add("write", self._on_backend_change)
        self.clean_codec.trace_add("write", self._on_clean_format_change)
        self.clean_strength.trace_add("write", self._on_clean_strength_change)
        self.prep_format.trace_add('write', lambda *_: self._default_preparation_output())
        self.image_scale.trace_add("write", self._refresh_image_output_hint)
        self.image_output_format.trace_add("write", self._refresh_image_output_hint)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(100, self._drain_events)
        self._refresh_engine_status()
        self.file_drop=WindowsFileDrop(self.root,self._handle_file_drop)
        if self.file_drop.error:self._append_log('파일 드래그 등록 실패: '+self.file_drop.error)

    def _open_manual(self) -> None:
        # Prefer the portable folder's manual so it can be updated independently.
        candidates = [base / 'docs' / 'USER_MANUAL_KO.pdf' for base in (APP_DIR, RESOURCE_DIR)]
        manual = next((path for path in candidates if path.is_file()), None)
        if manual is None:
            messagebox.showerror('사용 매뉴얼', '매뉴얼 PDF를 찾을 수 없습니다.\n프로그램 폴더의 docs에 USER_MANUAL_KO.pdf를 넣어 주세요.', parent=self.root)
            return
        try:
            os.startfile(str(manual))
        except OSError as exc:
            messagebox.showerror('사용 매뉴얼', f'PDF를 열 수 없습니다. PDF 뷰어 연결을 확인해 주세요.\n\n{exc}', parent=self.root)

    def _build_ui(self) -> None:
        outer = Frame(self.root, padx=14, pady=12)
        outer.pack(fill=BOTH, expand=True)

        title_row = Frame(outer)
        title_row.pack(fill=X)
        Label(title_row, text="AI 영상 클린·업스케일러", font=("Malgun Gothic", 17, "bold")).pack(side=LEFT)
        Button(title_row, text="AI 엔진 설치", command=self._install_engines, width=14).pack(side=RIGHT)
        Button(title_row, text="고정밀 엔진 설치", command=lambda: self._install_engines(True), width=16).pack(side=RIGHT)
        self.manual_button = Button(title_row, text="사용 매뉴얼", command=self._open_manual, width=12)
        self.manual_button.pack(side=RIGHT, padx=(0, 6))
        Label(outer, textvariable=self.engine_text, anchor="w", fg="#555555").pack(fill=X, pady=(2, 10))
        Label(outer,text='탐색기 파일/폴더를 이 창에 끌어놓으면 현재 탭에 입력됩니다. 비교 탭은 A/B 파일 2개도 지원합니다.',
              anchor='w',fg='#2f5d80').pack(fill=X,pady=(0,5))

        self.notebook = ttk.Notebook(outer)
        self.notebook.pack(fill=X)
        self.video_tab = Frame(self.notebook, padx=10, pady=10)
        self.image_tab = Frame(self.notebook, padx=10, pady=10)
        self.clean_tab = Frame(self.notebook, padx=10, pady=10)
        self.notebook.add(self.video_tab, text="영상 업스케일")
        self.notebook.add(self.image_tab, text="이미지 업스케일")
        self.notebook.add(self.clean_tab, text="영상 노이즈 제거")
        self.denoise_image_tab = Frame(self.notebook, padx=10, pady=10)
        self.notebook.add(self.denoise_image_tab, text="이미지 노이즈 제거")
        self.prep_tab = Frame(self.notebook, padx=10, pady=10)
        self.notebook.add(self.prep_tab, text='생성용 이미지 보정')
        self.compare_tab = Frame(self.notebook, padx=10, pady=10)
        self.notebook.add(self.compare_tab, text='원본·결과 비교')

        self._build_video_tab()
        self._build_image_tab()
        self._build_clean_tab()
        self._build_denoise_image_tab()
        self._build_preparation_tab()
        self._build_comparison_tab()

        progress_box = LabelFrame(outer, text="진행 상태", padx=10, pady=8)
        progress_box.pack(fill=X, pady=(10, 0))
        Label(progress_box, textvariable=self.status_text, anchor="w").pack(fill=X)
        ttk.Progressbar(progress_box, variable=self.progress_value, maximum=100).pack(fill=X, pady=(6, 2))
        Label(progress_box, textvariable=self.time_text, anchor="w", fg="#2f5d80").pack(fill=X)

        action_row = Frame(outer)
        action_row.pack(fill=X, pady=(10, 8))
        self.open_output_button = Button(action_row, text="출력 폴더 열기", command=self._open_output_folder, width=15)
        self.open_output_button.pack(side=LEFT)
        self.stop_button = Button(action_row, text="중지", command=self._stop, width=12, state="disabled")
        self.stop_button.pack(side=RIGHT, padx=(8, 0))
        self.run_button = Button(action_row, text="처리 시작", command=self._start, width=17, height=2)
        self.run_button.pack(side=RIGHT)

        self.log = scrolledtext.ScrolledText(outer, height=12, wrap="word", font=("Consolas", 9))
        self.log.pack(fill=BOTH, expand=True)
        self._append_log("영상·이미지 업스케일 또는 영상 노이즈 제거 탭에서 작업을 선택하세요.\n")
        self._append_log("이미지 폴더 모드는 이미 존재하는 결과를 건너뛰어 중단 후 이어서 처리할 수 있습니다.\n")

    def _fit_layout(self) -> None:
        # Notebook otherwise reserves the tallest tab even on the video tab,
        # which can push timing/actions below the bottom of the initial window.
        self.root.update_idletasks()
        selected = self.notebook.select()
        if not selected:
            return
        active = self.notebook.nametowidget(selected)
        self.notebook.configure(height=active.winfo_reqheight())
        self.root.update_idletasks()
        height = min(max(self.root.winfo_height(), self.root.winfo_reqheight()),
                     self.root.winfo_screenheight()-100)
        self.root.geometry(f"{max(860, self.root.winfo_width())}x{height}")

    def _build_video_tab(self) -> None:
        files = LabelFrame(self.video_tab, text="영상 파일", padx=10, pady=8)
        files.pack(fill=X)
        self._file_row(files, "입력 영상", self.input_path, self._choose_input)
        self._file_row(files, "출력 영상", self.output_path, self._choose_output)
        Label(files, textvariable=self.video_info_text, anchor="w", justify=LEFT, fg="#2f5d80").pack(fill=X, pady=(3, 0))

        options = LabelFrame(self.video_tab, text="영상 화질 설정", padx=10, pady=8)
        options.pack(fill=X, pady=(10, 0))
        row1 = Frame(options)
        row1.pack(fill=X, pady=3)
        self._option(row1, "확대", self.scale, list(SCALES))
        self._option(row1, "영상 종류", self.content_mode, list(CONTENT_MODES))
        self._option(row1, "노이즈 제거", self.denoise, list(DENOISE_MODES))
        row2 = Frame(options)
        row2.pack(fill=X, pady=3)
        self._option(row2, "처리 방식", self.backend, list(VIDEO_BACKENDS))
        self._option(row2, "출력 형식", self.output_format, list(OUTPUT_FORMATS), menu_width=25)
        self._option(row2, "압축 품질", self.quality, list(QUALITY_MODES))
        Label(options, text="ProRes 422 LT: 10비트 4:2:2 · CPU 인코딩 · 압축 품질 적용 · 가는 선·암부는 고화질 권장", fg="#666666", anchor="w").pack(fill=X)
        bitrate_row = Frame(options)
        bitrate_row.pack(fill=X, pady=4)
        self.upscale_bitrate_check = Checkbutton(bitrate_row, text="원본 영상 비트레이트 이상 유지 (CBR)", variable=self.upscale_preserve_bitrate)
        self.upscale_bitrate_check.pack(side=LEFT)
        Label(bitrate_row, text="최소 Mbps (0=원본)").pack(side=LEFT, padx=(12, 4))
        self.upscale_bitrate_entry = Entry(bitrate_row, textvariable=self.upscale_minimum_mbps, width=7)
        self.upscale_bitrate_entry.pack(side=LEFT)
        Label(options, text="ProRes 422 LT MOV: 유지 체크 자동 해제·잠금 / 최소 Mbps 0 고정 — MP4·MKV 선택 시 다시 활성화됩니다.",
              fg="#2f5d80", anchor="w").pack(fill=X)
        Label(options, text="고속/스트리밍: NVIDIA FP16 · 출력 10비트 · 노이즈/RIFE 끔 · 스트리밍은 PNG/이어하기 캐시 없음", fg="#666666", anchor="w").pack(fill=X)
        detail_row = Frame(options)
        detail_row.pack(fill=X, pady=3)
        self._option(detail_row, "원본 보존", self.detail_preserve, list(DETAIL_PRESERVE), menu_width=28)
        self._option(detail_row, "고정밀 장치", self.precision_device, list(PRECISION_DEVICES), menu_width=22)

        checks = Frame(options)
        checks.pack(fill=X, pady=(6, 2))
        Checkbutton(checks, text="RIFE 프레임 보간 (FPS 2배)", variable=self.interpolation).pack(side=LEFT, padx=(0, 18))
        Checkbutton(checks, text="NVIDIA 하드웨어 인코딩", variable=self.hardware_encode).pack(side=LEFT, padx=(0, 18))
        self.keep_cache_check = Checkbutton(checks, text="이어하기 캐시 보존", variable=self.keep_cache)
        self.keep_cache_check.pack(side=LEFT)

    def _build_image_tab(self) -> None:
        files = LabelFrame(self.image_tab, text="이미지 파일 / 폴더", padx=10, pady=8)
        files.pack(fill=X)
        Label(files, textvariable=self.image_selection_counts['image'], fg='#2f5d80', anchor='w').pack(fill=X)
        input_row = Frame(files)
        input_row.pack(fill=X, pady=3)
        Label(input_row, text="입력", width=11, anchor="w").pack(side=LEFT)
        Entry(input_row, textvariable=self.image_input_path).pack(side=LEFT, fill=X, expand=True)
        Button(input_row, text="파일 선택", command=self._choose_image_file, width=10).pack(side=RIGHT, padx=(8, 0))
        Button(input_row, text="폴더 선택", command=self._choose_image_folder, width=10).pack(side=RIGHT, padx=(8, 0))
        self._file_row(files, "출력", self.image_output_path, self._choose_image_output)
        info_row = Frame(files)
        info_row.pack(fill=X, pady=(3, 0))
        Label(info_row, textvariable=self.image_info_text, anchor="w", justify=LEFT, fg="#2f5d80").pack(side=LEFT, fill=X, expand=True)
        Button(info_row, text="원본 열기", command=self._open_image_input, width=10).pack(side=RIGHT)

        options = LabelFrame(self.image_tab, text="이미지 화질 설정", padx=10, pady=8)
        options.pack(fill=X, pady=(10, 0))
        row1 = Frame(options)
        row1.pack(fill=X, pady=3)
        self._option(row1, "확대", self.image_scale, list(SCALES))
        self._option(row1, "이미지 종류", self.image_content_mode, list(CONTENT_MODES))
        self._option(row1, "노이즈 제거", self.image_denoise, list(DENOISE_MODES))
        row2 = Frame(options)
        row2.pack(fill=X, pady=3)
        self._option(row2, "처리 방식", self.image_backend, list(BACKENDS))
        self._option(row2, "출력 형식", self.image_output_format, list(IMAGE_UPSCALE_FORMATS), menu_width=22)
        self._option(row2, "저장 품질", self.image_quality, list(IMAGE_QUALITY))
        detail_row = Frame(options)
        detail_row.pack(fill=X, pady=3)
        self._option(detail_row, "원본 보존", self.image_detail_preserve, list(DETAIL_PRESERVE), menu_width=28)
        Label(detail_row, text="AI 모드 전용 · 원본 노이즈도 섞일 수 있음", fg="#666666").pack(side=LEFT)
        Checkbutton(
            options,
            text="기존 결과 덮어쓰기 (해제 시 기존 파일을 건너뛰어 이어하기)",
            variable=self.image_overwrite,
        ).pack(anchor="w", pady=(6, 2))
        Label(
            options,
            text="기본 PNG는 처리 전 알파를 제거하고 흰 배경으로 합성합니다. PNG 저장은 무손실이며 AI 결과는 원본과 달라집니다.\n투명도가 필요하면 PNG (투명도/무손실) 또는 WebP를 선택하세요.",
            anchor="w",
            fg="#666666",
        ).pack(fill=X, pady=(2, 0))

    def _build_denoise_image_tab(self) -> None:
        files = LabelFrame(self.denoise_image_tab, text="노이즈를 제거할 이미지 / 폴더", padx=10, pady=8)
        files.pack(fill=X)
        Label(files, textvariable=self.image_selection_counts['denoise'], fg='#2f5d80', anchor='w').pack(fill=X)
        self._file_row(files, "입력", self.denoise_image_input, self._choose_denoise_image_file)
        Button(files, text="폴더 일괄 선택", command=self._choose_denoise_image_folder).pack(anchor="w")
        self._file_row(files, "출력", self.denoise_image_output, self._choose_denoise_image_output)
        options = LabelFrame(self.denoise_image_tab, text="이미지 노이즈 제거 설정", padx=10, pady=8)
        options.pack(fill=X, pady=(10, 0))
        row = Frame(options)
        row.pack(fill=X)
        self._option(row, "제거 강도", self.denoise_image_strength, ["약하게", "보통", "강하게"])
        self._option(row, "출력 형식", self.denoise_image_format, list(IMAGE_OUTPUT_FORMATS))
        self._option(row, "저장 품질", self.denoise_image_quality, list(IMAGE_QUALITY))
        extra = Frame(options)
        extra.pack(fill=X, pady=5)
        self._option(extra, "처리 장치", self.denoise_image_device, list(IMAGE_DENOISE_DEVICES), menu_width=24)
        self._option(extra, "원본 유지", self.denoise_image_original, list(ORIGINAL_KEEP), menu_width=24)
        for label, labels, variables in (('채도 영역', SATURATION_LABELS, self.denoise_image_saturation),
                                          ('밝기 영역', BRIGHTNESS_LABELS, self.denoise_image_brightness)):
            region_row = Frame(options)
            region_row.pack(fill=X, pady=3)
            Label(region_row, text=label, width=11, anchor='w').pack(side=LEFT)
            for text, value in labels.items():
                Checkbutton(region_row, text=text, variable=variables[value]).pack(side=LEFT, padx=(0, 14))
        Label(options, text='노이즈 적용 영역 · 그룹 안은 합집합 / 채도×밝기 교집합 · 모두 체크=전체 · 각 그룹 최소 1개',
              anchor='w', fg='#666666').pack(fill=X)
        line_row = Frame(options); line_row.pack(fill=X, pady=4)
        self._option(line_row, '가는 선 보호 굵기', self.denoise_image_line_width, list(LINE_WIDTH_OPTIONS), menu_width=18)
        Label(options, text='보호할 가는 선의 굵기 기준 · 원본 해상도 px · 1~3 px부터 비교',
              anchor='w', fg='#666666').pack(fill=X)
        Label(options, text='NVIDIA: 노이즈 GPU / 영역·가는 선 계산·합성 CPU · 선택 밖은 원본 유지',
              anchor='w', fg='#666666').pack(fill=X)
        Checkbutton(options, text="기존 결과 덮어쓰기", variable=self.denoise_image_overwrite).pack(anchor="w")
        Label(options, text="원본 해상도 유지 · PNG/WebP 투명도 보존 · 강할수록 가는 선도 흐려질 수 있습니다.",
              anchor="w", fg="#666666").pack(fill=X, pady=6)

    def _default_denoise_image_output(self) -> None:
        raw = self.denoise_image_input.get().strip()
        if raw:
            source = Path(raw)
            suffix = IMAGE_OUTPUT_FORMATS[self.denoise_image_format.get()]
            if self.image_selections['denoise']:
                self.denoise_image_output.set(str(source.parent / 'selected_clean')); return
            name = f"{source.name}_clean" if source.is_dir() else f"{source.stem}_clean.{suffix}"
            self.denoise_image_output.set(str(source.with_name(name)))

    def _choose_denoise_image_file(self) -> None:
        self._choose_image_files('denoise')

    def _choose_denoise_image_folder(self) -> None:
        path = filedialog.askdirectory(title="노이즈 제거 이미지 폴더 선택")
        if path:
            self.denoise_image_input.set(path)
            self._default_denoise_image_output()

    def _choose_denoise_image_output(self) -> None:
        if self.image_selections['denoise'] or Path(self.denoise_image_input.get()).is_dir():
            path = filedialog.askdirectory(title="결과 폴더 선택")
        else:
            suffix = IMAGE_OUTPUT_FORMATS[self.denoise_image_format.get()]
            path = filedialog.asksaveasfilename(title="클린 이미지 저장", defaultextension=f".{suffix}",
                initialfile=Path(self.denoise_image_output.get()).name,
                filetypes=[(suffix.upper(), f"*.{suffix}")])
        if path:
            self.denoise_image_output.set(path)

    def _build_preparation_tab(self) -> None:
        files = LabelFrame(self.prep_tab, text='생성 참조 이미지 / 폴더 (원본 크기 유지)', padx=10, pady=8)
        files.pack(fill=X)
        Label(files, textvariable=self.image_selection_counts['prep'], fg='#2f5d80', anchor='w').pack(fill=X)
        self._file_row(files, '입력 이미지', self.prep_input, self._choose_preparation_file)
        Button(files, text='폴더 일괄 선택', command=self._choose_preparation_folder).pack(anchor='w')
        self._file_row(files, '출력', self.prep_output, self._choose_preparation_output)
        options = LabelFrame(self.prep_tab, text='이미지 밝기·톤·컬러 보정 (수치 직접 입력)', padx=10, pady=8)
        options.pack(fill=X, pady=(10,0))
        self._build_preparation_preset_controls(options)
        row = Frame(options)
        row.pack(fill=X)
        self._option(row, '암부 프리셋 (선택 시 수치 입력)', self.prep_strength, list(PREP_STRENGTHS), menu_width=24)
        for value in (90,100,110,120):
            Button(row,text=f'채도 {value}%',command=lambda v=value:self.prep_saturation.set(str(v))).pack(side=LEFT,padx=2)
        numeric=Frame(options);numeric.pack(fill=X,pady=5)
        for index,(key,label,low,high,default,step) in enumerate(CONTROLS):
            block=Frame(numeric);block.grid(row=index//3,column=index%3,sticky='ew',padx=5,pady=3)
            Label(block,text=label).pack(side=LEFT)
            Entry(block,textvariable=self.prep_values[key],width=8).pack(side=RIGHT)
        for column in range(3):numeric.columnconfigure(column,weight=1)
        row2 = Frame(options)
        row2.pack(fill=X, pady=5)
        self._option(row2, '출력 형식', self.prep_format, list(PREP_FORMATS), menu_width=28)
        Button(row2, text='큰 실시간 미리보기 / 슬라이더 보정', command=self._preview_preparation).pack(side=LEFT)
        Button(row2,text='기본값',command=self._reset_preparation).pack(side=LEFT,padx=4)
        Button(row2,text='원본값',command=lambda:self._reset_preparation(False)).pack(side=LEFT)
        Checkbutton(options, text='기존 결과 덮어쓰기', variable=self.prep_overwrite).pack(anchor='w')
        Label(options, text=(
            '노출·명도·대비·감마·하이라이트·그림자·흰색·검정·채도·색온도·틴트를 수치로 조절합니다.\n'
            'sRGB/SDR 이미지용입니다. HDR·광색역은 먼저 sRGB로 변환하세요. PNG/WebP는 투명도를 유지합니다.\n'
            'Seedance 생성 노이즈 방지를 보장하지 않습니다. 장면이 밝아지므로 약/보통부터 A/B 생성 비교하세요.\n'
            '큰 미리보기에서 슬라이더/수치를 바꾸면 자동 갱신됩니다. 폴더는 첫 이미지, SDR 8비트 미리보기입니다.\n'
            '명도 등 ±100 / 노출 ±3EV / 감마 0.2~3 (>1 밝게) / 채도 0~200% / 암부 올림 0~30%. 저장은 원본 크기입니다.'
        ), justify=LEFT, anchor='w', fg='#666666').pack(fill=X, pady=7)

    def _build_comparison_tab(self) -> None:
        files = LabelFrame(self.compare_tab, text='비교할 파일 (A 원본 / B 변환 결과)', padx=10, pady=8)
        files.pack(fill=X)
        self.compare_original_entry=self._file_row(files, 'A 원본', self.compare_original, lambda: self._choose_comparison_file(False))
        self.compare_result_entry=self._file_row(files, 'B 결과', self.compare_result, lambda: self._choose_comparison_file(True))
        row = Frame(files); row.pack(fill=X, pady=5)
        self._option(row, '작업 경로', self.compare_job,
            ['영상 업스케일','이미지 업스케일','영상 노이즈 제거','이미지 노이즈 제거','생성용 이미지 보정'], menu_width=24)
        Button(row, text='작업 입력/출력 가져오기', command=self._use_comparison_job).pack(side=LEFT,padx=5)
        engine_row = Frame(files); engine_row.pack(fill=X,pady=5)
        self._option(engine_row,'비교 방식',self.compare_engine,
            ['고정밀 GPU (정밀도 선택)','기존 CPU (8비트 미리보기)'],menu_width=30)
        Button(engine_row,text='GPU 비교 플레이어 설치',command=self._install_comparison_player).pack(side=LEFT,padx=5)
        Button(files, text='비교 창 열기', command=self._open_comparison, width=20, height=2).pack(anchor='w',pady=6)
        Label(self.compare_tab, text=(
            '좌우·상하 나란히 / 세로·가로 슬라이더 / 겹치기 / 차이 강조 ×4 / 번갈아 보기 / 단독 보기 (A/B 전환 버튼)\n'
            '영상: 같은 시각으로 무음 재생, 타임라인 이동, 원본 기준 1프레임 이동, 결과 시차 조절\n'
            'IN/OUT 구간 지정 (I/O 키·현재 프레임·시간 입력), 선택 구간 재생·반복 / OUT 정지\n'
            '휠 확대·축소 / 확대 후 드래그 이동 / 화면 맞춤 / 현재 비교 이미지 PNG 저장 / F11 전체 화면\n\n'
            '작업 완료 시 비교 파일 경로가 자동으로 채워집니다. 폴더 작업은 첫 생성 결과를 사용합니다.\n'
            '파일은 수정하지 않습니다. 비교 화면에서만 원본을 결과 크기에 맞춥니다. 투명도는 흰 배경으로 표시합니다.\n'
            '기본 GPU 비교: 원본 해상도·16비트 입력·GPU 셰이더 비교, 자동/8/10/16F 출력, 정밀 배율·비율·경계 입력.\n'
            '실제 10비트 모니터 표시는 디스플레이·Windows/NVIDIA 10bpc 설정에 따릅니다. 기존 CPU 방식은 8비트·최대 15fps입니다.'
        ), justify=LEFT, anchor='w', fg='#666666').pack(fill=X,pady=12)

    def _choose_comparison_file(self, result: bool) -> None:
        path = filedialog.askopenfilename(title='비교 결과 B 선택' if result else '비교 원본 A 선택',
            filetypes=[('영상 / 이미지','*.mp4 *.mkv *.mov *.avi *.webm *.m4v *.ts *.mts *.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff'),('모든 파일','*.*')])
        if path:
            (self.compare_result if result else self.compare_original).set(path)

    def _set_comparison_pair(self, original: str, result: str) -> None:
        self.compare_original.set(original)
        self.compare_result.set(result)

    def _use_comparison_job(self) -> None:
        pairs = {
            '영상 업스케일': (self.input_path.get(),self.output_path.get()),
            '이미지 업스케일': (self.image_input_path.get(),self.image_output_path.get()),
            '영상 노이즈 제거': (self.clean_input_path.get(),self.clean_output_path.get()),
            '이미지 노이즈 제거': (self.denoise_image_input.get(),self.denoise_image_output.get()),
            '생성용 이미지 보정': (self.prep_input.get(),self.prep_output.get()),
        }
        original,result = pairs[self.compare_job.get()]
        if not original or not result or not Path(original).is_file() or not Path(result).is_file():
            messagebox.showinfo('비교 파일 선택', '원본과 결과 파일이 필요합니다. 폴더 작업은 완료 후 자동 입력되거나 파일을 직접 선택하세요.')
            return
        self._set_comparison_pair(original,result)

    def _open_comparison(self) -> None:
        original,result = self.compare_original.get().strip(),self.compare_result.get().strip()
        if not original or not result or not Path(original).is_file() or not Path(result).is_file():
            messagebox.showerror('비교 파일 없음','A 원본과 B 결과 파일을 선택하세요.')
            return
        try:
            if self.compare_engine.get()=='고정밀 GPU (정밀도 선택)':
                from precision_comparison import PrecisionComparisonWindow as ComparisonWindow
            else:
                from comparison_viewer import ComparisonWindow
            self.comparison_windows = [w for w in self.comparison_windows if not w.closed]
            self.comparison_windows.append(ComparisonWindow(self.root,original,result))
        except (PipelineError,OSError) as exc:
            messagebox.showerror('비교 창 오류',str(exc))

    def _install_comparison_player(self) -> None:
        if self.install_process and self.install_process.poll() is None:
            return
        script=RESOURCE_DIR/'setup_comparison_player.ps1'
        def install():
            try:
                self.install_process=subprocess.Popen(['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',str(script)],
                    stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace',
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                for line in self.install_process.stdout:
                    self.events.put(('log',line.rstrip()))
                code=self.install_process.wait(); self.install_process.stdout.close()
                self.events.put(('comparison_install',code))
            except OSError as exc:
                self.events.put(('log',str(exc))); self.events.put(('comparison_install',1))
        threading.Thread(target=install,daemon=True).start()

    def _default_preparation_output(self) -> None:
        raw = self.prep_input.get().strip()
        if raw:
            source = Path(raw)
            suffix = PREP_FORMATS[self.prep_format.get()][0]
            if self.image_selections['prep']:
                self.prep_output.set(str(source.parent / 'selected_seedprep_results')); return
            name = f'{source.name}_seedprep_results' if source.is_dir() else f'{source.stem}_seedprep_result.{suffix}'
            self.prep_output.set(str(source.with_name(name)))

    def _choose_preparation_file(self) -> None:
        self._choose_image_files('prep')

    def _choose_preparation_folder(self) -> None:
        path = filedialog.askdirectory(title='같은 설정으로 보정할 참조 이미지 폴더')
        if path:
            self.prep_input.set(path)
            self._default_preparation_output()

    def _choose_preparation_output(self) -> None:
        if self.image_selections['prep'] or self.prep_input.get() and Path(self.prep_input.get()).is_dir():
            path = filedialog.askdirectory(title='생성용 보정 결과 폴더')
        else:
            suffix = PREP_FORMATS[self.prep_format.get()][0]
            path = filedialog.asksaveasfilename(title='보정 이미지 저장', defaultextension=f'.{suffix}',
                initialfile=Path(self.prep_output.get()).name, filetypes=[(suffix.upper(), f'*.{suffix}')])
        if path:
            self.prep_output.set(path)

    def _preparation_settings(self) -> ImageUpscaleSettings:
        output_format, sixteen = PREP_FORMATS[self.prep_format.get()]
        return ImageUpscaleSettings(input_path=self.prep_input.get().strip(), input_paths=self.image_selections['prep'], output_path=self.prep_output.get().strip(),
            scale=1, backend='prep', output_format=output_format, quality=96, overwrite=self.prep_overwrite.get(),
            prep_strength=PREP_STRENGTHS[self.prep_strength.get()],
            prep_adjustments=self._preparation_adjustments(),prep_png16=sixteen)

    def _preparation_adjustments(self):
        try:params=ImageAdjustments(**{key:float(variable.get()) for key,variable in self.prep_values.items()})
        except ValueError:raise ValueError('보정값에는 유효한 숫자를 입력하세요.') from None
        return params.validate()

    def _build_preparation_preset_controls(self,parent,compact=False):
        box=ttk.LabelFrame(parent,text='보정값 프리셋 · 이름 입력 또는 목록 선택',padding=5)
        box.pack(fill=X,pady=(0,6))
        row=ttk.Frame(box);row.pack(fill=X)
        combo=ttk.Combobox(row,textvariable=self.prep_preset_name,width=25)
        combo.pack(side=LEFT,fill=X,expand=True)
        self.prep_preset_boxes.append(combo)
        buttons=ttk.Frame(box if compact else row)
        buttons.pack(fill=X,pady=(4,0)) if compact else buttons.pack(side=LEFT)
        actions=(('저장 / 갱신',self._save_preparation_preset),('불러오기',self._load_preparation_preset),
                 ('JSON 내보내기',self._export_preparation_preset),('JSON 가져오기',self._import_preparation_preset))
        for i,(label,callback) in enumerate(actions):
            button=ttk.Button(buttons,text=label,command=callback)
            if compact:button.grid(row=i//2,column=i%2,sticky='ew',padx=2,pady=2)
            else:button.pack(side=LEFT,padx=3)
        if compact:
            buttons.columnconfigure(0,weight=1);buttons.columnconfigure(1,weight=1)
        ttk.Label(box,textvariable=self.prep_preset_status,wraplength=300 if compact else 880).pack(fill=X,pady=(3,0))
        self._refresh_preparation_presets()

    def _refresh_preparation_presets(self):
        try:names=self.prep_preset_store.names()
        except (OSError,ValueError) as exc:
            names=[];self.prep_preset_status.set(f'프리셋 목록 확인 필요: {exc}')
        alive=[]
        for combo in self.prep_preset_boxes:
            if combo.winfo_exists():combo.configure(values=names);alive.append(combo)
        self.prep_preset_boxes=alive

    def _preset_parent(self):
        return self.prep_editor.window if self.prep_editor and not self.prep_editor.closed else self.root

    def _apply_preparation_preset(self,name,params):
        params.validate()
        for key,variable in self.prep_values.items():variable.set(str(getattr(params,key)))
        self.prep_preset_name.set(name)
        self.prep_preset_status.set(f'적용: {name} · 현재 보정값을 다음 이미지에도 유지합니다.')

    def _save_preparation_preset(self):
        try:
            name=self.prep_preset_store.save(self.prep_preset_name.get(),self._preparation_adjustments())
            self.prep_preset_name.set(name);self._refresh_preparation_presets()
            self.prep_preset_status.set(f'저장 완료: {name} · 같은 이름으로 저장하면 갱신됩니다.')
        except (OSError,ValueError) as exc:messagebox.showerror('보정 프리셋 저장 오류',str(exc),parent=self._preset_parent())

    def _load_preparation_preset(self):
        try:
            name=self.prep_preset_name.get().strip();params=self.prep_preset_store.load(name)
            self._apply_preparation_preset(name,params)
        except (OSError,ValueError) as exc:messagebox.showerror('보정 프리셋 불러오기 오류',str(exc),parent=self._preset_parent())

    def _export_preparation_preset(self):
        try:
            params=self._preparation_adjustments()
            name=self.prep_preset_name.get().strip() or '보정 프리셋'
            filename='prep_'+re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',name).strip(' .')+'.json'
            path=filedialog.asksaveasfilename(parent=self._preset_parent(),title='현재 보정값 프리셋 내보내기',
                defaultextension='.json',initialfile=filename,filetypes=[('보정 프리셋 JSON','*.json')])
            if path:
                self.prep_preset_store.export(path,name,params)
                self.prep_preset_status.set(f'내보내기 완료: {Path(path).name}')
        except (OSError,ValueError) as exc:messagebox.showerror('프리셋 내보내기 오류',str(exc),parent=self._preset_parent())

    def _import_preparation_preset(self):
        path=filedialog.askopenfilename(parent=self._preset_parent(),title='이미지 보정 프리셋 가져오기',
            filetypes=[('보정 프리셋 JSON','*.json')])
        if not path:return
        try:
            name,params=self.prep_preset_store.import_file(path)
            self._refresh_preparation_presets();self._apply_preparation_preset(name,params)
        except (OSError,ValueError) as exc:messagebox.showerror('프리셋 가져오기 오류',str(exc),parent=self._preset_parent())

    def _reset_preparation(self,generation=True):
        params=ImageAdjustments(shadow_lift=8 if generation else 0)
        for key,variable in self.prep_values.items():variable.set(str(getattr(params,key)))

    def _preview_preparation(self) -> None:
        if not self.prep_input.get().strip() or not Path(self.prep_input.get()).exists():
            messagebox.showerror('입력 없음', '미리 볼 이미지 또는 폴더를 선택하세요.')
            return
        if self.prep_editor and not self.prep_editor.closed:
            self.prep_editor.window.deiconify();self.prep_editor.window.lift();self.prep_editor.schedule(0);return
        from preparation_preview import PreparationPreview
        self.prep_editor=PreparationPreview(self)

    def _build_clean_tab(self) -> None:
        files = LabelFrame(self.clean_tab, text="클린 처리할 영상", padx=10, pady=8)
        files.pack(fill=X)
        self._file_row(files, "입력 영상", self.clean_input_path, self._choose_clean_input)
        self._file_row(files, "출력 영상", self.clean_output_path, self._choose_clean_output)
        Label(files, textvariable=self.clean_info_text, anchor="w", justify=LEFT, fg="#2f5d80").pack(
            fill=X, pady=(3, 0)
        )

        options = LabelFrame(self.clean_tab, text="노이즈 제거 설정", padx=10, pady=8)
        options.pack(fill=X, pady=(10, 0))
        row = Frame(options)
        row.pack(fill=X, pady=3)
        self._option(row, "제거 강도", self.clean_strength, list(CLEAN_STRENGTHS), menu_width=24)
        self._option(row, "출력 코덱", self.clean_codec, list(CLEAN_CODECS), menu_width=22)
        self._option(row, "압축 품질", self.clean_quality, list(QUALITY_MODES))
        line_row = Frame(options); line_row.pack(fill=X, pady=4)
        self._option(line_row, '가는 선 보호 굵기', self.clean_line_width, list(LINE_WIDTH_OPTIONS), menu_width=18)
        Label(line_row, text='원본 px 기준 · CPU/NVIDIA 공통 · 마스크·합성 CPU · 형식만 변환 시 적용 안 함', fg='#666666').pack(side=LEFT)
        Label(options, text="ProRes 422 LT: 10비트 4:2:2 · CPU 인코딩 · 압축 품질 적용 · 가는 선·암부는 고화질 권장", fg="#666666", anchor="w").pack(fill=X)
        rate_row = Frame(options)
        rate_row.pack(fill=X, pady=4)
        self.clean_bitrate_check = Checkbutton(rate_row, text="원본 영상 비트레이트 이상 유지 (CBR)", variable=self.clean_preserve_bitrate)
        self.clean_bitrate_check.pack(side=LEFT)
        Label(rate_row, text="최소 Mbps (0=원본)").pack(side=LEFT, padx=(12, 4))
        self.clean_bitrate_entry = Entry(rate_row, textvariable=self.clean_minimum_mbps, width=7)
        self.clean_bitrate_entry.pack(side=LEFT)
        Label(options, text="ProRes 422 LT MOV: 유지 체크 자동 해제·잠금 / 최소 Mbps 0 고정 — MP4 선택 시 다시 활성화됩니다.",
              fg="#2f5d80", anchor="w").pack(fill=X)
        extra = Frame(options)
        extra.pack(fill=X, pady=5)
        self._option(extra, "원본 유지", self.clean_original, list(ORIGINAL_KEEP), menu_width=24)
        self._option(extra, "필터 처리 장치", self.clean_filter_device, list(CLEAN_FILTER_DEVICES), menu_width=24)
        Label(options, text="모드 체크 시 자동 전환: 암부 → CPU / 발광부·통합 → NVIDIA GPU / 모두 해제 → CPU (이후 수동 변경 가능)",
              fg="#2f5d80", anchor="w").pack(fill=X)
        Label(options, text="NVIDIA 필터: 암부·발광부·통합 지원 · 고정밀 CUDA 엔진 필요 · CPU와 결과 차이 있음", fg="#666666", anchor="w").pack(fill=X)
        checks = Frame(options)
        checks.pack(fill=X, pady=(7, 2))
        Checkbutton(options, text="암부 얼룩 완화 [CPU 추천] (SDR 전용 / 어두운 영역만 처리 / 밝은 영역 보호)",
                    variable=self.clean_shadow_only,
                    command=lambda: self._select_clean_mode("shadow")).pack(anchor="w", pady=3)
        Checkbutton(options, text="발광부 갈라짐 완화 [NVIDIA GPU 추천] (SDR / 선택 색상 빛 번짐 / 윤곽 보호)",
                    variable=self.clean_glow_only,
                    command=lambda: self._select_clean_mode("glow")).pack(anchor="w", pady=3)
        Checkbutton(options, text="통합 완화 [NVIDIA GPU 추천] (암부 + 선택 색상 발광부 / 한 번만 인코딩)",
                    variable=self.clean_combined,
                    command=lambda: self._select_clean_mode("combined")).pack(anchor="w", pady=3)
        color_row = Frame(options)
        color_row.pack(fill=X, pady=3)
        self._option(color_row, "발광 색상", self.clean_glow_color, list(GLOW_COLORS), menu_width=26)
        Label(color_row, text="발광부/통합 모드에 적용 · 따뜻한 색·전체는 피부/조명도 포함 가능", fg="#666666").pack(side=LEFT)
        Checkbutton(
            checks,
            text="색 띠/밴딩도 완화 (그라데이션이 뭉칠 때만 사용)",
            variable=self.clean_deband,
        ).pack(side=LEFT, padx=(0, 18))
        Checkbutton(
            checks,
            text="NVIDIA 하드웨어 인코딩 (최종 압축)",
            variable=self.clean_hardware_encode,
        ).pack(side=LEFT)
        Label(
            options,
            text=(
                "해상도와 FPS는 바꾸지 않고 얼룩·압축 노이즈만 제거합니다. "
                "어두운 옷·배경의 넓은 얼룩은 ‘암부 얼룩 완화’와 균형 강도부터 시험하세요."
            ),
            anchor="w",
            fg="#666666",
        ).pack(fill=X, pady=(5, 0))

    def _select_clean_mode(self, name: str) -> None:
        modes = {"shadow": self.clean_shadow_only, "glow": self.clean_glow_only,
                 "combined": self.clean_combined}
        if modes[name].get():
            if CLEAN_STRENGTHS[self.clean_strength.get()] == 'none':
                self.clean_strength.set("균형 (클린 영상 권장)")
            for key, variable in modes.items():
                if key != name:
                    variable.set(False)
            self.clean_filter_device.set('CPU (기존 방식)' if name=='shadow' else 'NVIDIA GPU (CUDA)')
        elif not any(variable.get() for variable in modes.values()):
            self.clean_filter_device.set('CPU (기존 방식)')

    def _file_row(self, parent: Frame, text: str, variable: StringVar, command) -> Entry:
        row = Frame(parent)
        row.pack(fill=X, pady=3)
        Label(row, text=text, width=11, anchor="w").pack(side=LEFT)
        entry=Entry(row, textvariable=variable);entry.pack(side=LEFT, fill=X, expand=True)
        Button(row, text="찾아보기", command=command, width=10).pack(side=RIGHT, padx=(8, 0))
        return entry

    def _option(self, parent: Frame, label: str, variable: StringVar, values: list[str], menu_width: int = 19) -> None:
        block = Frame(parent)
        block.pack(side=LEFT, fill=X, expand=True, padx=(0, 8))
        Label(block, text=label, width=10, anchor="w").pack(side=LEFT)
        menu = OptionMenu(block, variable, *values)
        menu.config(width=menu_width, anchor="w")
        menu.pack(side=LEFT, fill=X, expand=True)

    def _append_log(self, text: str) -> None:
        self.log.insert(END, text.rstrip() + "\n")
        self.log.see(END)

    def _refresh_engine_status(self) -> None:
        status = engine_status()
        ffmpeg = "준비" if status["ffmpeg"] else "없음"
        ai = "준비" if status["realesrgan"] else "미설치"
        rife = "준비" if status["rife"] else "미설치"
        gpu = status["gpu"] or "NVIDIA GPU 미감지"
        nvenc = "준비" if status["nvenc"] == "ready" else "드라이버 업데이트 필요 / CPU 대체"
        self.engine_text.set(
            f"FFmpeg: {ffmpeg}  |  Real-ESRGAN: {ai}  |  RIFE: {rife}  |  GPU: {gpu}  |  NVENC: {nvenc}"
        )

    def _choose_input(self) -> None:
        path = filedialog.askopenfilename(
            title="업스케일할 영상 선택",
            filetypes=[("영상 파일", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.ts *.mts"), ("모든 파일", "*.*")],
        )
        if not path:
            return
        self.input_path.set(path)
        self._set_default_output()
        self.video_info_text.set("영상 정보를 분석하는 중...")

        def probe_worker() -> None:
            try:
                info = probe_video(path)
                self.events.put(("probe", info))
            except Exception as exc:  # UI boundary
                self.events.put(("probe_error", str(exc)))

        threading.Thread(target=probe_worker, daemon=True).start()

    def _output_suffix(self) -> str:
        return OUTPUT_FORMATS[self.output_format.get()][1]

    def _set_default_output(self) -> None:
        if not self.input_path.get():
            return
        source = Path(self.input_path.get())
        self.output_path.set(str(source.with_name(f"{source.stem}_upscaled_{SCALES[self.scale.get()]}x{self._output_suffix()}")))

    def _refresh_output_hint(self, *_args) -> None:
        if self.input_path.get() and (not self.output_path.get() or "_upscaled_" in Path(self.output_path.get()).stem):
            self._set_default_output()

    def _on_backend_change(self, *_args) -> None:
        backend = VIDEO_BACKENDS[self.backend.get()]
        self.keep_cache_check.config(state='disabled' if backend == 'precision_stream' else 'normal')
        if backend == 'precision_stream':
            self.keep_cache.set(False)
        if backend in {'precision_fp16', 'precision_stream'}:
            self.precision_device.set('NVIDIA GPU (CUDA)')
            self.denoise.set('사용 안 함')
            self.interpolation.set(False)
            if OUTPUT_FORMATS[self.output_format.get()][0] not in {'h265_10', 'prores422'}:
                self.output_format.set('MP4 H.265 10비트')

    def _on_output_format_change(self, *_args) -> None:
        self._sync_bitrate_controls()
        self._refresh_output_hint()
        if self.output_path.get():
            self.output_path.set(str(Path(self.output_path.get()).with_suffix(self._output_suffix())))

    def _clean_suffix(self) -> str:
        return '.mov' if CLEAN_CODECS[self.clean_codec.get()] == 'prores422' else '.mp4'

    def _on_clean_format_change(self, *_args) -> None:
        self._sync_bitrate_controls()
        if self.clean_output_path.get():
            self.clean_output_path.set(str(Path(self.clean_output_path.get()).with_suffix(self._clean_suffix())))

    def _sync_bitrate_controls(self) -> None:
        for codec, checked, minimum, checkbox, entry in (
            (OUTPUT_FORMATS[self.output_format.get()][0], self.upscale_preserve_bitrate,
             self.upscale_minimum_mbps, self.upscale_bitrate_check, self.upscale_bitrate_entry),
            (CLEAN_CODECS[self.clean_codec.get()], self.clean_preserve_bitrate,
             self.clean_minimum_mbps, self.clean_bitrate_check, self.clean_bitrate_entry),
        ):
            locked = codec == 'prores422'
            if locked:
                checked.set(False)
                minimum.set('0')
            checkbox.config(state='disabled' if locked else 'normal')
            entry.config(state='disabled' if locked else 'normal')

    def _on_clean_strength_change(self, *_args) -> None:
        if CLEAN_STRENGTHS[self.clean_strength.get()] == 'none':
            self.clean_shadow_only.set(False)
            self.clean_glow_only.set(False)
            self.clean_combined.set(False)
            self.clean_deband.set(False)
            self.clean_original.set('사용 안 함')
            self.clean_filter_device.set('CPU (기존 방식)')

    def _choose_output(self) -> None:
        initial = self.output_path.get()
        suffix = self._output_suffix()
        path = filedialog.asksaveasfilename(
            title="출력 영상 저장",
            defaultextension=suffix,
            initialdir=str(Path(initial).parent) if initial else "",
            initialfile=Path(initial).name if initial else f"upscaled{suffix}",
            filetypes=[(f"{suffix[1:].upper()} 영상", f"*{suffix}")],
        )
        if path:
            self.output_path.set(path)

    def _settings(self) -> UpscaleSettings:
        codec, _suffix = OUTPUT_FORMATS[self.output_format.get()]
        return UpscaleSettings(
            input_path=self.input_path.get().strip(),
            output_path=self.output_path.get().strip(),
            scale=SCALES[self.scale.get()],
            content_mode=CONTENT_MODES[self.content_mode.get()],
            denoise=DENOISE_MODES[self.denoise.get()],
            backend=VIDEO_BACKENDS[self.backend.get()],
            interpolation=self.interpolation.get(),
            codec=codec,
            quality=QUALITY_MODES[self.quality.get()],
            hardware_encode=self.hardware_encode.get(),
            keep_cache=self.keep_cache.get(),
            detail_preserve=DETAIL_PRESERVE[self.detail_preserve.get()],
            precision_device=PRECISION_DEVICES[self.precision_device.get()],
            preserve_bitrate=False if codec == 'prores422' else self.upscale_preserve_bitrate.get(),
            minimum_mbps=0.0 if codec == 'prores422' else float(self.upscale_minimum_mbps.get().strip() or '0'),
        )

    def _choose_clean_input(self) -> None:
        path = filedialog.askopenfilename(
            title="노이즈를 제거할 영상 선택",
            filetypes=[("영상 파일", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.ts *.mts"), ("모든 파일", "*.*")],
        )
        if not path:
            return
        self.clean_input_path.set(path)
        source = Path(path)
        self.clean_output_path.set(str(source.with_name(f"{source.stem}_clean{self._clean_suffix()}")))
        self.clean_info_text.set("영상 정보를 분석하는 중...")

        def worker() -> None:
            try:
                self.events.put(("clean_probe", probe_video(path)))
            except Exception as exc:
                self.events.put(("clean_probe_error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _choose_clean_output(self) -> None:
        initial = self.clean_output_path.get()
        suffix = self._clean_suffix()
        path = filedialog.asksaveasfilename(
            title="클린 영상 저장",
            defaultextension=suffix,
            initialdir=str(Path(initial).parent) if initial else "",
            initialfile=Path(initial).name if initial else f"clean{suffix}",
            filetypes=[(f"{suffix[1:].upper()} 영상", f"*{suffix}")],
        )
        if path:
            self.clean_output_path.set(path)

    def _clean_settings(self) -> VideoDenoiseSettings:
        codec = CLEAN_CODECS[self.clean_codec.get()]
        return VideoDenoiseSettings(
            input_path=self.clean_input_path.get().strip(),
            output_path=self.clean_output_path.get().strip(),
            strength=CLEAN_STRENGTHS[self.clean_strength.get()],
            protect_line_width=LINE_WIDTH_OPTIONS[self.clean_line_width.get()],
            deband=self.clean_deband.get(),
            codec=codec,
            quality=QUALITY_MODES[self.clean_quality.get()],
            hardware_encode=self.clean_hardware_encode.get(),
            original_keep=ORIGINAL_KEEP[self.clean_original.get()],
            shadow_only=self.clean_shadow_only.get(),
            glow_only=self.clean_glow_only.get(),
            combined_clean=self.clean_combined.get(),
            filter_device=CLEAN_FILTER_DEVICES[self.clean_filter_device.get()],
            preserve_bitrate=False if codec == 'prores422' else self.clean_preserve_bitrate.get(),
            minimum_mbps=0.0 if codec == 'prores422' else float(self.clean_minimum_mbps.get().strip() or '0'),
            glow_color=GLOW_COLORS[self.clean_glow_color.get()],
        )

    def _is_image_tab(self) -> bool:
        return self.notebook.index(self.notebook.select()) == 1

    def _is_clean_tab(self) -> bool:
        return self.notebook.index(self.notebook.select()) == 2

    def _clear_image_selection(self, key):
        self.image_selections[key] = ()
        self.image_selection_counts[key].set('파일 선택: Ctrl/Shift 다중 선택 · 여러 이미지 드래그 가능')

    def _choose_image_files(self, key):
        paths = filedialog.askopenfilenames(title='이미지 선택 (Ctrl/Shift로 여러 개 선택)',
            filetypes=[('이미지', '*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff')])
        if paths:
            self._set_image_selection(key, paths)

    def _set_image_selection(self, key, paths):
        paths = tuple(dict.fromkeys(str(Path(p).resolve()) for p in paths))
        if any(not Path(p).is_file() or Path(p).suffix.lower() not in IMAGE_EXTENSIONS for p in paths):
            raise ValueError('여러 파일 선택에는 이미지 파일만 넣어주세요.')
        variable = {'image': self.image_input_path, 'denoise': self.denoise_image_input, 'prep': self.prep_input}[key]
        variable.set(paths[0])
        self.image_selections[key] = paths if len(paths) > 1 else ()
        self.image_selection_counts[key].set(f'선택한 이미지 {len(paths):,}개 · 입력란에는 첫 번째 파일 표시')
        if key == 'image':
            self.image_input_kind.set('files' if len(paths)>1 else 'file')
            self._set_default_image_output()
            self.image_info_text.set(f'이미지 {len(paths):,}개 선택 · 같은 설정으로 처리')
        elif key == 'denoise': self._default_denoise_image_output()
        else: self._default_preparation_output()

    def _choose_image_file(self) -> None:
        self._choose_image_files('image')

    def _choose_image_folder(self) -> None:
        path = filedialog.askdirectory(title="업스케일할 이미지 폴더 선택")
        if not path:
            return
        self.image_input_kind.set("folder")
        self.image_input_path.set(path)
        self._set_default_image_output()
        count = sum(
            1
            for item in Path(path).iterdir()
            if item.is_file() and item.suffix.lower() in IMAGE_EXTENSIONS and "_upscaled_" not in item.stem.lower()
        )
        self.image_info_text.set(f"폴더 일괄 처리: 지원 이미지 {count:,}개")

    def _image_suffix(self) -> str:
        value = IMAGE_UPSCALE_FORMATS[self.image_output_format.get()]
        return ".jpg" if value == "jpg" else f".{value}"

    def _set_default_image_output(self) -> None:
        raw = self.image_input_path.get().strip()
        if not raw:
            return
        source = Path(raw)
        scale = SCALES[self.image_scale.get()]
        if self.image_selections['image']:
            self.image_output_path.set(str(source.parent / f'selected_upscaled_{scale}x'))
        elif self.image_input_kind.get() == "folder" or source.is_dir():
            self.image_output_path.set(str(source.with_name(f"{source.name}_upscaled_{scale}x")))
        else:
            self.image_output_path.set(str(source.with_name(f"{source.stem}_upscaled_{scale}x{self._image_suffix()}")))

    def _refresh_image_output_hint(self, *_args) -> None:
        current = self.image_output_path.get()
        if self.image_input_path.get() and (not current or "_upscaled_" in Path(current).name):
            self._set_default_image_output()

    def _choose_image_output(self) -> None:
        initial = self.image_output_path.get()
        if self.image_selections['image'] or Path(self.image_input_path.get()).is_dir():
            path = filedialog.askdirectory(
                title="결과 이미지 폴더 선택",
                initialdir=initial if initial and Path(initial).is_dir() else str(Path(initial).parent) if initial else "",
            )
        else:
            suffix = self._image_suffix()
            format_name = IMAGE_UPSCALE_FORMATS[self.image_output_format.get()].upper()
            path = filedialog.asksaveasfilename(
                title="결과 이미지 저장",
                defaultextension=suffix,
                initialdir=str(Path(initial).parent) if initial else "",
                initialfile=Path(initial).name if initial else f"upscaled{suffix}",
                filetypes=[(f"{format_name} 이미지", f"*{suffix}")],
            )
        if path:
            self.image_output_path.set(path)

    def _open_image_input(self) -> None:
        path = Path(self.image_input_path.get())
        if path.exists():
            os.startfile(str(path))

    def _image_settings(self) -> ImageUpscaleSettings:
        return ImageUpscaleSettings(
            input_path=self.image_input_path.get().strip(),
            input_paths=self.image_selections['image'],
            output_path=self.image_output_path.get().strip(),
            scale=SCALES[self.image_scale.get()],
            content_mode=CONTENT_MODES[self.image_content_mode.get()],
            denoise=DENOISE_MODES[self.image_denoise.get()],
            backend=BACKENDS[self.image_backend.get()],
            output_format=IMAGE_UPSCALE_FORMATS[self.image_output_format.get()],
            remove_alpha=self.image_output_format.get() == IMAGE_RGB_PNG,
            quality=IMAGE_QUALITY[self.image_quality.get()],
            detail_preserve=DETAIL_PRESERVE[self.image_detail_preserve.get()],
            overwrite=self.image_overwrite.get(),
        )

    def _start(self) -> None:
        if self.notebook.select() == str(self.compare_tab):
            self._open_comparison()
        elif self.notebook.select() == str(self.prep_tab):
            self._start_image(prep_only=True)
        elif self.notebook.select() == str(self.denoise_image_tab):
            self._start_image(denoise_only=True)
        elif self._is_clean_tab():
            self._start_clean()
        elif self._is_image_tab():
            self._start_image()
        else:
            self._start_video()

    def _start_video(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        if not self.input_path.get() or not Path(self.input_path.get()).is_file():
            messagebox.showerror("입력 영상 없음", "올바른 입력 영상을 선택해 주세요.")
            return
        if not self.output_path.get():
            messagebox.showerror("출력 경로 없음", "출력 영상 경로를 선택해 주세요.")
            return
        self.cancel_event.clear()
        self.progress_value.set(0)
        self.run_button.config(state="disabled")
        self.stop_button.config(state="normal")
        self.status_text.set("작업 준비 중")
        try:
            settings = self._settings()
        except ValueError:
            self._set_idle()
            messagebox.showerror("비트레이트 입력 오류", "최소 Mbps는 0 이상의 숫자로 입력하세요.")
            return

        def emit_log(message: str) -> None:
            self.events.put(("log", message))

        def emit_progress(value: float, message: str) -> None:
            self.events.put(("progress", (value, message)))

        def worker() -> None:
            try:
                self.pipeline = VideoUpscalePipeline(settings, emit_log, emit_progress, self.cancel_event)
                with processing_lock():
                    result = self.pipeline.run()
                self.events.put(('comparison_pair', (settings.input_path,str(result))))
                self.events.put(("complete", str(result)))
            except PipelineCancelled as exc:
                self.events.put(("cancelled", str(exc)))
            except (PipelineError, OSError, ValueError) as exc:
                self.events.put(("error", str(exc)))
            except Exception as exc:  # UI boundary
                self.events.put(("error", f"예상하지 못한 오류: {exc}"))
            finally:
                self.pipeline = None

        self.worker = threading.Thread(target=worker, daemon=True)
        self._begin_timing()
        self.worker.start()

    def _start_image(self, denoise_only: bool = False, prep_only: bool = False) -> None:
        if self.worker and self.worker.is_alive():
            return
        raw_input = self.prep_input.get() if prep_only else self.denoise_image_input.get() if denoise_only else self.image_input_path.get()
        source = Path(raw_input.strip())
        if not raw_input.strip() or not source.exists():
            messagebox.showerror("입력 이미지 없음", "올바른 이미지 파일 또는 폴더를 선택해 주세요.")
            return
        raw_output = self.prep_output.get() if prep_only else self.denoise_image_output.get() if denoise_only else self.image_output_path.get()
        if not raw_output.strip():
            messagebox.showerror("출력 경로 없음", "결과 이미지 경로를 선택해 주세요.")
            return
        if prep_only:
            try:prep_settings=self._preparation_settings()
            except (ValueError,KeyError) as exc:
                messagebox.showerror('보정값 오류',str(exc));return
        self.cancel_event.clear()
        self.progress_value.set(0)
        self.run_button.config(state="disabled")
        self.stop_button.config(state="normal")
        self.status_text.set("이미지 작업 준비 중")
        settings = prep_settings if prep_only else (ImageUpscaleSettings(
            input_path=str(source), input_paths=self.image_selections["denoise"], output_path=raw_output.strip(), scale=1, backend="denoise",
            denoise=DENOISE_MODES[self.denoise_image_strength.get()],
            output_format=IMAGE_OUTPUT_FORMATS[self.denoise_image_format.get()],
            quality=IMAGE_QUALITY[self.denoise_image_quality.get()],
            overwrite=self.denoise_image_overwrite.get(),
            denoise_device=IMAGE_DENOISE_DEVICES[self.denoise_image_device.get()],
            detail_preserve=ORIGINAL_KEEP[self.denoise_image_original.get()],
            saturation_regions=tuple(value for value, selected in self.denoise_image_saturation.items() if selected.get()),
            brightness_regions=tuple(value for value, selected in self.denoise_image_brightness.items() if selected.get()),
            protect_line_width=LINE_WIDTH_OPTIONS[self.denoise_image_line_width.get()],
        ) if denoise_only else self._image_settings())

        def emit_log(message: str) -> None:
            self.events.put(("log", message))

        def emit_progress(value: float, message: str) -> None:
            self.events.put(("progress", (value, message)))

        def worker() -> None:
            try:
                pipeline_type = ImagePreparationPipeline if prep_only else ImageDenoisePipeline if denoise_only else ImageUpscalePipeline
                self.pipeline = pipeline_type(settings, emit_log, emit_progress, self.cancel_event)
                with processing_lock():
                    results = self.pipeline.run()
                inputs = self.pipeline._collect_inputs() if results else []
                targets = self.pipeline._targets(inputs) if inputs else []
                original = next((str(p) for p,t in zip(inputs,targets) if t.resolve()==results[0].resolve()), '') if results else ''
                self.events.put(
                    (
                        "image_complete",
                        {
                            "results": [str(path) for path in results],
                            "output": settings.output_path,
                            "batch": bool(settings.input_paths) or Path(settings.input_path).is_dir(),
                            "original": original,
                        },
                    )
                )
            except PipelineCancelled as exc:
                self.events.put(("cancelled", str(exc)))
            except (PipelineError, OSError, ValueError) as exc:
                self.events.put(("error", str(exc)))
            except Exception as exc:
                self.events.put(("error", f"예상하지 못한 이미지 오류: {exc}"))
            finally:
                self.pipeline = None

        self.worker = threading.Thread(target=worker, daemon=True)
        self._begin_timing()
        self.worker.start()

    def _start_clean(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        if not self.clean_input_path.get() or not Path(self.clean_input_path.get()).is_file():
            messagebox.showerror("입력 영상 없음", "노이즈를 제거할 영상을 선택해 주세요.")
            return
        if not self.clean_output_path.get():
            messagebox.showerror("출력 경로 없음", "클린 영상의 출력 경로를 선택해 주세요.")
            return
        self.cancel_event.clear()
        self.progress_value.set(0)
        self.run_button.config(state="disabled")
        self.stop_button.config(state="normal")
        self.status_text.set("노이즈 제거 준비 중")
        try:
            settings = self._clean_settings()
        except ValueError:
            self._set_idle()
            messagebox.showerror("비트레이트 입력 오류", "최소 Mbps는 0 이상의 숫자로 입력하세요.")
            return

        def emit_log(message: str) -> None:
            self.events.put(("log", message))

        def emit_progress(value: float, message: str) -> None:
            self.events.put(("progress", (value, message)))

        def worker() -> None:
            try:
                self.pipeline = VideoDenoisePipeline(settings, emit_log, emit_progress, self.cancel_event)
                with processing_lock():
                    result = self.pipeline.run()
                self.events.put(('comparison_pair', (settings.input_path,str(result))))
                self.events.put(("clean_complete", str(result)))
            except PipelineCancelled as exc:
                self.events.put(("cancelled", str(exc)))
            except (PipelineError, OSError, ValueError) as exc:
                self.events.put(("error", str(exc)))
            except Exception as exc:
                self.events.put(("error", f"예상하지 못한 노이즈 제거 오류: {exc}"))
            finally:
                self.pipeline = None

        self.worker = threading.Thread(target=worker, daemon=True)
        self._begin_timing()
        self.worker.start()

    def _stop(self) -> None:
        if not (self.worker and self.worker.is_alive()):
            return
        self.status_text.set("안전하게 중지하는 중...")
        self.cancel_event.set()
        if self.pipeline:
            self.pipeline.cancel()

    def _begin_timing(self) -> None:
        self._clock_started = time.monotonic()
        self._clock_progress = 0.0
        self._clock_last_tick = -1
        self._append_log(f"작업 시작: {datetime.now().astimezone():%Y-%m-%d %H:%M:%S}")
        self._update_timing()

    def _update_timing(self) -> None:
        if self._clock_started is None:
            return
        elapsed = max(0, time.monotonic() - self._clock_started)
        if int(elapsed) == self._clock_last_tick:
            return
        self._clock_last_tick = int(elapsed)
        progress = self._clock_progress
        if elapsed >= 10 and .05 <= progress < .995:
            # Overall progress is stage-weighted, not a frame-time guarantee.
            # Explicitly label this estimate; it is revised as stages advance.
            remaining = elapsed * (1-progress) / progress
            predicted = datetime.now().astimezone() + timedelta(seconds=remaining)
            estimate = f"대략 완료 예상 {predicted:%m/%d %H:%M:%S} (단계별 편차 있음)"
        elif progress >= .995:
            estimate = "최종 저장·검증 중"
        else:
            estimate = "완료 예상 계산 중"
        self.time_text.set(f"경과 {format_duration(elapsed)}  |  {estimate}")

    def _finish_timing(self) -> None:
        if self._clock_started is None:
            return
        elapsed = max(0, time.monotonic() - self._clock_started)
        completed = self.status_text.get() == "완료"
        label = "완료 시각" if completed else "종료 시각"
        text = f"{label} {datetime.now().astimezone():%Y-%m-%d %H:%M:%S}  |  총 소요 {format_duration(elapsed)}"
        self.time_text.set(text)
        self._append_log(text)
        self._clock_started = None

    def _set_idle(self) -> None:
        self._finish_timing()
        self.run_button.config(state="normal")
        self.stop_button.config(state="disabled")

    def _install_engines(self, precision: bool = False) -> None:
        if self.install_process and self.install_process.poll() is None:
            messagebox.showinfo("설치 진행 중", "AI 엔진을 설치하고 있습니다.")
            return
        script = RESOURCE_DIR / ("setup_precision.ps1" if precision else "setup_video_ai_engines.ps1")
        if not script.exists():
            messagebox.showerror("설치 파일 없음", str(script))
            return
        if not messagebox.askyesno(
            "AI 엔진 설치",
            ("Python 3.10으로 고정밀 엔진을 설치합니다. NVIDIA 감지 시 CUDA 버전을 설치하며 수 GB가 필요합니다. 계속할까요?" if precision else "공식 GitHub 릴리스에서 AI 엔진을 내려받습니다. 계속할까요?"),
        ):
            return
        self._append_log("AI 엔진 설치를 시작합니다...")
        self.status_text.set("AI 엔진 다운로드 및 설치 중")

        def install_worker() -> None:
            try:
                self.install_process = subprocess.Popen(
                    ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                    cwd=str(APP_DIR),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                assert self.install_process.stdout is not None
                for line in self.install_process.stdout:
                    if line.strip():
                        self.events.put(("log", line.strip()))
                code = self.install_process.wait()
                self.events.put(("install_complete", code))
            except Exception as exc:
                self.events.put(("error", f"엔진 설치 실패: {exc}"))

        threading.Thread(target=install_worker, daemon=True).start()

    def _open_output_folder(self) -> None:
        if self.notebook.select() == str(self.prep_tab) and self.prep_output.get():
            output = Path(self.prep_output.get())
            target = output if self.image_selections['prep'] or Path(self.prep_input.get()).is_dir() else output.parent
        elif self.notebook.select() == str(self.denoise_image_tab) and self.denoise_image_output.get():
            output = Path(self.denoise_image_output.get())
            target = output if self.image_selections['denoise'] or Path(self.denoise_image_input.get()).is_dir() else output.parent
        elif self._is_clean_tab() and self.clean_output_path.get():
            target = Path(self.clean_output_path.get()).parent
        elif self._is_image_tab() and self.image_output_path.get():
            image_output = Path(self.image_output_path.get())
            target = image_output if self.image_selections['image'] or Path(self.image_input_path.get()).is_dir() else image_output.parent
        else:
            target = Path(self.output_path.get()).parent if self.output_path.get() else APP_DIR
        target.mkdir(parents=True, exist_ok=True)
        os.startfile(str(target))

    def _handle_file_drop(self,raw_paths,x=None,y=None,target=None):
        """Load dropped inputs only; never move files or start processing."""
        if self.worker and self.worker.is_alive():
            self.status_text.set('작업 중에는 입력을 바꾸지 않습니다. 완료 또는 중지 후 넣어주세요.')
            return False
        parent=self.prep_editor.window if target=='preparation' and self.prep_editor and not self.prep_editor.closed else self.root
        try:
            paths=[Path(raw).resolve() for raw in raw_paths]
            if not paths or any(not path.exists() for path in paths):raise ValueError('존재하는 파일 또는 폴더를 넣어주세요.')
            tab=str(self.prep_tab) if target=='preparation' else self.notebook.select()
            def kind(path):
                return 'image' if path.suffix.lower() in IMAGE_EXTENSIONS else 'video' if path.suffix.lower() in VIDEO_EXTENSIONS else None
            if tab==str(self.compare_tab):
                if len(paths)>2 or any(not path.is_file() or not kind(path) for path in paths):
                    raise ValueError('비교에는 영상 또는 이미지 파일을 1~2개 넣어주세요. 폴더는 지원하지 않습니다.')
                if len(paths)==2:
                    if kind(paths[0])!=kind(paths[1]):raise ValueError('비교에는 이미지끼리 또는 영상끼리 넣어주세요.')
                    self._set_comparison_pair(str(paths[0]),str(paths[1]))
                else:
                    widget=self.root.winfo_containing(x,y) if x is not None and y is not None else None
                    variable=self.compare_original if widget is self.compare_original_entry else self.compare_result if widget is self.compare_result_entry else self.compare_result if self.compare_original.get() else self.compare_original
                    variable.set(str(paths[0]))
                self.status_text.set('비교 파일 입력 완료 · A/B를 확인하고 비교 창 열기를 누르세요.')
                return True
            if len(paths)>1:
                key = {str(self.image_tab): 'image', str(self.denoise_image_tab): 'denoise', str(self.prep_tab): 'prep'}.get(tab)
                if key is None: raise ValueError('영상 탭에는 영상 파일 하나를 넣어주세요.')
                self._set_image_selection(key, paths)
                self.status_text.set(f'이미지 {len(self.image_selections[key])}개 입력 완료 · 출력 폴더를 확인하세요.')
                return True
            path=paths[0]
            if tab in (str(self.video_tab),str(self.clean_tab)):
                if not path.is_file() or kind(path)!='video':raise ValueError('현재 탭에는 영상 파일을 넣어주세요. 이미지는 이미지 작업 탭에서 넣습니다.')
                if tab==str(self.video_tab):self.load_external_path(str(path))
                else:
                    self.clean_input_path.set(str(path))
                    self.clean_output_path.set(str(path.with_name(f'{path.stem}_clean{self._clean_suffix()}')))
                    self.clean_info_text.set('영상 정보를 분석하는 중...')
                    def probe():
                        try:self.events.put(('clean_probe',probe_video(str(path))))
                        except Exception as exc:self.events.put(('clean_probe_error',str(exc)))
                    threading.Thread(target=probe,daemon=True).start()
            else:
                if not path.is_dir() and (not path.is_file() or kind(path)!='image'):
                    raise ValueError('현재 탭에는 이미지 파일 또는 이미지 폴더를 넣어주세요.')
                if tab==str(self.image_tab):self.load_external_path(str(path))
                elif tab==str(self.denoise_image_tab):
                    self.denoise_image_input.set(str(path));self._default_denoise_image_output()
                elif tab==str(self.prep_tab):
                    self.prep_input.set(str(path));self._default_preparation_output()
                else:raise ValueError('작업할 탭을 먼저 선택하세요.')
            self.status_text.set('드래그 입력 완료 · 출력 위치를 확인하고 처리 시작을 누르세요.')
            return True
        except (OSError,ValueError) as exc:
            messagebox.showerror('파일 드래그 입력',str(exc),parent=parent)
            return False

    def load_external_path(self, raw_path: str) -> None:
        """Load a file/folder supplied by an Explorer drag onto the EXE."""
        path = Path(raw_path.strip('"')).resolve()
        if path.is_dir():
            self.notebook.select(self.image_tab)
            self.image_input_kind.set("folder")
            self.image_input_path.set(str(path))
            self._set_default_image_output()
            count = sum(
                1
                for item in path.iterdir()
                if item.is_file()
                and item.suffix.lower() in IMAGE_EXTENSIONS
                and "_upscaled_" not in item.stem.lower()
            )
            self.image_info_text.set(f"폴더 일괄 처리: 지원 이미지 {count:,}개")
            return
        if path.suffix.lower() in IMAGE_EXTENSIONS:
            self.notebook.select(self.image_tab)
            self.image_input_kind.set("file")
            self.image_input_path.set(str(path))
            self._set_default_image_output()
            self.image_info_text.set("이미지 정보를 분석하는 중...")

            def image_probe_worker() -> None:
                try:
                    self.events.put(("image_probe", probe_image(str(path))))
                except Exception as exc:
                    self.events.put(("image_probe_error", str(exc)))

            threading.Thread(target=image_probe_worker, daemon=True).start()
            return
        self.input_path.set(str(path))
        self._set_default_output()
        self.video_info_text.set("영상 정보를 분석하는 중...")

        def video_probe_worker() -> None:
            try:
                self.events.put(("probe", probe_video(str(path))))
            except Exception as exc:
                self.events.put(("probe_error", str(exc)))

        threading.Thread(target=video_probe_worker, daemon=True).start()

    def _drain_events(self) -> None:
        while True:
            try:
                event, payload = self.events.get_nowait()
            except queue.Empty:
                break
            if event == 'comparison_install':
                if payload==0: messagebox.showinfo('플레이어 설치 완료','GPU 비교 플레이어가 준비되었습니다. 비교 창을 열어주세요.')
                else: messagebox.showerror('플레이어 설치 실패','설치 로그를 확인하세요.')
            elif event == 'comparison_pair':
                self._set_comparison_pair(*payload)
            elif event == "log":
                self._append_log(str(payload))
            elif event == "progress":
                value, message = payload  # type: ignore[misc]
                self.progress_value.set(float(value) * 100)
                self._clock_progress = max(0.0, min(1.0, float(value)))
                self._clock_last_tick = -1
                self.status_text.set(f"{message} ({float(value) * 100:.1f}%)")
            elif event == "probe":
                info = payload
                scale = SCALES[self.scale.get()]
                self.video_info_text.set(
                    f"{info.width}x{info.height} → {info.width * scale}x{info.height * scale}  |  "
                    f"{info.fps:.3f}fps  |  {format_duration(info.duration)}  |  약 {info.frame_count:,}프레임"
                )
            elif event == "probe_error":
                self.video_info_text.set(f"영상 분석 실패: {payload}")
            elif event == "clean_probe":
                info = payload
                self.clean_info_text.set(
                    f"{info.width}x{info.height} 유지  |  {info.fps:.3f}fps 유지  |  "
                    f"{format_duration(info.duration)}  |  약 {info.frame_count:,}프레임"
                )
            elif event == "clean_probe_error":
                self.clean_info_text.set(f"영상 분석 실패: {payload}")
            elif event == "image_probe":
                info = payload
                scale = SCALES[self.image_scale.get()]
                alpha = "투명도 있음" if info.has_alpha else "투명도 없음"
                self.image_info_text.set(
                    f"{info.width}x{info.height} → {info.width * scale}x{info.height * scale}  |  "
                    f"{info.codec} / {info.pixel_format}  |  {alpha}"
                )
            elif event == "image_probe_error":
                self.image_info_text.set(f"이미지 분석 실패: {payload}")
            elif event == "complete":
                self.progress_value.set(100)
                self.status_text.set("완료")
                self._append_log(f"최종 파일: {payload}")
                self._set_idle()
                messagebox.showinfo("업스케일 완료", f"영상 처리가 완료되었습니다.\n\n{payload}")
            elif event == "image_complete":
                result_data = payload
                results = result_data["results"]
                if results and result_data.get('original'):
                    self._set_comparison_pair(result_data['original'],results[0])
                self.progress_value.set(100)
                self.status_text.set("완료")
                if results:
                    self._append_log(f"생성된 이미지: {len(results):,}개")
                    for result in results[:10]:
                        self._append_log(f"  {result}")
                    if len(results) > 10:
                        self._append_log(f"  ... 외 {len(results) - 10:,}개")
                    detail = f"이미지 {len(results):,}개가 생성되었습니다."
                else:
                    detail = "새로 생성할 이미지가 없습니다. 기존 결과를 모두 건너뛰었습니다."
                self._set_idle()
                messagebox.showinfo("이미지 처리 완료", f"{detail}\n\n출력: {result_data['output']}")
            elif event == 'prep_preview':
                self.status_text.set('완료')
                self.progress_value.set(100)
                self._append_log(f'생성용 보정 미리보기: 왼쪽 원본 / 오른쪽 보정 (PNG 8비트 기준)\n{payload}')
                self._set_idle()
                try:
                    os.startfile(str(payload))
                except OSError as exc:
                    messagebox.showinfo('미리보기 파일', f'파일을 직접 열어주세요.\n{payload}\n{exc}')
            elif event == "clean_complete":
                self.progress_value.set(100)
                self.status_text.set("완료")
                self._append_log(f"클린 영상: {payload}")
                self._set_idle()
                messagebox.showinfo("노이즈 제거 완료", f"클린 영상이 생성되었습니다.\n\n{payload}")
            elif event == "cancelled":
                self.status_text.set("중지됨 — 이어하기 가능 여부는 로그를 확인하세요")
                self._append_log(str(payload))
                self._set_idle()
            elif event == "error":
                self.status_text.set("오류")
                self._append_log(str(payload))
                self._set_idle()
                messagebox.showerror("작업 오류", str(payload))
            elif event == "install_complete":
                self._refresh_engine_status()
                if int(payload) == 0:
                    self.status_text.set("AI 엔진 설치 완료")
                    self._append_log("AI 엔진 설치가 완료되었습니다.")
                    messagebox.showinfo("설치 완료", "선택한 엔진 설치가 완료되었습니다.")
                else:
                    self.status_text.set("AI 엔진 설치 실패")
                    messagebox.showerror("설치 실패", "로그를 확인해 주세요.")
        self._update_timing()
        self.root.after(100, self._drain_events)

    def _on_close(self) -> None:
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno("작업 중", "현재 작업을 중지하고 종료할까요? 스트리밍 모드는 이어하기 캐시가 없습니다."):
                return
            self._stop()
        for viewer in self.comparison_windows:
            if not viewer.closed:
                viewer.close()
        if self.prep_editor and not self.prep_editor.closed:self.prep_editor.close()
        self.root.destroy()


def main() -> None:
    # Prevent Windows DPI virtualization from scaling a native 100% video view.
    if os.name=='nt':
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except (AttributeError,OSError):
            pass
    root = Tk()
    try:
        ttk.Style().theme_use("vista")
    except Exception:
        pass
    app = VideoUpscalerApp(root)
    if len(sys.argv) > 1:
        root.after(50, lambda: app.load_external_path(sys.argv[1]))
    root.mainloop()


if __name__ == "__main__":
    main()
