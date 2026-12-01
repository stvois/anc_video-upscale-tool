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

try:
    from PIL import Image, ImageChops, ImageTk
except ImportError:
    Image = ImageChops = ImageTk = None


MODES = {'좌우 나란히': 'side', '상하 나란히': 'stack', '세로 슬라이더': 'wipe',
         '가로 슬라이더': 'horizontal', '겹치기 (불투명도)': 'overlay',
         '차이 강조 ×4': 'difference', '번갈아 보기 (0.5초)': 'blink',
         '원본 A만': 'original', '결과 B만': 'result'}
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
        return cls(str(Path(path).resolve()), width, height, duration, fps or 24,
                   image, alpha, fmt, str(stream.get('codec_name', 'unknown')),sar,bits)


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
    end = max(start, min(a.duration-1/a.fps, b.duration-offset-1/b.fps))
    return start, end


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
        self._build()
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        self.window.bind('<F11>', self._fullscreen)
        self.window.bind('<Escape>', lambda _e: self.window.attributes('-fullscreen', False))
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
        ttk.OptionMenu(row, self.mode, self.mode.get(), *MODES, command=lambda _v: self.render()).pack(side='left', padx=5)
        ttk.OptionMenu(row, self.zoom, self.zoom.get(), '화면 맞춤', '결과 100% (드래그 이동)',
                       command=lambda _v: self.start(self.current, self.playing)).pack(side='left')
        ttk.Button(row, text='비교 이미지 저장', command=self.save).pack(side='left', padx=6)
        ttk.Button(row, text='전체 화면 F11', command=self._fullscreen).pack(side='right')
        mix = ttk.Frame(outer); mix.pack(fill='x')
        ttk.Label(mix, text='슬라이더 경계 / 결과 B 불투명도').pack(side='left')
        ttk.Scale(mix, from_=0, to=100, variable=self.position,
                  command=lambda _v: self.schedule_render()).pack(side='left', fill='x', expand=True, padx=8)
        self.position_label = ttk.Label(mix, text='50%', width=5); self.position_label.pack(side='right')
        ttk.Label(outer,textvariable=self.view_caption,foreground='#2f5d80').pack(fill='x')
        ttk.Label(outer, text='A = 원본 (왼쪽/위)   B = 결과 (오른쪽/아래) · 슬라이더 화면을 드래그하여 경계 조절 · 100% 보기에서는 드래그로 화면 이동').pack(fill='x', pady=3)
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
        transport = ttk.Frame(outer); transport.pack(fill='x', pady=6)
        self.prev_button = ttk.Button(transport, text='◀ 1프레임', command=lambda: self.step(-1)); self.prev_button.pack(side='left')
        self.play_button = ttk.Button(transport, text='재생', command=self.toggle_play); self.play_button.pack(side='left',padx=5)
        self.next_button = ttk.Button(transport, text='1프레임 ▶', command=lambda: self.step(1)); self.next_button.pack(side='left')
        ttk.Label(transport,text='원본 시각(초)').pack(side='left',padx=(12,3))
        self.seek_entry=ttk.Entry(transport,textvariable=self.seek_text,width=10); self.seek_entry.pack(side='left')
        self.seek_entry.bind('<Return>',lambda _e:self.seek())
        self.seek_button=ttk.Button(transport,text='이동',command=self.seek); self.seek_button.pack(side='left')
        ttk.Label(transport,text='결과 B 시차(초)').pack(side='left',padx=(12,3))
        self.offset_entry=ttk.Entry(transport,textvariable=self.offset,width=8); self.offset_entry.pack(side='left')
        self.offset_entry.bind('<Return>',lambda _e:self.seek())
        self.time_scale = ttk.Scale(outer, from_=0, to=1, variable=self.timeline)
        self.time_scale.pack(fill='x')
        self.time_scale.bind('<ButtonRelease-1>',lambda _e:self.start(self.timeline.get(),False))
        self.time_scale.bind('<KeyRelease>',lambda _e:self.start(self.timeline.get(),False))
        ttk.Label(outer,textvariable=self.status).pack(fill='x')
        ttk.Label(outer,text='표시: 8비트 RGB 미리보기 · 무음 재생 최대 15fps · 원본은 결과 해상도에 맞춰 Lanczos 확대 · 비율이 다르면 흰 여백\nHDR 색 정확도·10비트 밴딩 판정용이 아닙니다. 100% 보기는 미리보기 축소를 해제하므로 고해상도 영상에서 느릴 수 있습니다.',foreground='#666666').pack(fill='x',pady=(4,0))

    def _fullscreen(self, _event=None):
        self.window.attributes('-fullscreen', not self.window.attributes('-fullscreen'))

    def _press(self, event):
        self.canvas.scan_mark(event.x,event.y)
        self._drag(event)

    def _drag(self, event):
        if self.zoom.get() != '화면 맞춤':
            self.canvas.scan_dragto(event.x,event.y,gain=1)
        elif self.frames and MODES[self.mode.get()] in ('wipe','horizontal'):
            x,y,w,h = self.display_box
            ratio = (event.x-x)/w if MODES[self.mode.get()]=='wipe' else (event.y-y)/h
            self.position.set(max(0,min(100,ratio*100))); self.schedule_render()

    def schedule_render(self):
        if not self.closed and self.pending_render is None:
            self.pending_render=self.window.after(25,self._scheduled_render)

    def _scheduled_render(self):
        self.pending_render=None
        self.render()

    def render(self):
        if self.closed or self.frames is None:
            return
        mode=MODES[self.mode.get()]
        self.position_label.configure(text=f'{self.position.get():.0f}%')
        blink_b=int(time.monotonic()*2)%2==1
        self.blink_phase=blink_b
        self.view_caption.set(('현재 B 결과' if blink_b else '현재 A 원본') if mode=='blink' else self.mode.get())
        result=compose(*self.frames,mode,self.position.get()/100,blink_b)
        if self.zoom.get()=='화면 맞춤':
            result.thumbnail((max(1,self.canvas.winfo_width()-8),max(1,self.canvas.winfo_height()-8)),Image.Resampling.LANCZOS)
        self.rendered=result
        self.photo=ImageTk.PhotoImage(result,master=self.window)
        cw,ch=self.canvas.winfo_width(),self.canvas.winfo_height()
        x,y=max(0,(cw-result.width)//2),max(0,(ch-result.height)//2)
        self.display_box=(x,y,result.width,result.height)
        self.canvas.delete('all'); self.canvas.create_image(x,y,image=self.photo,anchor='nw')
        self.canvas.configure(scrollregion=(0,0,max(cw,result.width),max(ch,result.height)))
        if mode in ('wipe','horizontal'):
            fraction=self.position.get()/100
            if mode=='wipe':
                line=(x+result.width*fraction,y,x+result.width*fraction,y+result.height)
            else:
                line=(x,y+result.height*fraction,x+result.width,y+result.height*fraction)
            self.canvas.create_line(*line,fill='#ffcf40',width=2)

    def seek(self):
        try:
            position=float(self.seek_text.get())
            if not math.isfinite(position):
                raise ValueError()
        except ValueError:
            messagebox.showerror('시각 오류','유효한 초 단위 숫자를 입력하세요.',parent=self.window); return
        self.start(position,False)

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

    def start(self, seconds, play=False):
        if not self.loaded or self.closed:
            return
        try:
            offset=float(self.offset.get())
            start,end=common_range(self.a,self.b,offset)
        except (ValueError,PipelineError) as exc:
            messagebox.showerror('시차 오류',str(exc),parent=self.window); return
        self.start_time,self.end_time=start,end
        self.time_scale.configure(from_=start,to=max(start+.001,end))
        seconds=max(start,min(end,seconds))
        self.active_offset=offset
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
                self.playing=False; self.play_button.configure(text='재생')
            elif event=='error' and payload[0]==self.version:
                self.playing=False; self.play_button.configure(text='재생'); self.status.set('프레임 읽기 실패')
                messagebox.showerror('비교 오류',payload[1],parent=self.window)
        if changed or (self.frames and MODES[self.mode.get()]=='blink' and
                       self.blink_phase != (int(time.monotonic()*2)%2==1)):
            self.render()
        self.tick_id=self.window.after(getattr(self,'tick_interval',50),self._tick)

    def save(self):
        if self.rendered is None: return
        snapshot=self.rendered.copy()
        path=filedialog.asksaveasfilename(parent=self.window,title='현재 비교 화면 저장',
            defaultextension='.png',initialfile=f'compare_{MODES[self.mode.get()]}_{self.current:.3f}s.png',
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
        for timer in (self.tick_id,self.pending_render):
            if timer is not None:
                self.window.after_cancel(timer)
        if self.session: self.session.cancel()
        self._discard_events()
        self.frames=None; self.rendered=None; self.photo=None
        self.window.destroy()
