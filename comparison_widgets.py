"""Window-scoped dark controls and a full-duration IN/OUT comparison timeline."""
import tkinter as tk
import math
from tkinter import ttk


def dark_comparison(window):
    # Clone clam elements under private names: never change the application's theme.
    style=ttk.Style(window)
    previous=style.theme_use()
    classes=('TFrame','TLabel','TLabelframe','TLabelframe.Label','TButton',
             'TMenubutton','TCheckbutton','TEntry','TCombobox','Horizontal.TScale',
             'Horizontal.TScrollbar','Vertical.TScrollbar')
    layouts={}
    try:
        style.theme_use('clam')
        for name in classes:layouts[name]=style.layout(name)
    finally:style.theme_use(previous)
    elements=set(style.element_names())
    def clone(layout):
        result=[]
        for element,options in layout:
            private='Comparison.'+element
            if private not in elements:
                style.element_create(private,'from','clam',element);elements.add(private)
            options=dict(options)
            if 'children' in options:options['children']=clone(options['children'])
            result.append((private,options))
        return result
    for name,layout in layouts.items():
        private='Comparison.'+name
        style.layout(private,clone(layout))
        style.configure(private,background='#25282e',foreground='#e1e5eb',
                        fieldbackground='#17191e',bordercolor='#454b55',
                        lightcolor='#454b55',darkcolor='#17191e',
                        troughcolor='#17191e',arrowcolor='#c6ced9',
                        insertcolor='#ffffff',selectbackground='#375b7b',selectforeground='#ffffff')
        style.map(private,background=[('disabled','#24272c'),('pressed','#3a4655'),('active','#36404d')],
                  foreground=[('disabled','#79818e')],fieldbackground=[('disabled','#24272c')])
    def visit(widget):
        if isinstance(widget,ttk.Widget):
            name=widget.winfo_class()
            if name in ('TScale','TScrollbar'):name=str(widget.cget('orient')).capitalize()+'.'+name
            if name in layouts:widget.configure(style='Comparison.'+name)
            if isinstance(widget,ttk.Label) and widget.cget('foreground'):
                widget.configure(foreground='#a9bed4')
        if isinstance(widget,ttk.OptionMenu):
            widget['menu'].configure(background='#25282e',foreground='#e1e5eb',
                                     activebackground='#375b7b',activeforeground='#ffffff',borderwidth=0)
        if isinstance(widget,ttk.Combobox):
            popup=widget.tk.call('ttk::combobox::PopdownWindow',str(widget))
            widget.tk.call(str(popup)+'.f.l','configure','-background','#25282e','-foreground','#e1e5eb',
                           '-selectbackground','#375b7b','-selectforeground','#ffffff')
        for child in widget.winfo_children():visit(child)
    window.configure(background='#25282e');visit(window)
    # Windows title bar follows the viewer, without altering display/media colors.
    try:
        import ctypes
        window.update_idletasks()
        hwnd=ctypes.windll.user32.GetParent(window.winfo_id())
        value=ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd,20,ctypes.byref(value),4)
    except (AttributeError,OSError):pass


class RangeTimeline(tk.Canvas):
    """Drag marks locally; apply/seek only once on release, preserving precision."""
    def __init__(self,parent,viewer):
        super().__init__(parent,height=76,background='#1b1e23',highlightthickness=0,
                         takefocus=True,cursor='hand2')
        self.viewer=viewer;self.drag=None;self.preview=None;self.enabled=True
        self.low=0.;self.high=1.
        self.trace_id=viewer.timeline.trace_add('write',lambda *_:self.draw())
        self.bind('<Configure>',lambda _e:self.draw())
        self.bind('<ButtonPress-1>',self.press)
        self.bind('<B1-Motion>',self.motion)
        self.bind('<ButtonRelease-1>',self.release)
        self.bind('<Escape>',self.cancel)
        self.bind('<Destroy>',self.cleanup)

    def cleanup(self,event):
        if event.widget is self:self.viewer.timeline.trace_remove('write',self.trace_id)

    def configure(self,cnf=None,**kw):
        # The transport's seek bounds may be restricted; the ruler always stays full.
        kw.pop('from_',None);kw.pop('to',None)
        if 'state' in kw:self.enabled=kw.pop('state')!='disabled'
        result=super().configure(cnf,**kw)
        if hasattr(self,'viewer'):self.draw()
        return result

    def bounds(self):
        v=self.viewer
        if not v.loaded or v.a.image:return False
        self.low=max(0.,-v.active_offset)
        self.high=min(v.a.duration,v.b.duration-v.active_offset)
        return self.high>self.low

    def x(self,t):return 22+(t-self.low)/max(1e-9,self.high-self.low)*max(1,self.winfo_width()-44)
    def timestamp(self,x):return self.low+max(0,min(1,(x-22)/max(1,self.winfo_width()-44)))*(self.high-self.low)

    def draw(self):
        self.delete('all')
        if not self.bounds():
            self.create_text(22,36,text='영상 타임라인',anchor='w',fill='#79818e');return
        v=self.viewer
        first,out=self.preview or v._clip_range or (self.low,self.high)
        left,right=self.x(first),self.x(out)
        self.create_rectangle(22,28,self.x(self.high),49,fill='#303640',outline='')
        self.create_rectangle(left,28,right,49,fill='#294c60' if v._clip_range or self.preview else '#35414c',outline='')
        for t,label,color,y in ((first,'IN','#7ce0b2',17),(out,'OUT','#ffbd70',62)):
            x=self.x(t)
            self.create_line(x,25,x,52,fill=color,width=3)
            self.create_polygon(x-7,y-6,x+7,y-6,x+7,y+6,x-7,y+6,fill=color,outline='')
            anchor='w' if x<self.winfo_width()/2 else 'e'
            tx=x+11 if anchor=='w' else x-11
            self.create_text(tx,y,text=f'{label} {t:.3f}',anchor=anchor,fill=color)
        play=self.timestamp(self.x(v.timeline.get())) if self.drag!='seek' else self.seek_preview
        x=self.x(play)
        self.create_line(x,27,x,51,fill='#ffffff',width=2)
        self.create_text(self.winfo_width()/2,9,text=f'{self.low:.3f} — {self.high:.3f}초  ·  손잡이 드래그: IN / OUT',fill='#a5afbd')

    def press(self,event):
        if not self.enabled or not self.bounds():return
        self.focus_set()
        v=self.viewer;self.original=v._clip_range or (self.low,self.high)
        first,out=self.original
        candidates=[(abs(event.x-self.x(first)),'in'),(abs(event.x-self.x(out)),'out')]
        # Vertically distinct handles remain selectable even for a one-frame range.
        nearest=min(candidates,key=lambda pair:(pair[0],0 if pair[1]==('in' if event.y<39 else 'out') else 1))
        self.drag=nearest[1] if nearest[0]<=12 else 'seek'
        self.motion(event)

    def motion(self,event):
        if not self.drag:return
        v=self.viewer;t=self.timestamp(event.x)
        if self.drag=='seek':self.seek_preview=t
        else:
            # Snap to the reference stream's actual timestamp grid.
            from comparison_viewer import frame_reference,frame_time
            ref,shift=frame_reference(v.a,v.b,v.active_offset)
            index=round((t-shift)*ref.fps)
            t=max(self.low,min(self.high,frame_time(ref,index)+shift))
            first,out=self.original
            if self.drag=='in':
                last_index=math.ceil((out-shift)*ref.fps-1e-6)-1
                while frame_time(ref,last_index)+shift>=out-1e-9:last_index-=1
                first=min(t,max(self.low,frame_time(ref,last_index)+shift))
            else:
                first_index=math.floor((first-shift)*ref.fps)
                while frame_time(ref,first_index)+shift<first-1e-6:first_index+=1
                out=max(t,min(self.high,frame_time(ref,first_index+1)+shift))
            self.preview=(first,out)
        self.draw()

    def release(self,event):
        if not self.drag:return
        self.motion(event)
        v=self.viewer;kind=self.drag;selection=self.preview
        self.drag=None;self.preview=None
        if kind=='seek':v.start(self.seek_preview,False,offset_override=v.active_offset)
        else:
            v.clip_in.set(v._time_text(selection[0]));v.clip_out.set(v._time_text(selection[1]));v.apply_clip()
        self.draw()

    def cancel(self,_event=None):
        self.drag=None;self.preview=None;self.draw();return 'break'
