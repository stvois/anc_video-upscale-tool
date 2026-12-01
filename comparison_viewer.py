"""Read-only, synchronized image/video comparisons using FFmpeg and Pillow."""
from __future__ import annotations

import json
import math
import queue
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from video_upscaler_core import IMAGE_EXTENSIONS, PipelineError, find_ffmpeg, find_ffprobe
from comparison_widgets import RangeTimeline, dark_comparison

try:
    from PIL import Image, ImageChops, ImageTk
except ImportError:
    Image = ImageChops = ImageTk = None


MODES = {'좌우 나란히': 'side', '상하 나란히': 'stack', '세로 슬라이더': 'wipe',
         '가로 슬라이더': 'horizontal', '겹치기 (불투명도)': 'overlay',
         '차이 강조 ×4': 'difference', '번갈아 보기 (0.5초)': 'blink',
         '단독 보기 (A/B)': 'original'}
SINGLE_MODE='단독 보기 (A/B)'
HIDDEN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


@dataclass(frozen=True)
class Media:
    path: str
    width: int
    height: int
    duration: float
    fps: float
    image: bool
    alpha: bool
    pixel_format: str
    codec: str
    sample_aspect: float = 1.
    bit_depth: int = 8
    time_base: float = 0.
    frame_count: int = 0

    @classmethod
    def probe(cls, path: str) -> 'Media':
        if not Path(path).is_file():
            raise PipelineError(f'파일을 찾을 수 없습니다: {path}')
        ffprobe = find_ffprobe()
        if not ffprobe or not find_ffmpeg():
            raise PipelineError('비교에 필요한 FFmpeg/ffprobe를 찾지 못했습니다.')
        result = subprocess.run([ffprobe, '-v', 'error', '-select_streams', 'v:0',
            '-show_streams', '-show_format', '-of', 'json', path],
            capture_output=True, creationflags=HIDDEN, timeout=30)
        if result.returncode:
            raise PipelineError(result.stderr.decode('utf-8', errors='replace')[-1000:])
        metadata = json.loads(result.stdout)
        if not metadata.get('streams'):
            raise PipelineError('비교 가능한 영상/이미지 스트림이 없습니다.')
        stream = metadata['streams'][0]
        image = Path(path).suffix.lower() in IMAGE_EXTENSIONS
        duration = float(stream.get('duration') or metadata.get('format', {}).get('duration') or 0)
        if not image and (not math.isfinite(duration) or duration <= 0):
            raise PipelineError('길이를 확인할 수 없는 영상은 비교할 수 없습니다.')
        try:
            fps = float(Fraction(stream.get('avg_frame_rate') or '0'))
        except (ValueError, ZeroDivisionError):
            fps = 0
        if not math.isfinite(fps) or fps<=0:fps=24
        width, height = int(stream['width']), int(stream['height'])
        try:
            sar=float(Fraction(str(stream.get('sample_aspect_ratio') or '1:1').replace(':','/')))
            if not math.isfinite(sar) or sar<=0: sar=1.
        except (ValueError,ZeroDivisionError): sar=1.
        rotation = next((float(s.get('rotation', 0)) for s in stream.get('side_data_list', [])
                         if 'rotation' in s), float(stream.get('tags', {}).get('rotate', 0)))
        if round(rotation) % 180 == 90:
            width, height = height, width
            sar=1/sar
        fmt = str(stream.get('pix_fmt', 'unknown'))
        import re
        bits=int(stream.get('bits_per_raw_sample') or 0)
        if not bits:
            match=re.search(r'(?:p|gbrap?)(9|10|12|14|16)(?:le|be)?$',fmt)
            bits=int(match.group(1)) if match else 16 if fmt.startswith(('rgb48','rgba64','bgra64','gray16','ya16')) else 10 if fmt.startswith('p010') else 8
        alpha = (fmt.startswith(('rgba', 'bgra', 'argb', 'abgr', 'gbrap', 'yuva', 'ya')) or fmt == 'pal8')
        try: time_base=float(Fraction(stream.get('time_base') or '0'))
        except (ValueError,ZeroDivisionError): time_base=0.
        if not math.isfinite(time_base) or time_base<=0:time_base=0.
        try: frame_count=int(stream.get('nb_frames') or 0)
        except ValueError: frame_count=0
        return cls(str(Path(path).resolve()), width, height, duration, fps or 24,
                   image, alpha, fmt, str(stream.get('codec_name', 'unknown')),sar,bits,time_base,frame_count)


def frame_time(media: Media,index: int) -> float:
    value=index/media.fps
    if media.time_base>0:
        value=math.floor(value/media.time_base+.5+1e-7)*media.time_base
    return value


def frame_reference(a,b,offset):
    return (a,0.) if a.fps>=b.fps else (b,-offset)


def common_range(a: Media, b: Media, offset: float) -> tuple[float, float]:
    if a.image != b.image:
        raise PipelineError('이미지끼리 또는 영상끼리 선택하세요.')
    if not math.isfinite(offset):
        raise PipelineError('결과 시차에는 유한한 초 단위 숫자를 입력하세요.')
    if a.image:
        return 0, 0
    start, limit = max(0., -offset), min(a.duration, b.duration-offset)
    if limit <= start:
        raise PipelineError('두 영상에 겹치는 시간 구간이 없습니다. 결과 시차를 확인하세요.')
    # Seeking between the final frame timestamp and EOF yields no frame.
    def last_frame(media):
        if media.time_base<=0 and not media.frame_count:return media.duration-1/media.fps
        count=media.frame_count or max(1,round(media.duration*media.fps))
        return min(media.duration-1e-9,frame_time(media,count-1))
    end = max(start, min(last_frame(a),last_frame(b)-offset))
    return start, end


def parse_time(text: str) -> float:
    """Seconds, MM:SS.fraction or HH:MM:SS.fraction; no negative times."""
    parts=text.strip().split(':')
    if not 1<=len(parts)<=3: raise ValueError('초 또는 HH:MM:SS 형식으로 입력하세요.')
    try: values=[float(p) for p in parts]
    except ValueError: raise ValueError('초 또는 HH:MM:SS 형식의 시각을 입력하세요.') from None
    if any(not math.isfinite(v) or v<0 for v in values):
        raise ValueError('0 이상의 유효한 시각을 입력하세요.')
    if len(values)>1:
        if any(not p.isdigit() for p in parts[:-1]) or values[-1]>=60:
            raise ValueError('분/시간은 정수, 초는 0~60 미만이어야 합니다.')
        if len(values)==3 and values[1]>=60: raise ValueError('분은 0~60 미만이어야 합니다.')
    result=0.
    for value in values: result=result*60+value
    return result


def clip_bounds(a: Media,b: Media,offset: float,selection=None):
    """Seekable IN/last-frame and exclusive OUT in the original A timeline."""
    start,last=common_range(a,b,offset)
    if a.image: return start,last,0.
    limit=min(a.duration,b.duration-offset)
    if selection is None: return start,last,limit
    first,out=selection
    if not all(math.isfinite(v) for v in (first,out)) or first>=out:
        raise PipelineError('OUT은 IN보다 뒤의 시각이어야 합니다.')
    if first<start-1e-6 or out>limit+1e-6:
        raise PipelineError(f'비교 가능한 원본 A 구간 {start:.6f}~{limit:.6f}초 안에서 지정하세요. B 시차도 확인하세요.')
    out=min(out,limit); first=max(first,start)
    reference,shift=frame_reference(a,b,offset)
    index=math.ceil((out-shift)*reference.fps-1e-6)-1
    candidate=frame_time(reference,index)+shift
    while candidate>=out-1e-9:
        index-=1;candidate=frame_time(reference,index)+shift
    last=min(last,candidate)
    if last<first-1e-6: raise PipelineError('구간에 최소 한 프레임이 포함되어야 합니다.')
    return first,max(first,last),out


def preview_size(media: Media, native: bool) -> tuple[int, int]:
    ratio = 1 if native else min(1., 960/media.width, 540/media.height)
    return max(1, round(media.width*ratio)), max(1, round(media.height*ratio))


def compose(a, b, mode: str, position: float = .5, blink_b: bool = False):
    """Both inputs already share one RGB canvas; no edits to source media."""
    if a.size != b.size or a.mode != 'RGB' or b.mode != 'RGB':
        raise ValueError('Comparison requires matching RGB images')
    position = max(0., min(1., position))
    w, h = a.size
    if mode == 'side':
        result = Image.new('RGB', (w*2, h)); result.paste(a); result.paste(b, (w, 0))
    elif mode == 'stack':
        result = Image.new('RGB', (w, h*2)); result.paste(a); result.paste(b, (0, h))
    elif mode in ('wipe', 'horizontal'):
        result = b.copy()
        region = (0, 0, round(w*position), h) if mode == 'wipe' else (0, 0, w, round(h*position))
        result.paste(a.crop(region), (0, 0))
    elif mode == 'overlay':
        result = Image.blend(a, b, position)
    elif mode == 'difference':
        result = ImageChops.difference(a, b).point([min(255, i*4) for i in range(256)]*3)
    elif mode == 'original' or (mode == 'blink' and not blink_b):
        result = a.copy()
    elif mode == 'result' or mode == 'blink':
        result = b.copy()
    else:
        raise ValueError(f'Unknown comparison mode: {mode}')
    return result


class PreviewSession:
    """Own all decoder processes so seeking/closing can interrupt pipe reads."""
    def __init__(self):
        self.cancelled = threading.Event()
        self.lock = threading.Lock()
        self.processes = []

    def cancel(self):
        self.cancelled.set()
        with self.lock:
            for process in self.processes:
                if process.poll() is None:
                    try:
                        process.kill()
                    except OSError:
                        pass

    def reader(self, media: Media, seconds: float, size: tuple[int, int], fps: float, play: bool):
        w, h = size
        command = [find_ffmpeg(), '-v', 'error', '-nostdin']
        if not media.image:
            command += ['-ss', f'{seconds:.9f}']
        command += ['-i', media.path, '-an', '-sn', '-dn']
        scale = (f'scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos,'
                 f'pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=white')
        if media.alpha:
            graph = (f'[0:v]{scale},format=rgba[fg];'
                     f'color=white:s={w}x{h}:r={fps},format=rgb24[bg];'
                     '[bg][fg]overlay=shortest=1:format=rgb,format=rgb24')
            graph += f',fps={fps}' if play else ''
            command += ['-filter_complex', graph]
        else:
            command += ['-vf', scale + ',format=rgb24' + (f',fps={fps}' if play else '')]
        if not play:
            command += ['-frames:v', '1']
        command += ['-threads', '2', '-f', 'rawvideo', '-pix_fmt', 'rgb24', 'pipe:1']
        with tempfile.TemporaryFile() as errors:
            with self.lock:
                if self.cancelled.is_set():
                    return
                process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors, creationflags=HIDDEN)
                self.processes.append(process)
            try:
                while not self.cancelled.is_set():
                    chunks, remaining = [], w*h*3
                    while remaining and not self.cancelled.is_set():
                        block = process.stdout.read(remaining)
                        if not block:
                            break
                        chunks.append(block); remaining -= len(block)
                    if self.cancelled.is_set():
                        return
                    if remaining:
                        if process.wait() != 0:
                            errors.seek(0)
                            raise PipelineError(errors.read().decode('utf-8', errors='replace')[-2000:])
                        return
                    yield Image.frombytes('RGB', size, b''.join(chunks))
                    if not play:
                        return
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()
                process.stdout.close()
                with self.lock:
                    self.processes.remove(process)


class ComparisonWindow:
    def __init__(self, parent, original: str, result: str):
        if Image is None:
            raise PipelineError('Python 실행판의 비교 기능은 Pillow가 필요합니다.\n'
                                'py -3 -m pip install "Pillow>=10,<13"\n포터블 EXE에는 포함되어 있습니다.')
        self.window = tk.Toplevel(parent)
        self.window.title('원본 A / 결과 B 비교')
        self.window.geometry('1180x850')
        self.window.minsize(900, 650)
        self.mode = tk.StringVar(value='세로 슬라이더')
        self.zoom = tk.StringVar(value='화면 맞춤')
        self.single_side=tk.StringVar(value='A')
        self.cpu_percent=100.
        self.cpu_pan=(0.,0.)
        self.position = tk.DoubleVar(value=50)
        self.timeline = tk.DoubleVar(value=0)
        self.seek_text = tk.StringVar(value='0.000')
        self.offset = tk.StringVar(value='0')
        self.status = tk.StringVar(value='두 파일 정보를 읽는 중…')
        self.metadata = tk.StringVar(value=f'A: {original}\nB: {result}')
        self.view_caption = tk.StringVar()
        self.playing = False
        self.closed = False
        self.loaded = False
        self.session = None
        self.version = 0
        self.events = queue.Queue()
        self.frames = None
        self.rendered = None
        self.photo = None
        self.blink_phase = None
        self.pending_render = None
        self.current = 0.
        self.active_offset = 0.
        self.clip_enabled=tk.BooleanVar(value=False)
        self.clip_loop=tk.BooleanVar(value=True)
        self.clip_in=tk.StringVar(value='0')
        self.clip_out=tk.StringVar(value='0')
        self.clip_summary=tk.StringVar(value='영상을 불러오면 비교 구간을 지정할 수 있습니다.')
        self._clip_range=None
        self._build()
        dark_comparison(self.window)
        self._install_transport_keys()
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        self.window.bind('<F11>', self._fullscreen)
        self.window.bind('<Escape>', lambda _e: self.window.attributes('-fullscreen', False))
        for key,which in (('i','in'),('I','in'),('o','out'),('O','out')):
            self.window.bind('<KeyPress-'+key+'>',lambda event,w=which:self._clip_hotkey(event,w))
        def load():
            try:
                a, b = Media.probe(original), Media.probe(result)
                common_range(a, b, 0)
                self.events.put(('loaded', (a,b)))
            except Exception as exc:
                self.events.put(('load_error', str(exc)))
        threading.Thread(target=load, daemon=True).start()
        self.tick_id=self.window.after(25, self._tick)

    def _build(self):
        outer = ttk.Frame(self.window, padding=8); outer.pack(fill='both', expand=True)
        ttk.Label(outer, textvariable=self.metadata, wraplength=1140).pack(fill='x')
        row = ttk.Frame(outer); row.pack(fill='x', pady=6)
        ttk.Label(row, text='비교 모드').pack(side='left')
        self.mode_menu=ttk.OptionMenu(row, self.mode, self.mode.get(), *MODES, command=lambda _v: self.render())
        self.mode_menu.pack(side='left', padx=5)
        self.single_button=ttk.Button(row,text='단독 보기 · A ↔ B (Tab)',command=self.switch_single)
        self.single_button.pack(side='left',padx=4)
        ttk.OptionMenu(row, self.zoom, self.zoom.get(), '화면 맞춤', '결과 100% (드래그 이동)',
                       command=self.change_zoom).pack(side='left')
        ttk.Button(row, text='비교 이미지 저장', command=self.save).pack(side='left', padx=6)
        ttk.Button(row, text='전체 화면 F11', command=self._fullscreen).pack(side='right')
        mix = ttk.Frame(outer); mix.pack(fill='x')
        ttk.Label(mix, text='슬라이더 경계 / 결과 B 불투명도').pack(side='left')
        ttk.Scale(mix, from_=0, to=100, variable=self.position,
                  command=lambda _v: self.schedule_render()).pack(side='left', fill='x', expand=True, padx=8)
        self.position_label = ttk.Label(mix, text='50%', width=5); self.position_label.pack(side='right')
        ttk.Label(outer,textvariable=self.view_caption,foreground='#2f5d80').pack(fill='x')
        ttk.Label(outer, text='A = 원본   B = 결과 · 휠: 확대/축소 · 휠 버튼: 창 맞춤 초기화 · 확대 후 드래그: 이동 · 노란 경계: 비교 비율').pack(fill='x', pady=3)
        area = ttk.Frame(outer); area.pack(fill='both', expand=True)
        self.canvas = tk.Canvas(area, background='#202226', highlightthickness=0)
        xs = ttk.Scrollbar(area, orient='horizontal', command=self.canvas.xview)
        ys = ttk.Scrollbar(area, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(xscrollcommand=xs.set, yscrollcommand=ys.set)
        self.canvas.grid(row=0, column=0, sticky='nsew'); ys.grid(row=0,column=1,sticky='ns'); xs.grid(row=1,column=0,sticky='ew')
        area.rowconfigure(0,weight=1); area.columnconfigure(0,weight=1)
        self.canvas.bind('<Configure>', lambda _e: self.schedule_render())
        self.canvas.bind('<ButtonPress-1>', self._press)
        self.canvas.bind('<B1-Motion>', self._drag)
        self.canvas.bind('<MouseWheel>',self._wheel)
        self.canvas.bind('<Button-2>',self._middle_reset)
        self.canvas.bind('<Button-4>',lambda e:self.wheel_zoom(1,e.x,e.y))
        self.canvas.bind('<Button-5>',lambda e:self.wheel_zoom(-1,e.x,e.y))
        transport = ttk.Frame(outer); transport.pack(fill='x', pady=6)
        self.prev_button = ttk.Button(transport, text='◀ 1프레임 (←)', command=lambda: self.step(-1)); self.prev_button.pack(side='left')
        self.play_button = ttk.Button(transport, text='재생', command=self.toggle_play); self.play_button.pack(side='left',padx=5)
        self.next_button = ttk.Button(transport, text='1프레임 (→) ▶', command=lambda: self.step(1)); self.next_button.pack(side='left')
        ttk.Label(transport,text='원본 시각(초)').pack(side='left',padx=(12,3))
        self.seek_entry=ttk.Entry(transport,textvariable=self.seek_text,width=10); self.seek_entry.pack(side='left')
        self.seek_entry.bind('<Return>',lambda _e:self.seek())
        self.seek_button=ttk.Button(transport,text='이동',command=self.seek); self.seek_button.pack(side='left')
        ttk.Label(transport,text='결과 B 시차(초)').pack(side='left',padx=(12,3))
        self.offset_entry=ttk.Entry(transport,textvariable=self.offset,width=8); self.offset_entry.pack(side='left')
        self.offset_entry.bind('<Return>',lambda _e:self.seek())
        ttk.Label(transport,text='Space: 재생 / 정지').pack(side='right',padx=5)
        clip=ttk.LabelFrame(outer,text='비교 구간 · A 원본 시각',padding=5); clip.pack(fill='x',pady=(0,4))
        row=ttk.Frame(clip); row.pack(fill='x')
        self.clip_controls=[]
        for title,variable,which in (('IN',self.clip_in,'in'),('OUT',self.clip_out,'out')):
            ttk.Label(row,text=title).pack(side='left',padx=(5,3))
            entry=ttk.Entry(row,textvariable=variable,width=15); entry.pack(side='left')
            entry.bind('<Return>',lambda _e:self.apply_clip())
            button=ttk.Button(row,text='현재 → '+title+(' (I)' if which=='in' else ' (O)'),command=lambda w=which:self.mark_clip(w)); button.pack(side='left',padx=4)
            self.clip_controls.extend((entry,button))
        for title,callback in (('구간 적용',self.apply_clip),('전체 구간',self.clear_clip)):
            button=ttk.Button(row,text=title,command=callback);button.pack(side='left',padx=3);self.clip_controls.append(button)
        options=ttk.Frame(clip);options.pack(fill='x',pady=(3,0))
        for title,variable,callback in (('구간 제한',self.clip_enabled,self.toggle_clip),('구간 반복',self.clip_loop,self.change_clip_loop)):
            check=ttk.Checkbutton(options,text=title,variable=variable,command=callback)
            check.pack(side='left',padx=4);self.clip_controls.append(check)
        ttk.Label(options,textvariable=self.clip_summary).pack(side='left',padx=8)
        ttk.Label(clip,text='초 또는 HH:MM:SS.mmm · IN 포함 / OUT 미포함 · 현재→OUT은 현재 프레임 끝으로 지정',foreground='#666666').pack(anchor='w',pady=(2,0))
        for control in self.clip_controls:control.configure(state='disabled')
        self.time_scale = RangeTimeline(outer,self)
        self.time_scale.pack(fill='x')
        ttk.Label(outer,textvariable=self.status).pack(fill='x')
        ttk.Label(outer,text='표시: 8비트 RGB 미리보기 · 무음 재생 최대 15fps · 원본은 결과 해상도에 맞춰 Lanczos 확대 · 비율이 다르면 흰 여백\nHDR 색 정확도·10비트 밴딩 판정용이 아닙니다. 100% 보기는 미리보기 축소를 해제하므로 고해상도 영상에서 느릴 수 있습니다.',foreground='#666666').pack(fill='x',pady=(4,0))

    def _fullscreen(self, _event=None):
        self.window.attributes('-fullscreen', not self.window.attributes('-fullscreen'))

    def comparison_mode(self):
        return ('original' if self.single_side.get()=='A' else 'result') if self.mode.get()==SINGLE_MODE else MODES[self.mode.get()]

    def _single_caption(self):
        active=self.mode.get()==SINGLE_MODE
        side=self.single_side.get()
        self.single_button.configure(text=f'{side} 보는 중 → {"B" if side=="A" else "A"} 보기 (Tab)' if active else '단독 보기 · A ↔ B (Tab)')
        return ('원본 A' if side=='A' else '결과 B')+'만 보기'

    def switch_single(self):
        if self.mode.get()==SINGLE_MODE:self.single_side.set('B' if self.single_side.get()=='A' else 'A')
        else:self.mode.set(SINGLE_MODE)
        self.render()

    def _wheel(self,event):
        self.wheel_zoom(event.delta/120,event.x,event.y)
        return 'break'

    def change_zoom(self,_value=None):
        self.cpu_pan=(0.,0.)
        self.start(self.current,self.playing,offset_override=self.active_offset)

    def reset_view(self):
        if not self.loaded:return
        self.cpu_percent=100.;self.cpu_pan=(0.,0.)
        self.cpu_divider_drag=False
        self.zoom.set('화면 맞춤');self.render()

    def _middle_reset(self,_event=None):
        self.reset_view()
        return 'break'

    def _cpu_view(self):
        mode=self.comparison_mode()
        w=self.b.width*(2 if mode=='side' else 1)
        h=self.b.height*(2 if mode=='stack' else 1)
        if self.zoom.get()=='화면 맞춤':
            percent=100*min(max(1,self.canvas.winfo_width())/w,max(1,self.canvas.winfo_height())/h)
            pan=(0.,0.)
        else:
            percent=self.cpu_percent if self.zoom.get()=='직접 배율' else 100.
            pan=self.cpu_pan
        return w*percent/100,h*percent/100,percent,pan

    def wheel_zoom(self,steps,x,y):
        if not self.loaded or not steps:return
        w,h,percent,(px,py)=self._cpu_view()
        new=max(1.,min(1600.,percent*1.1**max(-20,min(20,steps))))
        factor=new/percent
        self.cpu_pan=(max(-10,min(10,px+(x-self.canvas.winfo_width()/2)*(1/(w*factor)-1/w))),
                      max(-10,min(10,py+(y-self.canvas.winfo_height()/2)*(1/(h*factor)-1/h))))
        reload=self.zoom.get()=='화면 맞춤'
        self.cpu_percent=new;self.zoom.set('직접 배율')
        self.render()
        if reload:self.start(self.current,self.playing,offset_override=self.active_offset)

    def _install_transport_keys(self):
        # Run before widget/class bindings, including Entry, Scale and Button.
        # A toplevel binding alone runs after those and may never see the key.
        self.transport_tag='ComparisonTransport'+str(self.window)
        self.transport_pressed=set()
        self.transport_bindings=[]
        def bind(sequence,callback):
            command=self.window.bind_class(self.transport_tag,sequence,callback)
            self.transport_bindings.append((sequence,command))
        for key,action in (('space','play'),('Left','previous'),('Right','next'),('Tab','switch')):
            bind('<KeyPress-'+key+'>',lambda event,a=action:self._transport_key(event,a))
            bind('<KeyRelease-'+key+'>',lambda event,a=action:self._transport_release(a))
        bind('<FocusOut>',lambda _e:self.transport_pressed.clear())
        def install(widget):
            widget.bindtags((self.transport_tag,)+widget.bindtags())
            for child in widget.winfo_children():install(child)
        install(self.window)

    def _transport_action(self,action):
        if self.closed or not self.loaded:return
        if action=='switch':self.switch_single();return
        if action=='reset':self.reset_view();return
        if self.a.image:return
        if action=='play':self.toggle_play()
        elif action=='previous':self.step(-1)
        elif action=='next':self.step(1)

    def _transport_key(self,event,action):
        if action not in ('play','switch') or action not in self.transport_pressed:self._transport_action(action)
        if action in ('play','switch'):self.transport_pressed.add(action)
        return 'break'

    def _transport_release(self,action,consume=True):
        self.transport_pressed.discard(action)
        return 'break' if consume else None

    def _press(self, event):
        if not self.frames:return
        self.cpu_drag_origin=(event.x,event.y,*self._cpu_view()[3])
        mode=self.comparison_mode()
        x,y,w,h=self.display_box
        near=(mode=='wipe' and abs(event.x-(x+w*self.position.get()/100))<=12 or
              mode=='horizontal' and abs(event.y-(y+h*self.position.get()/100))<=12)
        self.cpu_divider_drag=mode in ('wipe','horizontal') and (self.zoom.get()=='화면 맞춤' or near)
        if self.cpu_divider_drag:self._drag(event)

    def _drag(self, event):
        if self.frames and getattr(self,'cpu_divider_drag',False):
            x,y,w,h = self.display_box
            ratio = (event.x-x)/w if self.comparison_mode()=='wipe' else (event.y-y)/h
            self.position.set(max(0,min(100,ratio*100))); self.schedule_render()
        elif self.zoom.get()!='화면 맞춤' and hasattr(self,'cpu_drag_origin'):
            x,y,px,py=self.cpu_drag_origin
            w,h,*_=self._cpu_view()
            self.cpu_pan=(max(-10,min(10,px+(event.x-x)/w)),max(-10,min(10,py+(event.y-y)/h)))
            self.schedule_render()

    def schedule_render(self):
        if not self.closed and self.pending_render is None:
            self.pending_render=self.window.after(25,self._scheduled_render)

    def _scheduled_render(self):
        self.pending_render=None
        self.render()

    def render(self):
        if self.closed or self.frames is None:
            return
        mode=self.comparison_mode()
        single_caption=self._single_caption()
        self.position_label.configure(text=f'{self.position.get():.0f}%')
        blink_b=int(time.monotonic()*2)%2==1
        self.blink_phase=blink_b
        self.view_caption.set(('현재 B 결과' if blink_b else '현재 A 원본') if mode=='blink' else single_caption if self.mode.get()==SINGLE_MODE else self.mode.get())
        result=compose(*self.frames,mode,self.position.get()/100,blink_b)
        cw,ch=max(1,self.canvas.winfo_width()),max(1,self.canvas.winfo_height())
        w,h,_,(px,py)=self._cpu_view()
        x,y=(cw-w)/2+px*w,(ch-h)/2+py*h
        self.display_box=(x,y,w,h)
        # Resample only the visible viewport, even at 1600% zoom.
        visible=Image.new('RGB',(cw,ch),'#202226')
        left,top=max(0,math.ceil(x)),max(0,math.ceil(y))
        right,bottom=min(cw,math.floor(x+w)),min(ch,math.floor(y+h))
        if right>left and bottom>top:
            box=(max(0,(left-x)/w*result.width),max(0,(top-y)/h*result.height),
                 min(result.width,(right-x)/w*result.width),min(result.height,(bottom-y)/h*result.height))
            visible.paste(result.resize((right-left,bottom-top),Image.Resampling.LANCZOS,box=box),(left,top))
        self.rendered=visible
        self.photo=ImageTk.PhotoImage(visible,master=self.window)
        self.canvas.delete('all'); self.canvas.create_image(0,0,image=self.photo,anchor='nw')
        self.canvas.configure(scrollregion=(0,0,cw,ch))
        if mode in ('wipe','horizontal'):
            fraction=self.position.get()/100
            if mode=='wipe':
                line=(x+w*fraction,y,x+w*fraction,y+h)
            else:
                line=(x,y+h*fraction,x+w,y+h*fraction)
            self.canvas.create_line(*line,fill='#ffcf40',width=2)

    def seek(self):
        try:
            position=float(self.seek_text.get())
            if not math.isfinite(position):
                raise ValueError()
        except ValueError:
            messagebox.showerror('시각 오류','유효한 초 단위 숫자를 입력하세요.',parent=self.window); return
        self.start(position,False)

    def _clip_defaults(self):
        if self.a.image:
            self.clip_summary.set('이미지는 구간 설정을 사용하지 않습니다.')
            for control in self.clip_controls: control.configure(state='disabled')
            return
        first,last,out=clip_bounds(self.a,self.b,self.active_offset)
        for control in self.clip_controls:control.configure(state='normal')
        self.clip_in.set(self._time_text(first));self.clip_out.set(self._time_text(out))
        self.clip_summary.set(f'전체 {first:.3f}~{out:.3f}초')

    @staticmethod
    def _time_text(value):
        return f'{value:.9f}'.rstrip('0').rstrip('.') or '0'

    def _snap_mark(self,value):
        reference,shift=frame_reference(self.a,self.b,self.active_offset)
        index=round((value-shift)*reference.fps)
        nominal=index/reference.fps+shift
        tolerance=max(1e-5,reference.time_base*.51)
        return frame_time(reference,index)+shift if abs(value-nominal)<=tolerance else value

    def comparison_bounds(self,offset):
        return clip_bounds(self.a,self.b,offset,self._clip_range)

    def _clip_description(self):
        if self._clip_range is None:return '전체 구간'
        first,out=self._clip_range
        return f'IN {first:.3f} / OUT {out:.3f}초'+(' · 반복' if self.clip_loop.get() else ' · OUT에서 정지')

    def apply_clip(self):
        if not self.loaded or self.a.image:return
        previous=self._clip_range
        try:
            first=self._snap_mark(parse_time(self.clip_in.get()))
            out=self._snap_mark(parse_time(self.clip_out.get()))
            first,last,out=clip_bounds(self.a,self.b,self.active_offset,(first,out))
        except (ValueError,PipelineError) as exc:
            self.clip_enabled.set(previous is not None)
            messagebox.showerror('인·아웃 구간 오류',str(exc),parent=self.window);return
        self._clip_range=(first,out);self.clip_enabled.set(True)
        self.clip_in.set(self._time_text(first));self.clip_out.set(self._time_text(out))
        self.clip_summary.set(self._clip_description())
        self.start(self.current,self.playing,offset_override=self.active_offset)

    def mark_clip(self,which,timestamp=None):
        if not self.loaded or self.a.image:return
        value=self._snap_mark(self.current if timestamp is None else timestamp)
        if which=='out':
            reference,shift=frame_reference(self.a,self.b,self.active_offset)
            index=round((value-shift)*reference.fps)
            boundary=frame_time(reference,index)+shift
            if abs(value-boundary)<=max(1e-5,reference.time_base*.51):
                value=frame_time(reference,index+1)+shift
            else:value+=1/reference.fps
            value=min(value,min(self.a.duration,self.b.duration-self.active_offset))
        (self.clip_in if which=='in' else self.clip_out).set(self._time_text(value))
        self.apply_clip()

    def _clip_hotkey(self,event,which):
        if event.widget.winfo_class() in ('Entry','TEntry','Text','TCombobox','Spinbox','TSpinbox','Menu'):
            return
        self.mark_clip(which)
        return 'break'

    def clear_clip(self):
        if not self.loaded or self.a.image:return
        self._clip_range=None;self.clip_enabled.set(False);self._clip_defaults()
        self.start(self.current,self.playing,offset_override=self.active_offset)

    def toggle_clip(self):
        if self.clip_enabled.get():self.apply_clip()
        else:
            self._clip_range=None;self.clip_summary.set('전체 구간')
            self.start(self.current,self.playing,offset_override=self.active_offset)

    def change_clip_loop(self):
        if self._clip_range is not None:
            self.clip_summary.set(self._clip_description())
            self.start(self.current,self.playing,offset_override=self.active_offset)

    def step(self, direction):
        if self.loaded:
            self.start(self.current+direction/self.a.fps,False)

    def toggle_play(self):
        if not self.loaded or self.a.image:
            return
        if self.playing:
            self.playing=False
            if self.session: self.session.cancel()
            self.version+=1
            self.play_button.configure(text='재생')
        else:
            self.start(self.start_time if self.current>=self.end_time-.01 else self.current,True)

    def start(self, seconds, play=False,offset_override=None):
        if not self.loaded or self.closed:
            return
        try:
            offset=float(self.offset.get()) if offset_override is None else offset_override
            start,end,_=self.comparison_bounds(offset)
        except (ValueError,PipelineError) as exc:
            messagebox.showerror('시차 오류',str(exc),parent=self.window); return
        self.start_time,self.end_time=start,end
        self.time_scale.configure(from_=start,to=max(start+.001,end))
        seconds=max(start,min(end,seconds))
        offset_changed=offset!=self.active_offset
        self.active_offset=offset
        if offset_changed and self._clip_range is None:self._clip_defaults()
        self.playing=bool(play and not self.a.image)
        self.play_button.configure(text='일시정지' if self.playing else '재생')
        if self.session: self.session.cancel()
        self.session=PreviewSession(); session=self.session
        self.version+=1; version=self.version
        size=preview_size(self.b,self.zoom.get()!='화면 맞춤')
        fps=min(15.,self.a.fps,self.b.fps)
        playing=self.playing
        self.status.set(f'{seconds:.3f}초 프레임 읽는 중…')
        def decode():
            left=session.reader(self.a,seconds,size,fps,playing)
            right=session.reader(self.b,seconds+offset,size,fps,playing)
            try:
                started=None
                produced=False
                for index,(a,b) in enumerate(zip(left,right)):
                    timestamp=seconds+index/fps
                    if timestamp>end+.0001 or session.cancelled.is_set(): break
                    if started is None: started=time.monotonic()
                    if playing and session.cancelled.wait(max(0,started+index/fps-time.monotonic())): break
                    produced=True
                    self.events.put(('frame',(version,timestamp,a,b)))
                    # Bound memory if the UI cannot keep up (especially at 100%).
                    while self.events.qsize()>2 and not session.cancelled.wait(.01): pass
                if not produced and not session.cancelled.is_set():
                    raise PipelineError('이 시각에서 프레임을 읽지 못했습니다. 다른 시각을 선택하세요.')
                self.events.put(('ended',version))
            except Exception as exc:
                if not session.cancelled.is_set(): self.events.put(('error',(version,str(exc))))
            finally:
                left.close(); right.close()
                if self.closed:
                    self._discard_events()
        threading.Thread(target=decode,daemon=True).start()

    def _tick(self):
        if self.closed: return
        changed=False
        while True:
            try: event,payload=self.events.get_nowait()
            except queue.Empty: break
            if event=='loaded':
                self.a,self.b=payload; self.loaded=True
                self.metadata.set(f'A 원본: {Path(self.a.path).name} · {self.a.width}×{self.a.height} · {self.a.codec}/{self.a.pixel_format}\n'
                                  f'B 결과: {Path(self.b.path).name} · {self.b.width}×{self.b.height} · {self.b.codec}/{self.b.pixel_format}')
                if self.a.image:
                    for control in (self.prev_button,self.next_button,self.play_button,self.seek_button,
                                    self.seek_entry,self.offset_entry,self.time_scale): control.configure(state='disabled')
                self._clip_defaults()
                self.start(0)
            elif event=='load_error':
                self.status.set('파일을 읽지 못했습니다.')
                messagebox.showerror('비교 오류',payload,parent=self.window)
            elif event=='frame' and payload[0]==self.version:
                _,timestamp,a,b=payload; self.frames=(a,b); self.current=timestamp
                self.timeline.set(timestamp); self.seek_text.set(f'{timestamp:.3f}')
                self.status.set(f'A {timestamp:.3f}초 / B {timestamp+self.active_offset:.3f}초 · 공통 구간 {self.start_time:.3f}~{self.end_time:.3f}초'
                                if not self.a.image else '이미지 비교 · 원본 크기는 유지되며 비교 화면에서만 크기를 맞춥니다.')
                changed=True
            elif event=='ended' and payload==self.version:
                was_playing=self.playing
                self.playing=False; self.play_button.configure(text='재생')
                if was_playing and self._clip_range is not None:
                    if self.clip_loop.get():self.start(self.start_time,True)
                    elif self.current<self.end_time-1e-6:self.start(self.end_time,False)
            elif event=='error' and payload[0]==self.version:
                self.playing=False; self.play_button.configure(text='재생'); self.status.set('프레임 읽기 실패')
                messagebox.showerror('비교 오류',payload[1],parent=self.window)
        if changed or (self.frames and self.comparison_mode()=='blink' and
                       self.blink_phase != (int(time.monotonic()*2)%2==1)):
            self.render()
        self.tick_id=self.window.after(getattr(self,'tick_interval',50),self._tick)

    def save(self):
        if self.rendered is None: return
        snapshot=self.rendered.copy()
        path=filedialog.asksaveasfilename(parent=self.window,title='현재 비교 화면 저장',
            defaultextension='.png',initialfile=f'compare_{self.comparison_mode()}_{self.current:.3f}s.png',
            filetypes=[('PNG','*.png')])
        if path:
            try:
                resolved=Path(path).resolve()
                if resolved in (Path(self.a.path),Path(self.b.path)):
                    raise PipelineError('원본/결과 파일을 덮어쓸 수 없습니다. 다른 경로를 선택하세요.')
                snapshot.save(path,format='PNG')
                self.status.set(f'비교 이미지 저장 완료: {path}')
            except (OSError,PipelineError) as exc:
                messagebox.showerror('저장 오류',str(exc),parent=self.window)

    def _discard_events(self):
        while True:
            try: self.events.get_nowait()
            except queue.Empty: return

    def close(self):
        self.closed=True
        for sequence,command in self.transport_bindings:
            self.window.unbind_class(self.transport_tag,sequence)
            self.window.tk.deletecommand(command)
        self.transport_bindings=[]
        for timer in (self.tick_id,self.pending_render):
            if timer is not None:
                self.window.after_cancel(timer)
        if self.session: self.session.cancel()
        self._discard_events()
        self.frames=None; self.rendered=None; self.photo=None
        self.window.destroy()
