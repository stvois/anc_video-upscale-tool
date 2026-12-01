"""Native D3D11 comparison: high-bit-depth filters -> GPU RGB10 swapchain.

No frames pass through Pillow/Tk PhotoImage. mpv owns decoding and rendering.
Display hardware/OS settings still determine the physical monitor bit depth.
"""
from __future__ import annotations

import json
import math
import os
import queue
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from tkinter import StringVar, ttk, filedialog, messagebox

from comparison_viewer import ComparisonWindow, MODES, HIDDEN, common_range
from video_upscaler_core import (APP_DIR, RESOURCE_DIR, USER_DATA_DIR, PipelineError,
    ImageUpscalePipeline, ImageUpscaleSettings, find_ffmpeg, PipelineCancelled)

OUTPUT_MODES=('자동 (소스 기준)','8비트 RGB','10비트 RGB','16비트 Float 버퍼')
SHADER_MODES={mode:index for index,mode in enumerate(('side','stack','wipe','horizontal','overlay','difference','blink','original','result'))}


def output_format(selection,bits):
    if selection==OUTPUT_MODES[0]: return 'rgb10_a2' if bits>=10 else 'rgba8'
    return {OUTPUT_MODES[1]:'rgba8',OUTPUT_MODES[2]:'rgb10_a2',OUTPUT_MODES[3]:'rgba16f'}[selection]


def packing_for_size(width,height):
    # 8K wide results fit D3D11's 16K texture limit when packed vertically.
    return 'stack' if width*2>16384 and height*2<=16384 else 'side'


def find_mpv():
    for root in (APP_DIR/'tools/mpv', USER_DATA_DIR/'tools/mpv'):
        if (root/'mpv.exe').is_file(): return str(root/'mpv.exe')
    return ''


def number(text, minimum, maximum):
    value=float(text)
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(f'{minimum}~{maximum} 범위의 숫자를 입력하세요.')
    return value


def aspect_ratio(text):
    if text=='원본': return None
    values=text.replace('/',':').split(':')
    value=number(values[0],.001,10000)
    if len(values)==2: value/=number(values[1],.001,10000)
    elif len(values)!=1: raise ValueError('비율은 16:9 또는 2.35처럼 입력하세요.')
    if not .05 <= value <= 20: raise ValueError('화면 비율은 0.05~20 범위여야 합니다.')
    return value


def divider_geometry(mode, dimensions, position):
    if mode not in ('wipe','horizontal'): return None
    w,h=dimensions.get('w',0),dimensions.get('h',0)
    if w<=0 or h<=0: return None
    left,top=dimensions.get('ml',0),dimensions.get('mt',0)
    right,bottom=w-dimensions.get('mr',0),h-dimensions.get('mb',0)
    p=max(0,min(1,position))
    axis=left+(right-left)*p if mode=='wipe' else top+(bottom-top)*p
    if mode=='wipe': return axis,max(0,top),min(h,bottom),w,h
    return axis,max(0,left),min(w,right),w,h


def divider_ass(mode,dimensions,position):
    geometry=divider_geometry(mode,dimensions,position)
    if geometry is None: return ''
    axis,start,end,w,h=geometry
    limit=w if mode=='wipe' else h
    if axis<0 or axis>limit or end<=start: return ''
    axis=max(2,min(limit-2,axis))
    if mode=='wipe':
        x,y=axis,(start+end)/2
        line=[(axis-1,start),(axis+1,start),(axis+1,end),(axis-1,end)]
    else:
        x,y=(start+end)/2,axis
        line=[(start,axis-1),(end,axis-1),(end,axis+1),(start,axis+1)]
    diamond=[(x,y-13),(x+13,y),(x,y+13),(x-13,y)]
    def polygon(points):
        return 'm '+' l '.join(f'{px:.2f} {py:.2f}' for px,py in points)
    style=r'{\an7\pos(0,0)\bord1.5\shad0\1c&H40CFFF&\3c&H000000&\p1}'
    return style+polygon(line)+r'{\p0}'+'\n'+style+polygon(diamond)+r'{\p0}'


def filter_graph(mode, width, height, position=.5, offset=0, alpha=False, matte=False):
    """Keep RGB at 16-bit throughout composition; never insert rgb24/yuv420p."""
    w,h=int(width),int(height)
    if w<1 or h<1: raise ValueError('Invalid comparison size')
    p=max(0.,min(1.,float(position)))
    pixel_format='gbrap16le' if alpha else 'gbrp16le'
    flatten=''
    if alpha and (mode=='difference' or matte):
        expression=lambda channel:f'{channel}(X,Y)*alpha(X,Y)/65535+65535-alpha(X,Y)'
        flatten=("geq=r='"+expression('r')+"':g='"+expression('g')+"':b='"+expression('b')+"':a=65535,format=gbrp16le,")
    base=(f'format={pixel_format},{flatten}scale={w}:{h}:force_original_aspect_ratio=decrease:reset_sar=1:flags=lanczos,'
          f'pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=white,setsar=1')
    a=f'[vid1]{base}'
    b=f'[vid2]setpts=PTS-({offset:.9f})/TB,{base}'
    if mode=='original' or (mode in ('wipe','horizontal') and p>=1): return a+'[vo]'
    if mode=='result' or (mode in ('wipe','horizontal') and p<=0): return b+'[vo]'
    graph=a+'[a];'+b+'[b];'
    if mode=='side': return graph+'[a][b]hstack=shortest=1[vo]'
    if mode=='stack': return graph+'[a][b]vstack=shortest=1[vo]'
    if mode=='wipe':
        split=max(1,min(w-1,round(w*p)))
        if w==1: return a+'[vo]'
        return graph+f'[a]crop={split}:{h}:0:0[aa];[b]crop={w-split}:{h}:{split}:0[bb];[aa][bb]hstack=shortest=1[vo]'
    if mode=='horizontal':
        split=max(1,min(h-1,round(h*p)))
        if h==1: return a+'[vo]'
        return graph+f'[a]crop={w}:{split}:0:0[aa];[b]crop={w}:{h-split}:0:{split}[bb];[aa][bb]vstack=shortest=1[vo]'
    if mode=='overlay': return graph+f'[a][b]blend=all_mode=normal:all_opacity={1-p:.8f}:shortest=1[vo]'
    if mode=='difference': return graph+"[a][b]blend=all_mode=difference:shortest=1,lutrgb=r='min(val*4,maxval)':g='min(val*4,maxval)':b='min(val*4,maxval)'[vo]"
    if mode=='blink': return graph+"[a][b]blend=all_expr='if(lt(mod(T,1),0.5),A,B)':shortest=1[vo]"
    raise ValueError('Unknown mode')


class NativePlayer:
    def __init__(self, hwnd, a, b, graph, events, output='rgb10_a2'):
        self.events=events
        self.closed=threading.Event()
        self.commands=queue.Queue()
        self.latest_commands={}
        self.command_lock=threading.Lock()
        self.log=USER_DATA_DIR/'comparison_logs'/f'{uuid.uuid4().hex}.log'
        self.log.parent.mkdir(parents=True,exist_ok=True)
        self.pipe_name=r'\\.\pipe\VideoCompare_'+uuid.uuid4().hex
        command=[find_mpv(),'--no-config','--terminal=no','--osc=no','--input-default-bindings=no',
            '--input-vo-keyboard=yes','--input-cursor=yes','--cursor-autohide=no','--keep-open=always','--pause=yes',
            '--vo=gpu','--gpu-api=d3d11','--gpu-context=d3d11',f'--d3d11-output-format={output}',
            '--fbo-format=rgba16hf',
            '--hwdec=auto-copy',f'--dither-depth={8 if output=="rgba8" else 10 if output=="rgb10_a2" else "no"}',
            '--deband=no','--interpolation=no',
            '--audio=no','--sub=no','--keepaspect=yes','--keepaspect-window=no',
            '--background=color','--background-color=#1B1E23',
            '--image-display-duration=inf','--screenshot-high-bit-depth=yes','--screenshot-format=png',
            f'--script={RESOURCE_DIR / "comparison_pointer.lua"}',
            f'--glsl-shader={RESOURCE_DIR / "comparison_gpu.glsl"}',
            f'--wid={hwnd}',f'--input-ipc-server={self.pipe_name}',f'--log-file={self.log}',
            '--msg-level=all=v',f'--external-file={b}',f'--lavfi-complex={graph}',a]
        if output=='rgba16f':
            # DXGI float swapchains use linear scRGB, not G22/sRGB tagging.
            command[1:1]=['--d3d11-output-csp=linear','--target-trc=linear']
        self.process=subprocess.Popen(command,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=HIDDEN)
        threading.Thread(target=self._connect,daemon=True).start()

    def _connect(self):
        connection=None
        try:
            deadline=time.monotonic()+20
            while not self.closed.is_set() and time.monotonic()<deadline:
                if self.process.poll() is not None: raise PipelineError('GPU 비교 플레이어가 종료되었습니다. 로그: '+str(self.log))
                try:
                    connection=open(self.pipe_name,'r+b',buffering=0); break
                except OSError: self.closed.wait(.05)
            if connection is None:
                if self.closed.is_set(): return
                raise PipelineError('GPU 플레이어 연결 시간이 초과되었습니다.')
            # A synchronous Windows pipe handle serializes reads/writes. Use
            # a second connection for commands; never write while another
            # thread blocks reading the same handle.
            for i,name in enumerate(('time-pos','pause','video-out-params','hwdec-current','osd-dimensions')):
                connection.write((json.dumps({'command':['observe_property',i,name]})+'\n').encode())
            def write():
                writer=None
                try:
                    writer=open(self.pipe_name,'r+b',buffering=0)
                    request_id=10000
                    while not self.closed.is_set():
                        try: command=self.commands.get(timeout=.1)
                        except queue.Empty: continue
                        if isinstance(command,tuple):
                            with self.command_lock: command=self.latest_commands.pop(command[1])
                        request_id+=1
                        command.setdefault('request_id',request_id)
                        writer.write((json.dumps(command,ensure_ascii=False)+'\n').encode('utf-8'))
                        while not self.closed.is_set():
                            response=writer.readline()
                            if not response: return
                            message=json.loads(response)
                            if message.get('event')!='client-message': self.events.put(('message',message))
                            if message.get('request_id')==command['request_id']: break
                except OSError:
                    pass
                finally:
                    if writer: writer.close()
            threading.Thread(target=write,daemon=True).start()
            self.events.put(('ready',None))
            while not self.closed.is_set():
                line=connection.readline()
                if not line: break
                self.events.put(('message',json.loads(line)))
        except Exception as exc:
            if not self.closed.is_set(): self.events.put(('error',str(exc)))
        finally:
            if connection: connection.close()
            if not self.closed.is_set(): self.events.put(('stopped',str(self.log)))

    def command(self,*args,request=None,coalesce=None):
        if self.closed.is_set(): return
        item={'command':args[0] if len(args)==1 and isinstance(args[0],dict) else list(args)}
        if request is not None: item['request_id']=request
        if coalesce is None:
            self.commands.put(item)
        else:
            with self.command_lock:
                pending=coalesce in self.latest_commands
                self.latest_commands[coalesce]=item
                if not pending: self.commands.put(('latest',coalesce))

    def close(self):
        self.closed.set()
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(timeout=5)


class PrecisionComparisonWindow(ComparisonWindow):
    def __init__(self,parent,original,result):
        if not find_mpv(): raise PipelineError('GPU 비교 플레이어가 없습니다. 비교 탭의 GPU 플레이어 설치 버튼을 누르세요.')
        self.native=None
        self.native_events=queue.Queue()
        self.native_ready=False
        self.output_verified=False
        self.native_format='준비 중'
        self.decoder='준비 중'
        self.desktop_depth=None
        self.last_graph=None
        self.rebuild_id=None
        self.layout_id=None
        self.last_log_check=0
        self.log_offset=0
        self.log_tail=''
        self.responses={}
        self.command_errors=[]
        self.notice=''
        self.notice_until=0
        self.osd={}
        self.tick_interval=16
        self.shader_key=None
        self.view_key=None
        self.applied_output=None
        self.actual_output='확인 중'
        self.export_pipeline=None
        self.native_clip_key=None
        self.static_blink_state=None
        self.divider_drag=False
        self.fast_dragging=False
        self.divider_overlay_key=None
        self.scale_percent=StringVar(master=parent,value='100.00')
        self.split_percent=StringVar(master=parent,value='50.00')
        self.aspect=StringVar(master=parent,value='원본')
        self.aspect_custom=StringVar(master=parent,value='16:9')
        self.quality=StringVar(master=parent,value='원본 정밀')
        self.output_mode=StringVar(master=parent,value=OUTPUT_MODES[0])
        self.pan_x=StringVar(master=parent,value='0.000')
        self.pan_y=StringVar(master=parent,value='0.000')
        super().__init__(parent,original,result)
        self.window.title('고정밀 GPU 비교 · 실시간 셰이더 / 출력 정밀도 선택')
        self.window.minsize(1120,720)

    def _build(self):
        super()._build()
        outer=self.canvas.master.master
        area=self.canvas.master
        output_row=ttk.Frame(outer); output_row.pack(fill='x',before=area,pady=3)
        ttk.Label(output_row,text='GPU 출력').pack(side='left')
        ttk.OptionMenu(output_row,self.output_mode,self.output_mode.get(),*OUTPUT_MODES,
                       command=lambda _v:self.restart_output()).pack(side='left',padx=4)
        ttk.Label(output_row,text='자동: 8비트 소스→8비트, 10비트 이상→10비트 · 16F는 GPU 버퍼 정밀도 (모니터 16비트 표시 아님)').pack(side='left')
        precise=ttk.Frame(outer); precise.pack(fill='x',before=area,pady=4)
        ttk.Label(precise,text='처리').pack(side='left')
        ttk.OptionMenu(precise,self.quality,self.quality.get(),'원본 정밀','창 맞춤 고속',command=lambda _v:self.render()).pack(side='left')
        ttk.Label(precise,text='배율 %').pack(side='left',padx=(8,0))
        entry=ttk.Entry(precise,textvariable=self.scale_percent,width=8); entry.pack(side='left')
        entry.bind('<Return>',lambda _e:self.apply_scale())
        ttk.Button(precise,text='배율 적용',command=self.apply_scale).pack(side='left',padx=3)
        ttk.Label(precise,text='개별 영상 비율').pack(side='left',padx=(8,0))
        ttk.OptionMenu(precise,self.aspect,self.aspect.get(),'원본','16:9','21:9','4:3','직접 입력',command=lambda _v:self.apply_view()).pack(side='left')
        entry=ttk.Entry(precise,textvariable=self.aspect_custom,width=8); entry.pack(side='left')
        entry.bind('<Return>',lambda _e:self.apply_view())
        ttk.Button(precise,text='비율 적용',command=self.apply_view).pack(side='left',padx=3)
        numeric=ttk.Frame(outer); numeric.pack(fill='x',before=area,pady=(0,4))
        ttk.Label(numeric,text='경계 / B 불투명도 %').pack(side='left')
        entry=ttk.Entry(numeric,textvariable=self.split_percent,width=8); entry.pack(side='left')
        entry.bind('<Return>',lambda _e:self.apply_split())
        ttk.Button(numeric,text='적용',command=self.apply_split).pack(side='left',padx=3)
        ttk.Label(numeric,text='이동 X / Y (영상 너비·높이 비율)').pack(side='left',padx=(10,0))
        for variable in (self.pan_x,self.pan_y):
            entry=ttk.Entry(numeric,textvariable=variable,width=8); entry.pack(side='left',padx=2)
            entry.bind('<Return>',lambda _e:self.apply_view())
        ttk.Button(numeric,text='이동 적용',command=self.apply_view).pack(side='left')
        ttk.Button(numeric,text='창 맞춤 / 위치 초기화',command=self.reset_view).pack(side='right')
        # Replace the old 8-bit-only notice; no old PhotoImage is drawn here.
        for widget in outer.winfo_children():
            if isinstance(widget,ttk.Label) and str(widget.cget('text')).startswith('표시: 8비트'):
                widget.configure(text='RGB 16비트 프레임 → FP16 GPU 셰이더 비교 · 경계/모드 이동 시 재탐색 없음 · 8/10/16F 출력 선택\n실제 모니터 정밀도는 디스플레이/Windows 설정에 따릅니다. 원본 정밀은 미리보기 축소 없음. 고속 모드는 리사이즈됩니다.')
        self.canvas.bind('<Configure>',self._resize)
        self.position_label.configure(width=10)
        for widget in outer.winfo_children():
            if isinstance(widget,ttk.Label): widget.configure(wraplength=1100)

    def _resize(self,event):
        if self.layout_id: self.window.after_cancel(self.layout_id)
        self.layout_id=self.window.after(250,self._layout_changed)

    def _layout_changed(self):
        self.layout_id=None
        if self.quality.get()=='창 맞춤 고속': self.render()
        elif self.native: self.apply_view()

    def _size(self):
        w,h=max(1,round(self.b.width*self.b.sample_aspect)),self.b.height
        if self.quality.get()=='창 맞춤 고속':
            cw=max(64,self.canvas.winfo_width()); ch=max(64,self.canvas.winfo_height())
            ratio=min(1,cw/w,ch/h)
            w,h=max(2,round(w*ratio)),max(2,round(h*ratio))
        return w,h

    def graph(self):
        # The decoded A/B texture never changes when only the GPU boundary,
        # opacity or comparison mode changes.
        size=self._size()
        return filter_graph(packing_for_size(*size),*size,.5,self.active_offset,self.a.alpha or self.b.alpha)

    def _update_shader(self):
        if not self.native_ready or self.fast_dragging: return
        mode=self.comparison_mode()
        blink=int(time.monotonic()*2)%2 if mode=='blink' else 0
        packing=1 if packing_for_size(*self._size())=='stack' else 0
        key=(mode,self.position.get(),blink,packing)
        if key==self.shader_key: return
        self.shader_key=key
        self.native.command('set_property','glsl-shader-opts',{
            'cmp_mode':str(SHADER_MODES[mode]),'cmp_position':f'{self.position.get()/100:.9f}',
            'cmp_blink':str(blink),'cmp_packing':str(packing)},coalesce='comparison-shader')

    def start(self,seconds,play=False,offset_override=None,force_seek=False):
        if not self.loaded or self.closed: return
        previous=self.current
        if self.zoom.get()!='화면 맞춤': self.quality.set('원본 정밀')
        try:
            offset=number(self.offset.get(),-1e7,1e7) if offset_override is None else offset_override
            self.start_time,self.end_time,_=self.comparison_bounds(offset)
        except (ValueError,PipelineError) as exc:
            messagebox.showerror('시차 오류',str(exc),parent=self.window); return
        offset_changed=offset!=self.active_offset
        self.active_offset=offset
        if offset_changed and self._clip_range is None:self._clip_defaults()
        self.current=max(self.start_time,min(self.end_time,seconds))
        self.timeline.set(self.current);self.seek_text.set(f'{self.current:.3f}')
        self.playing=bool(play and not self.a.image)
        self.play_button.configure(text='일시정지' if self.playing else '재생')
        self.time_scale.configure(from_=self.start_time,to=max(self.start_time+.001,self.end_time))
        graph=self.graph()
        if self.native is None:
            self.window.update_idletasks()
            self.last_graph=graph
            bits=max(self.a.bit_depth,self.b.bit_depth)
            self.applied_output=output_format(self.output_mode.get(),bits)
            self.native=NativePlayer(self.canvas.winfo_id(),self.a.path,self.b.path,graph,self.native_events,self.applied_output)
        else:
            clip_changed=self._sync_clip()
            changed=graph!=self.last_graph
            if changed:
                self.native.command('set_property','lavfi-complex',graph); self.last_graph=graph
            if force_seek or clip_changed or changed or abs(self.current-previous)>1e-6:
                self.native.command('seek',self.current,'absolute+exact')
            self.native.command('set_property','pause',not self.playing)
            self.apply_view()

    def _sync_clip(self):
        if not self.native_ready or self.a.image:return False
        key=(self._clip_range,self.clip_loop.get(),self.active_offset)
        if key==self.native_clip_key:return False
        self.native_clip_key=key
        self.native.command('set_property','ab-loop-b','no')
        self.native.command('set_property','ab-loop-a','no')
        if self._clip_range is None:
            self.native.command('set_property','end','none')
        elif self.clip_loop.get():
            self.native.command('set_property','end','none')
            self.native.command('set_property','ab-loop-count','inf')
            self.native.command('set_property','ab-loop-a',self._clip_range[0])
            self.native.command('set_property','ab-loop-b',self._clip_range[1])
        else:
            self.native.command('set_property','end',f'{self._clip_range[1]:.17g}')
        return True

    def render(self):
        if self.closed or not self.loaded: return
        self._single_caption()
        self.position_label.configure(text=f'{self.position.get():.3f}%')
        self.split_percent.set(f'{self.position.get():.6f}'.rstrip('0').rstrip('.'))
        self._update_divider()
        self._update_shader()
        self.apply_view()
        if self.native is not None and self.graph()!=self.last_graph and self.rebuild_id is None:
            self.rebuild_id=self.window.after(120,self._rebuild)

    def _rebuild(self):
        self.rebuild_id=None
        if self.closed or not self.native: return
        try:
            if self.quality.get()=='창 맞춤 고속' and self.zoom.get()!='화면 맞춤': self.reset_view()
            graph=self.graph()
            if graph!=self.last_graph:
                self.native.command('set_property','lavfi-complex',graph)
                self.native.command('seek',self.current,'absolute+exact')
                self.last_graph=graph
            self.apply_view()
        except ValueError as exc: messagebox.showerror('설정 오류',str(exc),parent=self.window)

    def apply_split(self):
        try: self.position.set(number(self.split_percent.get(),0,100)); self.render()
        except ValueError as exc: messagebox.showerror('경계 오류',str(exc),parent=self.window)

    def apply_scale(self):
        try:
            number(self.scale_percent.get(),1,1600)
            self.quality.set('원본 정밀')
            self.zoom.set('직접 배율'); self.render()
        except ValueError as exc: messagebox.showerror('배율 오류',str(exc),parent=self.window)

    def _view_parameters(self):
        w,h=self._size()
        ratio=aspect_ratio(self.aspect_custom.get() if self.aspect.get()=='직접 입력' else self.aspect.get()) or w/h
        mode=self.comparison_mode()
        display_w,display_h=h*ratio,h
        if mode=='side': display_w*=2
        if mode=='stack': display_h*=2
        percent=number(self.scale_percent.get(),1,1600) if self.zoom.get()=='직접 배율' else 100
        x=number(self.pan_x.get(),-10,10); y=number(self.pan_y.get(),-10,10)
        if self.zoom.get()=='화면 맞춤':
            fit=min(max(1,self.canvas.winfo_width())/display_w,max(1,self.canvas.winfo_height())/display_h)
            display_w*=fit; display_h*=fit
        return w,h,display_w,display_h,percent,x,y

    def wheel_zoom(self,steps,x,y):
        if not self.native or not steps:return
        try:_,_,dw,dh,percent,px,py=self._view_parameters()
        except ValueError:return
        old_w,old_h=dw*percent/100,dh*percent/100
        self.quality.set('원본 정밀')
        canonical_h=self._size()[1]*(2 if self.comparison_mode()=='stack' else 1)
        new=max(1.,min(1600.,old_h/canonical_h*100*1.1**max(-20,min(20,steps))))
        factor=canonical_h*new/100/old_h
        self.scale_percent.set(f'{new:.8f}')
        self.pan_x.set(f'{max(-10,min(10,px+(x-self.canvas.winfo_width()/2)*(1/(old_w*factor)-1/old_w))):.8f}')
        self.pan_y.set(f'{max(-10,min(10,py+(y-self.canvas.winfo_height()/2)*(1/(old_h*factor)-1/old_h))):.8f}')
        self.zoom.set('직접 배율')
        self.render()

    def apply_view(self):
        if not self.native: return
        try:w,h,display_w,display_h,percent,x,y=self._view_parameters()
        except ValueError as exc: messagebox.showerror('보기 설정 오류',str(exc),parent=self.window); return
        key=(w,h,display_w,display_h,percent,x,y)
        if key==self.view_key: return
        self.view_key=key
        # Aspect override is applied before lavfi and discarded by setsar=1.
        # GPU geometry controls apply after the fixed packed A/B texture.
        self.native.command('set_property','video-unscaled','yes',coalesce='view-unscaled')
        packed_w,packed_h=(w,h*2) if packing_for_size(w,h)=='stack' else (w*2,h)
        self.native.command('set_property','video-scale-x',display_w/packed_w,coalesce='view-x-scale')
        self.native.command('set_property','video-scale-y',display_h/packed_h,coalesce='view-y-scale')
        self.native.command('set_property','video-zoom',math.log2(percent/100),coalesce='view-zoom')
        self.native.command('set_property','video-pan-x',x,coalesce='view-x-pan')
        self.native.command('set_property','video-pan-y',y,coalesce='view-y-pan')

    def restart_output(self):
        if not self.native: return
        current,playing=self.current,self.playing
        self.native.close(); self.native=None; self.native_ready=False
        self.fast_dragging=False; self.divider_drag=False
        self.shader_key=None; self.view_key=None; self.divider_overlay_key=None
        self.native_clip_key=None
        self.output_verified=False; self.actual_output='확인 중'; self.last_log_check=0
        self.log_offset=0; self.log_tail=''
        while not self.native_events.empty():
            try:self.native_events.get_nowait()
            except queue.Empty:break
        self.start(current,playing)

    def reset_view(self):
        self.scale_percent.set('100.00')
        self.zoom.set('화면 맞춤'); self.pan_x.set('0.000'); self.pan_y.set('0.000'); self.apply_view()
        self._update_divider()

    def change_zoom(self,_value=None):
        self.pan_x.set('0.000');self.pan_y.set('0.000')
        if self.zoom.get()!='화면 맞춤':self.quality.set('원본 정밀')
        self.start(self.current,self.playing,offset_override=self.active_offset)

    def toggle_play(self):
        if not self.native or self.a.image: return
        if self.current>=self.end_time-.01 and not self.playing:
            self.start(self.start_time,True,force_seek=True); return
        self.playing=not self.playing
        self.native.command('set_property','pause',not self.playing)
        self.play_button.configure(text='일시정지' if self.playing else '재생')

    def step(self,direction):
        if not self.native or self.a.image: return
        if self._clip_range is not None:
            next_time=self.current+direction/max(self.a.fps,self.b.fps)
            if next_time<self.start_time or next_time>self.end_time:
                self.start(max(self.start_time,min(self.end_time,next_time)),False,
                           offset_override=self.active_offset)
                return
        self.native.command('set_property','pause',True); self.playing=False
        self.play_button.configure(text='재생')
        self.native.command('frame-step' if direction>0 else 'frame-back-step')

    def _press(self,event):
        self.drag_origin=(event.x,event.y,float(self.pan_x.get()),float(self.pan_y.get()))
        mode=self.comparison_mode()
        geometry=divider_geometry(mode,self.osd,self.position.get()/100)
        near=geometry is not None and abs((event.x if mode=='wipe' else event.y)-geometry[0])<=16
        self.divider_drag=geometry is not None and (self.zoom.get()=='화면 맞춤' or near)
        if self.divider_drag: self._drag(event)

    def _drag(self,event):
        if not self.native: return
        if self.divider_drag:
            ml=self.osd.get('ml',0); mt=self.osd.get('mt',0)
            w=self.osd.get('w',self.canvas.winfo_width())-ml-self.osd.get('mr',0)
            h=self.osd.get('h',self.canvas.winfo_height())-mt-self.osd.get('mb',0)
            p=(event.x-ml)/max(1,w) if self.comparison_mode()=='wipe' else (event.y-mt)/max(1,h)
            self.position.set(max(0,min(100,p*100))); self.render()
        elif self.zoom.get()!='화면 맞춤' and hasattr(self,'drag_origin'):
            x,y,px,py=self.drag_origin
            try:_,_,dw,dh,percent,_,_=self._view_parameters()
            except ValueError:return
            self.pan_x.set(f'{max(-10,min(10,px+(event.x-x)/(dw*percent/100))):.8f}')
            self.pan_y.set(f'{max(-10,min(10,py+(event.y-y)/(dh*percent/100))):.8f}')
            self.apply_view()

    def _update_divider(self):
        if not self.native_ready or self.fast_dragging: return
        mode=self.comparison_mode()
        key=(mode,self.position.get(),self.zoom.get(),tuple(self.osd.get(k,0) for k in ('w','h','ml','mr','mt','mb')))
        if key==self.divider_overlay_key: return
        self.divider_overlay_key=key
        self.native.command('script-message','comparison-guide',mode,f'{self.position.get()/100:.9f}',
                            'yes' if self.zoom.get()=='화면 맞춤' else 'no',coalesce='divider-overlay')

    def _tick(self):
        if self.closed: return
        while True:
            try: event,payload=self.native_events.get_nowait()
            except queue.Empty: break
            if event=='ready':
                self.native_ready=True
                self._sync_clip()
                self.native.command('seek',self.current,'absolute+exact')
                self.native.command('set_property','pause',not self.playing)
                self._update_shader()
                self.apply_view()
            elif event=='message':
                if payload.get('event')=='client-message':
                    args=payload.get('args',[])
                    if len(args) in (2,3) and args[0]=='comparison-mark' and args[1] in ('in','out'):
                        try:self.mark_clip(args[1],float(args[2]) if len(args)==3 else None)
                        except ValueError:pass
                    elif len(args)==2 and args[0]=='comparison-key':
                        if args[1]=='fullscreen':self._fullscreen()
                        elif args[1]=='escape':self.window.attributes('-fullscreen',False)
                        else:self._transport_action(args[1])
                    elif len(args)==4 and args[0]=='comparison-wheel':
                        try:self.wheel_zoom(float(args[1]),float(args[2]),float(args[3]))
                        except ValueError:pass
                    if len(args)==2 and args[0]=='comparison-fast-drag':
                        self.fast_dragging=args[1]=='down'; self.divider_drag=self.fast_dragging
                    elif len(args)==2 and args[0]=='comparison-fast-position':
                        try:
                            self.position.set(max(0,min(100,float(args[1])*100)))
                            self.position_label.configure(text=f'{self.position.get():.3f}%')
                            self.split_percent.set(f'{self.position.get():.6f}'.rstrip('0').rstrip('.'))
                        except ValueError: pass
                    if len(args)==4 and args[0]=='comparison-pointer':
                        try:
                            pointer=SimpleNamespace(x=float(args[2]),y=float(args[3]))
                            if args[1]=='down': self._press(pointer)
                            elif args[1]=='move': self._drag(pointer)
                            elif args[1]=='up': self.divider_drag=False
                        except ValueError: pass
                if 'request_id' in payload:
                    self.responses[payload['request_id']]=payload
                    if len(self.responses)>64: self.responses.pop(next(iter(self.responses)))
                if payload.get('event')=='property-change':
                    name,data=payload.get('name'),payload.get('data')
                    if name=='time-pos' and data is not None:
                        self.current=float(data); self.timeline.set(self.current); self.seek_text.set(f'{self.current:.3f}')
                    elif name=='pause' and data is not None:
                        self.playing=not data; self.play_button.configure(text='일시정지' if self.playing else '재생')
                    elif name=='video-out-params' and data:
                        self.native_format=str(data.get('pixelformat','unknown'))
                    elif name=='hwdec-current' and data: self.decoder=str(data)
                    elif name=='osd-dimensions' and data: self.osd=data
                elif payload.get('error') not in (None,'success'):
                    self.command_errors.append(payload)
                    self.notice='플레이어 명령 오류: '+str(payload.get('error')); self.notice_until=time.monotonic()+8
                if payload.get('request_id')==900:
                    self.notice='고정밀 PNG 저장 완료' if payload.get('error')=='success' else 'PNG 저장 실패: '+str(payload.get('error'))
                    self.notice_until=time.monotonic()+6
            elif event in ('error','stopped'):
                self.native_ready=False; self.playing=False; self.play_button.configure(text='재생')
                self.status.set('GPU 비교 플레이어 종료: '+str(payload))
                if event=='error': messagebox.showerror('GPU 비교 오류',payload,parent=self.window)
            elif event=='export':
                self.notice=str(payload); self.notice_until=time.monotonic()+8
        if self.native_ready:
            self._update_divider()
            self._update_shader()
            if self.comparison_mode()=='blink':
                state=(self.playing,None if self.playing else int(time.monotonic()*2)%2)
                if self.static_blink_state!=state:
                    self.static_blink_state=state; self.render()
            else: self.static_blink_state=None
            if time.monotonic()-self.last_log_check>2:
                self.last_log_check=time.monotonic()
                try:
                    with self.native.log.open('rb') as stream:
                        stream.seek(self.log_offset)
                        chunk=stream.read(262144)
                        self.log_offset=stream.tell()
                    log=self.log_tail+chunk.decode('utf-8',errors='replace')
                    self.log_tail=log[-65536:]
                    selections=[s for s in log.splitlines() if 'Selected swapchain format' in s]
                    if selections:
                        self.actual_output=('16F' if 'R16G16B16A16_FLOAT' in selections[-1] else
                                            '10비트' if 'R10G10B10A2_UNORM' in selections[-1] else
                                            '8비트' if ('R8G8B8A8' in selections[-1] or 'B8G8R8A8' in selections[-1]) else '확인 중')
                    if self.actual_output!='확인 중' and 'Swapchain successfully configured' in log:
                        self.output_verified=True
                    depths=re.findall(r'Queried output:.*?@ (\d+) bits',log)
                    if depths: self.desktop_depth=int(depths[-1])
                    if 'Using hardware decoding (d3d11va-copy)' in log: self.decoder='D3D11VA GPU'
                    elif 'Using software decoding' in log: self.decoder='CPU'
                except OSError: pass
            output=f'{self.actual_output} GPU 출력 확인' if self.output_verified else 'GPU 출력 확인 중'
            needs_10=self.actual_output!='8비트' and max(self.a.bit_depth,self.b.bit_depth)>=10
            desktop=f' · 데스크톱 {self.desktop_depth}bpc'+(' (10bpc 설정 필요)' if self.desktop_depth<10 and needs_10 else '') if self.desktop_depth else ''
            self.view_caption.set(f'{self.quality.get()} · {self.native_format} → {output} · 디코더 {self.decoder}{desktop}')
            self.status.set(f'A {self.current:.3f}초 / B {self.current+self.active_offset:.3f}초 · {self._clip_description()} · 영상 FPS로 재생')
            if time.monotonic()<self.notice_until: self.status.set(self.notice)
        super()._tick()

    def save(self):
        if not self.native_ready: return
        if self.export_pipeline is not None:
            self.notice='이전 비교 PNG를 저장하는 중입니다.'; self.notice_until=time.monotonic()+4; return
        seconds=self.current; offset=self.active_offset
        mode=self.comparison_mode()
        if mode=='blink': mode='result' if int(time.monotonic()*2)%2 else 'original'
        size=self._size(); position=self.position.get()/100
        path=filedialog.asksaveasfilename(parent=self.window,title='고정밀 비교 PNG 저장 (16비트)',
            defaultextension='.png',initialfile=f'compare16_{self.comparison_mode()}_{self.current:.3f}s.png',filetypes=[('PNG','*.png')])
        if path:
            if Path(path).resolve() in (Path(self.a.path),Path(self.b.path)):
                messagebox.showerror('저장 오류','입력 파일을 덮어쓸 수 없습니다.',parent=self.window); return
            target=Path(path).resolve()
            temporary=target.with_name(f'.compare-{uuid.uuid4().hex}.png')
            graph=filter_graph(mode,*size,position,alpha=self.a.alpha or self.b.alpha,matte=True)
            graph=graph.replace('[vid1]','[0:v]').replace('[vid2]','[1:v]')
            command=[find_ffmpeg(),'-v','error','-y']
            for media,timestamp in ((self.a,seconds),(self.b,seconds+offset)):
                if not media.image: command+=['-ss',f'{timestamp:.9f}']
                command+=['-i',media.path]
            command+=['-filter_complex',graph,'-map','[vo]','-frames:v','1','-c:v','png',
                      '-pix_fmt','rgb48be',str(temporary)]
            pipeline=ImageUpscalePipeline(ImageUpscaleSettings(self.a.path,str(temporary)))
            self.export_pipeline=pipeline
            self.notice='고정밀 비교 PNG 저장 중…'; self.notice_until=time.monotonic()+120
            def export():
                try:
                    pipeline._run_process(command)
                    if pipeline.cancel_event.is_set(): raise PipelineCancelled('저장 중지')
                    os.replace(temporary,target)
                    self.native_events.put(('export',f'16비트 비교 PNG 저장 완료: {target}'))
                except (PipelineError,OSError) as exc:
                    self.native_events.put(('export',f'비교 PNG 저장 실패: {exc}'))
                except PipelineCancelled:
                    pass
                finally:
                    temporary.unlink(missing_ok=True)
                    self.export_pipeline=None
            threading.Thread(target=export,daemon=True).start()

    def close(self):
        for timer in (self.rebuild_id,self.layout_id):
            if timer is not None: self.window.after_cancel(timer)
        if self.native: self.native.close()
        if self.export_pipeline: self.export_pipeline.cancel()
        super().close()
