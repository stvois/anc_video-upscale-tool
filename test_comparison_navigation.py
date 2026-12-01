"""Pointer anchored zoom, viewport-only rendering and A/B selection."""
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from tkinter import Tk
from unittest.mock import patch
from PIL import Image
from comparison_viewer import ComparisonWindow,SINGLE_MODE
from video_upscaler_core import find_ffmpeg


@unittest.skipUnless(find_ffmpeg(),'FFmpeg required')
class NavigationTests(unittest.TestCase):
    def test_cpu_zoom_pan_and_single_source_switch(self):
        with tempfile.TemporaryDirectory() as folder:
            a=Path(folder)/'a.png';b=Path(folder)/'b.png'
            Image.new('RGB',(320,180),(200,20,10)).save(a)
            Image.new('RGB',(320,180),(10,30,210)).save(b)
            root=Tk();root.withdraw();v=None;errors=[]
            def pump(condition):
                end=time.monotonic()+8
                while time.monotonic()<end:
                    root.update();time.sleep(.01)
                    self.assertFalse(errors,errors)
                    if condition():return
                self.fail('Viewer timed out')
            try:
                with patch('comparison_viewer.messagebox.showerror',side_effect=lambda *a,**kw:errors.append(a)):
                    v=ComparisonWindow(root,str(a),str(b));v.window.attributes('-alpha',0)
                    pump(lambda:v.frames is not None)
                    menu=v.mode_menu['menu']
                    labels=[menu.entrycget(i,'label') for i in range(menu.index('end')+1)]
                    self.assertIn(SINGLE_MODE,labels)
                    self.assertNotIn('원본 A만',labels);self.assertNotIn('결과 B만',labels)
                    with patch.object(v,'start',wraps=v.start) as start:
                        v.single_button.invoke()
                        self.assertEqual(v.comparison_mode(),'original')
                        self.assertEqual(v.rendered.getpixel((v.rendered.width//2,v.rendered.height//2)),(200,20,10))
                        v.single_button.invoke()
                        self.assertEqual(v.comparison_mode(),'result')
                        self.assertEqual(v.rendered.getpixel((v.rendered.width//2,v.rendered.height//2)),(10,30,210))
                        self.assertFalse(start.called)
                    old=v._cpu_view();cw,ch=v.canvas.winfo_width(),v.canvas.winfo_height()
                    x,y=cw*.25,ch*.6
                    old_left=(cw-old[0])/2;old_top=(ch-old[1])/2
                    anchor=((x-old_left)/old[0],(y-old_top)/old[1])
                    v.canvas.event_generate('<MouseWheel>',delta=120,x=int(x),y=int(y))
                    pump(lambda:v.zoom.get()=='직접 배율')
                    w,h,p,(px,py)=v._cpu_view()
                    self.assertAlmostEqual(w/old[0],1.1,places=5)
                    self.assertAlmostEqual((int(x)-(cw-w)/2-px*w)/w,(int(x)-old_left)/old[0],places=5)
                    self.assertAlmostEqual((int(y)-(ch-h)/2-py*h)/h,(int(y)-old_top)/old[1],places=5)
                    v.render();before=v.display_box
                    with patch.object(v,'start',wraps=v.start) as start:
                        v._press(SimpleNamespace(x=100,y=100));v._drag(SimpleNamespace(x=180,y=140));v.render()
                        self.assertAlmostEqual(v.display_box[0]-before[0],80,places=5)
                        self.assertAlmostEqual(v.display_box[1]-before[1],40,places=5)
                        self.assertFalse(start.called)
                    # Tab reserves focus traversal, works for still images, and
                    # preserves the selected viewport just like the A/B button.
                    saved=(v.zoom.get(),v.cpu_percent,v.cpu_pan,v.current)
                    for widget in (v.seek_entry,v.single_button,v.canvas):
                        widget.focus_force();root.update()
                        before=v.single_side.get()
                        with patch.object(v,'start',wraps=v.start) as start:
                            widget.event_generate('<KeyPress-Tab>')
                            widget.event_generate('<KeyPress-Tab>')
                            widget.event_generate('<KeyRelease-Tab>')
                            self.assertNotEqual(v.single_side.get(),before)
                            self.assertIs(root.focus_get(),widget)
                            self.assertEqual((v.zoom.get(),v.cpu_percent,v.cpu_pan,v.current),saved)
                            self.assertFalse(start.called)
                    # Upper zoom limit never allocates a 16x full-frame bitmap.
                    v.wheel_zoom(100,cw/2,ch/2);v.wheel_zoom(100,cw/2,ch/2)
                    self.assertLessEqual(v.cpu_percent,1600)
                    self.assertEqual(v.rendered.size,(cw,ch))
                    state=(v.mode.get(),v.single_side.get(),v.current,v.playing)
                    with patch.object(v,'start',wraps=v.start) as start:
                        v.canvas.event_generate('<ButtonPress-2>',x=100,y=100)
                        v.canvas.event_generate('<ButtonRelease-2>',x=100,y=100)
                        self.assertFalse(start.called)
                    self.assertEqual(v.zoom.get(),'화면 맞춤')
                    self.assertEqual(v.cpu_percent,100)
                    self.assertEqual(v._cpu_view()[3],(0.,0.))
                    self.assertEqual(v.cpu_pan,(0.,0.))
                    self.assertEqual((v.mode.get(),v.single_side.get(),v.current,v.playing),state)
                    x,y,w,h=v.display_box
                    self.assertGreaterEqual(x,-1);self.assertGreaterEqual(y,-1)
                    self.assertLessEqual(x+w,cw+1);self.assertLessEqual(y+h,ch+1)
            finally:
                if v:v.close()
                root.destroy()


if __name__=='__main__':unittest.main()
