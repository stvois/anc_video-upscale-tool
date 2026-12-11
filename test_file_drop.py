"""Native Unicode WM_DROPFILES delivery and task-specific input routing."""
import ctypes
from ctypes import wintypes as W
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from tkinter import Tk
from PIL import Image
from video_upscaler_core import find_ffmpeg
from video_upscaler_gui import VideoUpscalerApp


@unittest.skipUnless(os.name=='nt' and find_ffmpeg(),'Windows and FFmpeg required')
class FileDropTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.folder=Path(self.temp.name)
        self.a=self.folder/'시작 프레임 01.png';self.b=self.folder/'끝 프레임 02.png'
        Image.new('RGB',(640,360),(40,70,120)).save(self.a)
        Image.new('RGB',(640,360),(70,90,130)).save(self.b)
        self.images=self.folder/'이미지 폴더';self.images.mkdir();Image.new('RGB',(32,32)).save(self.images/'test.png')
        self.video=self.folder/'장면 01.mp4'
        subprocess.run([find_ffmpeg(),'-v','error','-f','lavfi','-i','testsrc2=s=64x48:r=12:d=0.5',
            '-c:v','libx264',str(self.video)],check=True)
        self.root=Tk();self.root.withdraw();self.app=VideoUpscalerApp(self.root);self.errors=[]
        self.error_patch=patch('video_upscaler_gui.messagebox.showerror',side_effect=lambda *a,**kw:self.errors.append(a))
        self.error_patch.start()

    def tearDown(self):
        editor=self.app.prep_editor
        if editor and not editor.closed:editor.close();editor.thread.join(timeout=2)
        for timer in self.root.tk.call('after','info'):self.root.after_cancel(timer)
        self.root.destroy()
        self.assertTrue(self.app.file_drop.closed)
        self.assertFalse(self.app.file_drop.handles)
        self.error_patch.stop();self.temp.cleanup()

    def pump(self,condition):
        end=time.monotonic()+10
        while time.monotonic()<end:
            self.root.update();time.sleep(.01)
            if self.errors:self.fail(str(self.errors))
            if condition():return
        self.fail('Drop delivery timed out')

    def send(self,bridge,paths):
        self.assertTrue(bridge.enabled,bridge.error)
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.GlobalAlloc.argtypes=[W.UINT,ctypes.c_size_t];kernel.GlobalAlloc.restype=W.HGLOBAL
        kernel.GlobalLock.argtypes=[W.HGLOBAL];kernel.GlobalLock.restype=ctypes.c_void_p
        kernel.GlobalUnlock.argtypes=[W.HGLOBAL]
        user=ctypes.WinDLL('user32',use_last_error=True)
        user.SendMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM];user.SendMessageW.restype=ctypes.c_ssize_t
        getter=user.GetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p)==8 else user.GetWindowLongW
        getter.argtypes=[W.HWND,ctypes.c_int];getter.restype=ctypes.c_ssize_t
        self.assertTrue(all(getter(hwnd,-20)&0x10 for hwnd in bridge.handles),'Explorer file acceptance must be enabled')
        payload=struct.pack('<IiiII',20,3,4,0,1)+('\0'.join(map(str,paths))+'\0\0').encode('utf-16-le')
        handle=kernel.GlobalAlloc(0x42,len(payload));self.assertTrue(handle)
        memory=kernel.GlobalLock(handle);self.assertTrue(memory)
        ctypes.memmove(memory,payload,len(payload));kernel.GlobalUnlock(handle)
        # The receiver owns the handle and must release it with DragFinish.
        user.SendMessageW(next(iter(bridge.handles)),0x233,handle,0)

    def test_native_file_and_folder_inputs_follow_active_tabs(self):
        app=self.app
        for tab,path,variable,suffix in ((app.video_tab,self.video,app.input_path,'.mov'),
            (app.clean_tab,self.video,app.clean_input_path,'.mov'),
            (app.image_tab,self.a,app.image_input_path,'.png'),
            (app.denoise_image_tab,self.b,app.denoise_image_input,'.png'),
            (app.prep_tab,self.a,app.prep_input,'.png')):
            app.notebook.select(tab);self.root.update()
            self.send(app.file_drop,[path]);self.pump(lambda:variable.get()==str(path))
        for tab,variable,output in ((app.image_tab,app.image_input_path,app.image_output_path),
                                  (app.denoise_image_tab,app.denoise_image_input,app.denoise_image_output),
                                  (app.prep_tab,app.prep_input,app.prep_output)):
            app.notebook.select(tab);self.root.update();self.send(app.file_drop,[self.images])
            self.pump(lambda:variable.get()==str(self.images))
            self.assertTrue(output.get())
            self.assertFalse(Path(output.get()).exists(),'Drop must not start processing')
        self.assertEqual(app.image_input_kind.get(),'folder')
        self.assertTrue(self.a.exists());self.assertTrue(self.b.exists());self.assertTrue(self.video.exists())
        self.assertIsNone(app.worker)

    def test_comparison_pair_single_field_invalid_inputs_and_busy(self):
        app=self.app;app.notebook.select(app.compare_tab);self.root.update()
        self.send(app.file_drop,[self.a,self.b])
        self.pump(lambda:app.compare_original.get()==str(self.a) and app.compare_result.get()==str(self.b))
        with patch.object(self.root,'winfo_containing',return_value=app.compare_original_entry) as hit:
            self.send(app.file_drop,[self.b]);self.pump(lambda:app.compare_original.get()==str(self.b))
            self.assertTrue(hit.called)
        before=(app.compare_original.get(),app.compare_result.get())
        self.assertFalse(app._handle_file_drop([str(self.a),str(self.video)]))
        self.assertEqual((app.compare_original.get(),app.compare_result.get()),before)
        self.errors.clear()
        self.assertFalse(app._handle_file_drop([str(self.images)]));self.errors.clear()
        app.notebook.select(app.video_tab)
        before=app.input_path.get()
        self.assertFalse(app._handle_file_drop([str(self.a)]));self.errors.clear()
        self.assertEqual(app.input_path.get(),before)
        app.notebook.select(app.image_tab)
        self.assertTrue(app._handle_file_drop([str(self.a),str(self.b)]));self.errors.clear()
        self.assertEqual(app.image_selections['image'],(str(self.a),str(self.b)))
        app.worker=SimpleNamespace(is_alive=lambda:True)
        try:self.assertFalse(app._handle_file_drop([str(self.a)]))
        finally:app.worker=None
        self.assertEqual(app.image_input_path.get(),str(self.a))

    def test_drop_on_large_preparation_window_preserves_adjustment_values(self):
        app=self.app;app.prep_input.set(str(self.a));app._default_preparation_output()
        app.prep_values['gamma'].set('1.15');app.prep_values['highlights'].set('-12')
        values=app._preparation_adjustments()
        app._preview_preparation();editor=app.prep_editor;editor.window.attributes('-alpha',0)
        self.pump(lambda:editor.applied_version==editor.version)
        editor.wheel_zoom(2,400,300);editor.pan=(.1,.1)
        app.notebook.select(app.video_tab);self.root.update()
        self.send(editor.file_drop,[self.b])
        self.pump(lambda:app.prep_input.get()==str(self.b) and editor.applied_version==editor.version)
        self.assertEqual(app._preparation_adjustments(),values)
        self.assertEqual(editor.source_label.get(),str(self.b))
        self.assertIsNone(editor.zoom_scale);self.assertEqual(editor.pan,(0.,0.))
        self.assertEqual(app.notebook.select(),str(app.video_tab))
        self.assertEqual(app.input_path.get(),'')


if __name__=='__main__':unittest.main()
