"""Large live image-preparation editor; one cached decode, latest request wins."""
import io
import queue
import subprocess
import threading
import time
from pathlib import Path
import tkinter as tk
from tkinter import ttk
from PIL import Image,ImageTk
from image_adjustments import CONTROLS,ImageAdjustments,preview_lut
from comparison_widgets import dark_comparison
from video_upscaler_core import IMAGE_EXTENSIONS,ImagePreparationPipeline,ImageUpscaleSettings,PipelineError


def text_number(value):return f'{value:.3f}'.rstrip('0').rstrip('.') or '0'


class PreparationPreview:
    def __init__(self,app):
        self.app=app;self.closed=False;self.version=0;self.render_count=0;self.decode_count=0
        self.pending=None;self.poll=None;self.request=None;self.process=None
        self.condition=threading.Condition();self.results=queue.Queue(maxsize=2)
        self.window=tk.Toplevel(app.root);self.window.title('생성용 이미지 보정 · 실시간 미리보기')
        self.window.geometry('1480x960');self.window.minsize(1080,760)
        self.mode=tk.StringVar(value='세로 슬라이더');self.position=tk.DoubleVar(value=50)
        self.status=tk.StringVar(value='이미지를 한 번 읽어 메모리에 준비하는 중…')
        self.source_label=tk.StringVar(value=app.prep_input.get());self.photo=None;self.last_image=None
        outer=ttk.Frame(self.window,padding=8);outer.pack(fill='both',expand=True)
        left=ttk.Frame(outer);left.pack(side='left',fill='y',padx=(0,10))
        scroll=tk.Canvas(left,width=320,highlightthickness=0,background='#25282e')
        scroll.pack(side='left',fill='y')
        bar=ttk.Scrollbar(left,orient='vertical',command=scroll.yview);bar.pack(side='left',fill='y')
        scroll.configure(yscrollcommand=bar.set)
        sidebar=ttk.Frame(scroll);item=scroll.create_window(0,0,window=sidebar,anchor='nw')
        sidebar.bind('<Configure>',lambda _e:scroll.configure(scrollregion=scroll.bbox('all')))
        scroll.bind('<Configure>',lambda e:scroll.itemconfigure(item,width=e.width))
        scroll.bind('<MouseWheel>',lambda e:scroll.yview_scroll(-int(e.delta/120),'units'))
        ttk.Label(sidebar,text='수치 입력 또는 슬라이더 조절',font=('',11,'bold')).pack(anchor='w',pady=(0,5))
        self.scales={}
        for key,label,lo,hi,default,step in CONTROLS:
            block=ttk.Frame(sidebar);block.pack(fill='x',pady=2)
            row=ttk.Frame(block);row.pack(fill='x')
            ttk.Label(row,text=label).pack(side='left')
            ttk.Entry(row,textvariable=app.prep_values[key],width=9).pack(side='right')
            variable=tk.DoubleVar(value=default)
            scale=ttk.Scale(block,from_=lo,to=hi,variable=variable,
                command=lambda value,k=key,s=step:app.prep_values[k].set(text_number(round(float(value)/s)*s)))
            scale.pack(fill='x');self.scales[key]=(variable,lo,hi)
        quick=ttk.Frame(sidebar);quick.pack(fill='x',pady=6)
        for label,value in (('채도 100',100),('110',110),('120',120)):
            ttk.Button(quick,text=label,command=lambda v=value:app.prep_values['saturation'].set(str(v))).pack(side='left',padx=2)
        ttk.Button(sidebar,text='원본값 (보정 끔)',command=lambda:app._reset_preparation(False)).pack(fill='x',pady=2)
        ttk.Button(sidebar,text='생성용 기본값 (암부 8%)',command=app._reset_preparation).pack(fill='x',pady=2)
        ttk.Button(sidebar,text='현재 값으로 저장 / 폴더 일괄 처리',command=lambda:app._start_image(prep_only=True)).pack(fill='x',pady=(8,2))
        ttk.Label(sidebar,text='저장 위치·형식은 본창 설정 사용\n첫·끝 프레임은 같은 수치를 적용하세요.\n감마 > 1: 중간톤 밝게 / < 1: 어둡게\n미리보기: SDR 8비트, 긴 변 최대 2048px\n저장: 원본 크기, PNG 16비트 선택 가능',justify='left',wraplength=310).pack(anchor='w',pady=5)
        area=ttk.Frame(outer);area.pack(side='left',fill='both',expand=True)
        ttk.Label(area,textvariable=self.source_label,wraplength=1050).pack(fill='x')
        toolbar=ttk.Frame(area);toolbar.pack(fill='x',pady=6)
        ttk.OptionMenu(toolbar,self.mode,self.mode.get(),'세로 슬라이더','보정만','원본만','좌우 나란히',command=lambda _v:self.schedule()).pack(side='left')
        ttk.Button(toolbar,text='원본 ↔ 보정 (Tab)',command=self.toggle).pack(side='left',padx=5)
        ttk.Button(toolbar,text='크게 보기 F11',command=self.fullscreen).pack(side='right')
        self.canvas=tk.Canvas(area,background='#17191e',highlightthickness=0)
        self.canvas.pack(fill='both',expand=True)
        ttk.Scale(area,from_=0,to=100,variable=self.position,command=lambda _v:self.schedule(10)).pack(fill='x',pady=4)
        ttk.Label(area,text='A 원본 / B 보정 · 경계 드래그로 비교 · 값을 바꾸면 자동 갱신 · 마지막 입력만 적용').pack(fill='x')
        ttk.Label(area,textvariable=self.status,wraplength=1100).pack(fill='x',pady=4)
        self.canvas.bind('<Configure>',lambda _e:self.schedule(90))
        self.canvas.bind('<Button-1>',self.drag);self.canvas.bind('<B1-Motion>',self.drag)
        self.window.bind('<F11>',self.fullscreen);self.window.bind('<Escape>',lambda _e:self.window.attributes('-fullscreen',False))
        # Pre-widget Tab handling prevents numeric fields from consuming A/B.
        self.tag='PreparationTab'+str(self.window)
        self.tab_command=self.window.bind_class(self.tag,'<KeyPress-Tab>',lambda _e:self.toggle())
        def tag(widget):
            widget.bindtags((self.tag,)+widget.bindtags())
            for child in widget.winfo_children():tag(child)
        tag(self.window)
        self.traces=[]
        for variable in [*app.prep_values.values(),app.prep_input]:
            self.traces.append((variable,variable.trace_add('write',lambda *_:self.schedule())))
        self.window.protocol('WM_DELETE_WINDOW',self.close)
        dark_comparison(self.window)
        self.thread=threading.Thread(target=self.worker,daemon=True);self.thread.start()
        self.poll=self.window.after(20,self.tick);self.schedule(0)

    def fullscreen(self,_event=None):self.window.attributes('-fullscreen',not self.window.attributes('-fullscreen'))

    def toggle(self):
        self.mode.set('원본만' if self.mode.get()=='보정만' else '보정만')
        self.schedule(0);return 'break'

    def drag(self,event):
        if self.mode.get()!='세로 슬라이더' or not hasattr(self,'image_box'):return
        x,y,w,h=self.image_box
        self.position.set(max(0,min(100,(event.x-x)/max(1,w)*100)));self.schedule(10)

    def schedule(self,delay=65):
        if self.closed:return
        # Invalid/unfinished text still invalidates any older render in flight.
        self.version+=1
        if self.pending is not None:self.window.after_cancel(self.pending)
        self.pending=self.window.after(delay,self.submit)

    def submit(self):
        self.pending=None
        try:
            params=self.app._preparation_adjustments()
            for key,(variable,lo,hi) in self.scales.items():variable.set(max(lo,min(hi,getattr(params,key))))
            raw=self.app.prep_input.get().strip()
            if not raw:raise ValueError('이미지 또는 폴더를 선택하세요.')
        except (ValueError,KeyError) as exc:
            self.status.set(str(exc)+' · 마지막 유효 미리보기를 유지합니다.');return
        item=(self.version,raw,params,max(100,self.canvas.winfo_width()),max(100,self.canvas.winfo_height()),self.mode.get(),self.position.get())
        self.status.set('보정값 적용 중…')
        with self.condition:self.request=item;self.condition.notify()

    def decode(self,raw):
        source=Path(raw)
        if source.is_dir():
            candidates=sorted(p for p in source.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS and '_seedprep_' not in p.stem.lower())
            if not candidates:raise PipelineError('폴더에 미리 볼 이미지가 없습니다.')
            source=candidates[0]
        if not source.is_file():raise PipelineError('이미지 파일을 찾을 수 없습니다.')
        pipeline=ImagePreparationPipeline(ImageUpscaleSettings(str(source),'',scale=1,backend='prep'))
        pipeline.check_source_color(source)
        command=[pipeline.ffmpeg,'-v','error','-i',str(source),'-vf',
            'scale=w=min(2048\\,iw):h=min(2048\\,ih):force_original_aspect_ratio=decrease,format=rgba',
            '-frames:v','1','-f','image2pipe','-c:v','png','-']
        process=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                 creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        with self.condition:
            self.process=process
            if self.closed:process.terminate()
        try:
            out,err=process.communicate(timeout=40)
            if process.returncode:raise PipelineError(err.decode(errors='replace')[-700:])
            with Image.open(io.BytesIO(out)) as image:result=image.convert('RGBA')
        except subprocess.TimeoutExpired:
            process.kill();process.communicate();raise PipelineError('미리보기 이미지 읽기 시간 초과')
        finally:
            with self.condition:self.process=None
        self.decode_count+=1
        return source,result

    def worker(self):
        cached_key=None;source=None;image=None;resized_key=None;pair=None;corrected_key=None;corrected=None
        while True:
            with self.condition:
                self.condition.wait_for(lambda:self.closed or self.request is not None)
                if self.closed:return
                request=self.request;self.request=None
            version,raw,params,cw,ch,mode,position=request;started=time.perf_counter()
            try:
                path=Path(raw);stat=path.stat();key=(raw,stat.st_mtime_ns,stat.st_size)
                if key!=cached_key:
                    source,image=self.decode(raw);cached_key=key;resized_key=None;corrected_key=None
                size=(max(1,cw//2) if mode=='좌우 나란히' else cw,ch)
                fit=min(size[0]/image.width,size[1]/image.height)
                target=(max(1,round(image.width*fit)),max(1,round(image.height*fit)))
                if resized_key!=(key,target):
                    rgba=image.resize(target,Image.Resampling.LANCZOS)
                    rgb=rgba.convert('RGB');alpha=rgba.getchannel('A')
                    original=Image.composite(rgb,Image.new('RGB',target,'white'),alpha)
                    pair=(rgb,alpha,original);resized_key=(key,target);corrected_key=None
                if corrected_key!=(resized_key,params):
                    rgb,alpha,original=pair
                    corrected=Image.composite(rgb.filter(preview_lut(params)),Image.new('RGB',target,'white'),alpha)
                    corrected_key=(resized_key,params)
                original=pair[2]
                if mode=='좌우 나란히':
                    display=Image.new('RGB',(target[0]*2,target[1]));display.paste(original);display.paste(corrected,(target[0],0))
                elif mode=='원본만':display=original.copy()
                elif mode=='보정만':display=corrected.copy()
                else:
                    display=corrected.copy();split=round(target[0]*position/100)
                    display.paste(original.crop((0,0,split,target[1])),(0,0))
                self.render_count+=1
                result=('image',version,display,(time.perf_counter()-started)*1000,str(source),mode,position)
            except Exception as exc:result=('error',version,str(exc))
            with self.condition:
                if self.closed:return
            # Keep the queue bounded when the UI is busy or resizing.
            if self.results.full():
                try:self.results.get_nowait()
                except queue.Empty:pass
            self.results.put_nowait(result)

    def tick(self):
        if self.closed:return
        while True:
            try:result=self.results.get_nowait()
            except queue.Empty:break
            if result[1]!=self.version:continue
            if result[0]=='error':self.status.set(result[2]);continue
            _,version,image,elapsed,source,mode,position=result
            self.last_image=image;self.photo=ImageTk.PhotoImage(image,master=self.window)
            x=(self.canvas.winfo_width()-image.width)//2;y=(self.canvas.winfo_height()-image.height)//2
            self.image_box=(x,y,image.width,image.height)
            self.canvas.delete('all');self.canvas.create_image(x,y,image=self.photo,anchor='nw')
            if mode=='세로 슬라이더':
                line=x+image.width*position/100
                self.canvas.create_line(line,y,line,y+image.height,fill='#ffcf40',width=2)
            caption='A 원본 / B 보정' if mode in ('좌우 나란히','세로 슬라이더') else mode
            self.canvas.create_text(x+12,y+16,text=caption,anchor='w',fill='#ffffff')
            self.source_label.set(source)
            self.status.set(f'{image.width} × {image.height} 미리보기 · {elapsed:.0f}ms · 메모리 캐시 · 저장은 원본 크기/선택 비트 심도')
        self.poll=self.window.after(20,self.tick)

    def close(self):
        if self.closed:return
        with self.condition:
            self.closed=True;self.request=None
            if self.process and self.process.poll() is None:self.process.terminate()
            self.condition.notify()
        for variable,trace in self.traces:variable.trace_remove('write',trace)
        for timer in (self.pending,self.poll):
            if timer is not None:self.window.after_cancel(timer)
        self.window.unbind_class(self.tag,'<KeyPress-Tab>');self.window.tk.deletecommand(self.tab_command)
        self.window.destroy();self.last_image=None;self.photo=None
