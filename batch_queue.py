"""GUI work lists shared by video and image processing tabs."""
from dataclasses import replace
from pathlib import Path
import threading
from tkinter import ttk, filedialog, messagebox

from processing_lock import processing_lock
from video_upscaler_core import (IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, ImageUpscalePipeline,
    ImageDenoisePipeline, ImagePreparationPipeline, VideoUpscalePipeline, VideoDenoisePipeline,
    PipelineCancelled, PipelineError)


class BatchQueueMixin:
    def _build_work_lists(self):
        self.work_lists = {}
        self._queue_refresh_pending = False
        self._active_queue = None
        for key, tab in (('video',self.video_tab),('clean',self.clean_tab),('image',self.image_tab),
                         ('denoise',self.denoise_image_tab),('prep',self.prep_tab)):
            box=ttk.LabelFrame(tab,text='작업 목록 · 입력 / 출력 / 상태',padding=5)
            box.pack(fill='x',pady=(7,0))
            tree=ttk.Treeview(box,columns=('input','output','status'),show='headings',height=4,selectmode='extended')
            for column,label,width in (('input','입력 파일',370),('output','출력 파일',370),('status','상태',95)):
                tree.heading(column,text=label);tree.column(column,width=width,minwidth=80,stretch=column!='status')
            vertical=ttk.Scrollbar(box,orient='vertical',command=tree.yview)
            horizontal=ttk.Scrollbar(box,orient='horizontal',command=tree.xview)
            tree.configure(yscrollcommand=vertical.set,xscrollcommand=horizontal.set)
            tree.grid(row=0,column=0,sticky='nsew');vertical.grid(row=0,column=1,sticky='ns')
            horizontal.grid(row=1,column=0,sticky='ew');box.columnconfigure(0,weight=1)
            buttons=ttk.Frame(box);buttons.grid(row=2,column=0,sticky='ew',pady=(4,0))
            for title,callback in (('파일 추가',lambda k=key:self._add_queue_files(k)),
                                   ('선택 삭제',lambda k=key:self._remove_queue_files(k)),
                                   ('전체 비우기',lambda k=key:self._clear_queue_files(k))):
                ttk.Button(buttons,text=title,command=callback).pack(side='left',padx=(0,5))
            count=ttk.Label(buttons,text='대기: 0개');count.pack(side='right')
            self.work_lists[key]={'tree':tree,'count':count,'pairs':[],'states':{}}
            tree.bind('<Delete>',lambda _, k=key:self._remove_queue_files(k))
        for key,(source,output) in self._queue_variables().items():
            source.trace_add('write',lambda *_,k=key:self._schedule_queue_refresh())
            output.trace_add('write',lambda *_,k=key:self._schedule_queue_refresh())
        for variable in (self.image_scale,self.image_output_format,self.prep_format,self.prep_strength,
                         self.denoise_image_format,self.output_format,self.clean_codec,self.scale):
            variable.trace_add('write',lambda *_:self._schedule_queue_refresh())
        self.log.configure(height=4)

    def _queue_variables(self):
        return {'video':(self.input_path,self.output_path),'clean':(self.clean_input_path,self.clean_output_path),
                'image':(self.image_input_path,self.image_output_path),'denoise':(self.denoise_image_input,self.denoise_image_output),
                'prep':(self.prep_input,self.prep_output)}

    def _queue_busy(self):
        return bool(self.worker and self.worker.is_alive())

    def _schedule_queue_refresh(self):
        if not hasattr(self,'work_lists') or self._queue_refresh_pending:return
        self._queue_refresh_pending=True
        self.root.after_idle(self._refresh_work_lists)

    def _image_queue_pipeline(self,key):
        cls, settings = {'image':(ImageUpscalePipeline,self._image_settings),
                         'denoise':(ImageDenoisePipeline,self._denoise_image_settings),
                         'prep':(ImagePreparationPipeline,self._preparation_settings)}[key]
        return cls(settings())

    def _queue_pairs(self,key):
        source,output=self._queue_variables()[key]
        if not source.get().strip() or not output.get().strip():return []
        if key in self.video_selections:
            inputs=list(map(Path,self.video_selections[key])) or [Path(source.get())]
            if not all(p.is_file() for p in inputs):return []
            if not self.video_selections[key]:return [(str(inputs[0]),output.get())]
            suffix=self._output_suffix() if key=='video' else self._clean_suffix()
            ending=f'_upscaled_{self.scale.get().removesuffix("배")}x' if key=='video' else '_clean'
            targets=ImageUpscalePipeline._unique_targets([Path(output.get())/(p.stem+ending+suffix) for p in inputs])
        else:
            pipeline=self._image_queue_pipeline(key)
            inputs=pipeline._collect_inputs();targets=pipeline._targets(inputs)
        return [(str(a),str(b)) for a,b in zip(inputs,targets)]

    def _refresh_work_lists(self):
        self._queue_refresh_pending=False
        if self._queue_busy():return
        for key in self.work_lists:
            try:pairs=self._queue_pairs(key)
            except (ValueError,OSError,KeyError,PipelineError):pairs=[]
            self._show_queue_pairs(key,pairs)

    def _show_queue_pairs(self,key,pairs,reset=False):
        view=self.work_lists[key]
        if view['pairs']==pairs and not reset:return
        view['pairs']=list(pairs);view['states']={}
        tree=view['tree'];tree.delete(*tree.get_children())
        for index,(source,target) in enumerate(pairs):
            tree.insert('', 'end',iid=str(index),values=(source,target,'대기'))
            view['states'][source]='대기'
        view['count'].configure(text=f'총 {len(pairs):,}개')

    def _queue_item_event(self,key,source,target,state):
        view=self.work_lists[key]
        for index,(a,b) in enumerate(view['pairs']):
            if (a,b)==(source,target):
                view['tree'].set(str(index),'status',state);view['states'][source]=state
                if state=='처리 중':view['tree'].see(str(index))
                break
        done=sum(state in ('완료','건너뜀') for state in view['states'].values())
        view['count'].configure(text=f'완료/건너뜀 {done:,} / {len(view["pairs"]):,}개')

    def _finish_queue(self):
        if self._active_queue is None:return
        key=self._active_queue
        for source,target in self.work_lists[key]['pairs']:
            if self.work_lists[key]['states'].get(source) in ('대기','처리 중'):
                self._queue_item_event(key,source,target,'미처리')
        self._active_queue=None

    def _add_queue_files(self,key):
        if self._queue_busy():return
        extensions=VIDEO_EXTENSIONS if key in self.video_selections else IMAGE_EXTENSIONS
        paths=filedialog.askopenfilenames(title='작업 목록에 파일 추가 (Ctrl/Shift 다중 선택)',
            filetypes=[('지원 파일',' '.join('*'+ext for ext in sorted(extensions)))])
        if paths:self._append_queue_files(key,paths)

    def _append_queue_files(self,key,paths):
        if self._queue_busy():return False
        was_batch=bool(self.video_selections.get(key) or self.image_selections.get(key))
        output=self._queue_variables()[key][1].get()
        existing=[source for source,_ in self._queue_pairs(key)]
        paths=tuple(dict.fromkeys(existing+list(map(str,paths))))
        if key in self.video_selections:self._set_video_selection(key,paths,force_batch=True)
        else:self._set_image_selection(key,paths,force_batch=True)
        if was_batch and output:self._queue_variables()[key][1].set(output)
        return True

    def _remove_queue_files(self,key):
        if self._queue_busy():return
        view=self.work_lists[key];selected=set(view['tree'].selection())
        if not selected:return
        remaining=[a for i,(a,b) in enumerate(view['pairs']) if str(i) not in selected]
        if not remaining:self._clear_queue_files(key);return
        output=self._queue_variables()[key][1].get()
        if key in self.video_selections:self._set_video_selection(key,remaining,force_batch=True)
        else:self._set_image_selection(key,remaining,force_batch=True)
        # Removing items retains a user-selected batch output directory.
        self._queue_variables()[key][1].set(output)

    def _clear_queue_files(self,key):
        if self._queue_busy():return
        source,output=self._queue_variables()[key];source.set('');output.set('')
        self._show_queue_pairs(key,[],reset=True)

    def _choose_video_files(self,key):
        if self._queue_busy():return
        paths=filedialog.askopenfilenames(title='영상 선택 (Ctrl/Shift 다중 선택)',
            filetypes=[('영상',' '.join('*'+ext for ext in sorted(VIDEO_EXTENSIONS)))])
        if paths:self._set_video_selection(key,paths)

    def _set_video_selection(self,key,paths,force_batch=False):
        paths=tuple(dict.fromkeys(str(Path(p).resolve()) for p in paths))
        if not paths or any(not Path(p).is_file() or Path(p).suffix.lower() not in VIDEO_EXTENSIONS for p in paths):
            raise ValueError('목록에는 지원하는 영상 파일만 넣어주세요.')
        source,output=self._queue_variables()[key]
        source.set(paths[0]);self.video_selections[key]=paths if force_batch or len(paths)>1 else ()
        first=Path(paths[0])
        if key=='video':self._set_default_output()
        elif self.video_selections[key]:output.set(str(first.parent/'selected_video_clean'))
        else:output.set(str(first.with_name(first.stem+'_clean'+self._clean_suffix())))
        info=self.video_info_text if key=='video' else self.clean_info_text
        info.set(f'영상 {len(paths):,}개 · 아래 작업 목록에서 입력·출력·상태 확인')
        self._schedule_queue_refresh()

    def _start_video_queue(self,key):
        if self._queue_busy():return
        try:
            pairs=self._queue_pairs(key)
            settings=self._settings() if key=='video' else self._clean_settings()
            if not pairs:raise ValueError('처리할 영상과 출력 경로를 선택하세요.')
            originals={Path(a).resolve() for a,b in pairs}
            if any(Path(b).resolve() in originals for a,b in pairs):raise ValueError('원본 영상과 출력은 달라야 합니다.')
            existing=[b for a,b in pairs if Path(b).exists()]
            if existing and self.video_selections[key]:raise ValueError('이미 존재하는 출력 파일이 있습니다. 새 출력 폴더를 선택하세요.\n'+existing[0])
        except (ValueError,OSError,PipelineError) as exc:
            messagebox.showerror('영상 일괄 처리',str(exc));return
        self._show_queue_pairs(key,pairs,reset=True);self._active_queue=key
        self.cancel_event.clear();self.progress_value.set(0)
        self.run_button.config(state='disabled');self.stop_button.config(state='normal')
        self.status_text.set('영상 일괄 작업 준비 중')
        def item(a,b,state):self.events.put(('queue_item',(key,a,b,state)))
        def worker():
            active=None
            try:
                with processing_lock():
                    for index,(source,target) in enumerate(pairs):
                        if self.cancel_event.is_set():raise PipelineCancelled('사용자가 영상 일괄 작업을 중지했습니다.')
                        active=(source,target);item(source,target,'처리 중')
                        cls=VideoUpscalePipeline if key=='video' else VideoDenoisePipeline
                        self.pipeline=cls(replace(settings,input_path=source,output_path=target),
                            lambda text:self.events.put(('log',text)),
                            lambda value,text:self.events.put(('progress',((index+value)/len(pairs),f'{index+1}/{len(pairs)} · {text}'))),self.cancel_event)
                        result=self.pipeline.run();item(source,target,'완료');active=None
                        self.events.put(('comparison_pair',(source,str(result))))
                self.events.put(('queue_complete',len(pairs)))
            except PipelineCancelled as exc:
                if active:item(*active,'중지')
                self.events.put(('cancelled',str(exc)))
            except Exception as exc:
                if active:item(*active,'오류')
                self.events.put(('error',str(exc)))
            finally:self.pipeline=None
        self.worker=threading.Thread(target=worker,daemon=True)
        self._begin_timing();self.worker.start()
