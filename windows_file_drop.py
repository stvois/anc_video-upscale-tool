"""Windows Explorer file drops for stock Tk, without extra DLL packages."""
import os
import queue
import sys
import ctypes
from ctypes import wintypes as W


class WindowsFileDrop:
    def __init__(self,widget,handler):
        self.widget=widget;self.handler=handler;self.queue=queue.Queue()
        self.handles=set();self.timer=None;self.closed=False;self.enabled=False;self.error=''
        if os.name!='nt':return
        try:
            self.user=ctypes.WinDLL('user32',use_last_error=True)
            self.shell=ctypes.WinDLL('shell32',use_last_error=True)
            self.common=ctypes.WinDLL('comctl32',use_last_error=True)
            self.callback_type=ctypes.WINFUNCTYPE(ctypes.c_ssize_t,W.HWND,W.UINT,W.WPARAM,W.LPARAM,
                                                 ctypes.c_size_t,ctypes.c_size_t)
            self.user.GetAncestor.argtypes=[W.HWND,W.UINT];self.user.GetAncestor.restype=W.HWND
            self.get_style=self.user.GetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p)==8 else self.user.GetWindowLongW
            self.get_style.argtypes=[W.HWND,ctypes.c_int];self.get_style.restype=ctypes.c_ssize_t
            self.user.ClientToScreen.argtypes=[W.HWND,ctypes.POINTER(W.POINT)];self.user.ClientToScreen.restype=W.BOOL
            self.shell.DragAcceptFiles.argtypes=[W.HWND,W.BOOL]
            self.shell.DragAcceptFiles.restype=None
            self.shell.DragQueryFileW.argtypes=[W.HANDLE,W.UINT,W.LPWSTR,W.UINT];self.shell.DragQueryFileW.restype=W.UINT
            self.shell.DragQueryPoint.argtypes=[W.HANDLE,ctypes.POINTER(W.POINT)];self.shell.DragQueryPoint.restype=W.BOOL
            self.shell.DragFinish.argtypes=[W.HANDLE]
            self.shell.DragFinish.restype=None
            self.common.SetWindowSubclass.argtypes=[W.HWND,self.callback_type,ctypes.c_size_t,ctypes.c_size_t]
            self.common.SetWindowSubclass.restype=W.BOOL
            self.common.RemoveWindowSubclass.argtypes=[W.HWND,self.callback_type,ctypes.c_size_t]
            self.common.RemoveWindowSubclass.restype=W.BOOL
            self.common.DefSubclassProc.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM]
            self.common.DefSubclassProc.restype=ctypes.c_ssize_t
            self.callback=self.callback_type(self._message);self.subclass_id=id(self)
            widget.update_idletasks()
            inner=widget.winfo_id();outer=self.user.GetAncestor(inner,2)
            for hwnd in {inner,outer}:
                if hwnd and self.common.SetWindowSubclass(hwnd,self.callback,self.subclass_id,0):
                    self.handles.add(hwnd);self.shell.DragAcceptFiles(hwnd,True)
            if not self.handles:raise OSError('Windows 드롭 창 등록 실패')
            self.enabled=True
            widget.bind('<Destroy>',lambda event:self.close() if event.widget is widget else None,add='+')
            self.timer=widget.after(20,self._poll)
        except (OSError,AttributeError) as exc:
            self.error=str(exc);self.close()

    def _message(self,hwnd,msg,wparam,lparam,subclass_id,reference):
        if msg==0x233: # WM_DROPFILES
            try:
                paths=[]
                for index in range(self.shell.DragQueryFileW(wparam,0xffffffff,None,0)):
                    length=self.shell.DragQueryFileW(wparam,index,None,0)
                    value=ctypes.create_unicode_buffer(length+1)
                    self.shell.DragQueryFileW(wparam,index,value,length+1);paths.append(value.value)
                point=W.POINT()
                if self.shell.DragQueryPoint(wparam,ctypes.byref(point)):
                    self.user.ClientToScreen(hwnd,ctypes.byref(point))
                    location=(point.x,point.y)
                else:location=(None,None)
                if not self.closed:self.queue.put((paths,location))
            except Exception as exc:
                self.error=str(exc)
                if not self.closed:self.queue.put(([],(None,None)))
            finally:self.shell.DragFinish(wparam)
            return 0
        if msg==0x82: # WM_NCDESTROY: do not leave a callback on a dead HWND.
            self.common.RemoveWindowSubclass(hwnd,self.callback,self.subclass_id)
            self.handles.discard(hwnd)
        result=self.common.DefSubclassProc(hwnd,msg,wparam,lparam)
        if msg==0x7d and not self.closed and hwnd in self.handles: # WM_STYLECHANGED
            # Tk can replace extended styles during fullscreen/alpha changes.
            # Restore only the drop flag, without changing its other styles.
            if not self.get_style(hwnd,-20)&0x10:self.shell.DragAcceptFiles(hwnd,True)
        return result

    def _poll(self):
        self.timer=None
        if self.closed:return
        while not self.closed:
            try:paths,(x,y)=self.queue.get_nowait()
            except queue.Empty:break
            try:self.handler(paths,x,y)
            except Exception:
                self.widget._root().report_callback_exception(*sys.exc_info())
        if not self.closed:self.timer=self.widget.after(20,self._poll)

    def close(self):
        if self.closed:return
        self.closed=True;self.enabled=False
        if self.timer is not None:
            try:self.widget.after_cancel(self.timer)
            except Exception:pass
            self.timer=None
        for hwnd in tuple(self.handles):
            self.shell.DragAcceptFiles(hwnd,False)
            self.common.RemoveWindowSubclass(hwnd,self.callback,self.subclass_id)
        self.handles.clear()
