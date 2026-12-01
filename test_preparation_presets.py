"""Preset persistence, strict imports and first/end-frame GUI workflows."""
import dataclasses
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from tkinter import Tk
from unittest.mock import patch
from PIL import Image
from image_adjustments import ImageAdjustments
from preparation_presets import PreparationPresets,SINGLE_FORMAT
from video_upscaler_core import find_ffmpeg

PARAMS=ImageAdjustments(exposure=.35,brightness=4,contrast=8,gamma=1.12,highlights=-25,
    shadows=9,whites=-8,blacks=-6,saturation=115,temperature=5,tint=-3,shadow_lift=11.1)


class PresetTests(unittest.TestCase):
    def test_round_trip_update_portable_export_and_duplicate_import(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);store=PreparationPresets(root/'data'/'presets.json')
            self.assertEqual(store.names(),[])
            self.assertEqual(store.save('  s082 첫·끝 프레임  ',PARAMS),'s082 첫·끝 프레임')
            self.assertEqual(PreparationPresets(store.path).load('s082 첫·끝 프레임'),PARAMS)
            store.save('다른 장면',ImageAdjustments())
            store.save('s082 첫·끝 프레임',dataclasses.replace(PARAMS,gamma=1.15))
            self.assertEqual(len(store.names()),2)
            self.assertEqual(store.load('다른 장면'),ImageAdjustments())
            exported=root/'transfer.json';store.export(exported,'s082 첫·끝 프레임',PARAMS)
            transferred=PreparationPresets(root/'other-computer'/'presets.json')
            name,params=transferred.import_file(exported)
            self.assertEqual((name,params),('s082 첫·끝 프레임',PARAMS))
            name,params=transferred.import_file(exported)
            self.assertEqual(name,'s082 첫·끝 프레임 (2)')
            self.assertEqual(transferred.load('s082 첫·끝 프레임'),PARAMS)
            data=json.loads(exported.read_text(encoding='utf-8'))
            self.assertEqual(set(data),{'format','version','name','adjustments'})
            self.assertEqual(set(data['adjustments']),set(dataclasses.asdict(PARAMS)))

    def test_invalid_imports_and_failed_write_leave_existing_presets_intact(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);store=PreparationPresets(root/'presets.json')
            store.save('keep',PARAMS);before=store.path.read_bytes()
            template={'format':SINGLE_FORMAT,'version':1,'name':'bad','adjustments':dataclasses.asdict(PARAMS)}
            malformed=[]
            for value in (True,2,'1'):malformed.append({**template,'version':value})
            for value in (float('nan'),float('inf'),0,True,'1.2'):
                malformed.append({**template,'adjustments':{**template['adjustments'],'gamma':value}})
            partial=dict(template['adjustments']);partial.pop('highlights')
            malformed.append({**template,'adjustments':partial})
            malformed.append({**template,'adjustments':{**template['adjustments'],'unexpected':1}})
            bad=root/'bad.json'
            for data in malformed:
                bad.write_text(json.dumps(data),encoding='utf-8')
                with self.assertRaises(ValueError):store.import_file(bad)
                self.assertEqual(store.path.read_bytes(),before)
            with patch('preparation_presets.os.replace',side_effect=OSError('write failed')):
                with self.assertRaises(OSError):store.save('keep',ImageAdjustments())
            self.assertEqual(store.path.read_bytes(),before)
            self.assertFalse(list(root.glob('*.tmp')))
            with self.assertRaises(ValueError):store.export(root/'frame.png','name',PARAMS)
            with self.assertRaises(ValueError):store.export(store.path,'name',PARAMS)


@unittest.skipUnless(find_ffmpeg(),'FFmpeg required')
class PresetGuiTests(unittest.TestCase):
    def test_first_and_end_frame_share_adjustments_and_preview_viewport(self):
        from video_upscaler_gui import VideoUpscalerApp
        with tempfile.TemporaryDirectory() as folder:
            directory=Path(folder);first=directory/'first.png';end=directory/'end.png'
            Image.new('RGB',(1600,900),(40,70,120)).save(first)
            Image.new('RGB',(1600,900),(80,100,140)).save(end)
            root=Tk();root.withdraw();editor=None;errors=[]
            def pump(condition):
                deadline=time.monotonic()+10
                while time.monotonic()<deadline:
                    root.update();time.sleep(.01)
                    self.assertFalse(errors,errors)
                    if condition():return
                self.fail(editor.status.get())
            try:
                with patch('video_upscaler_gui.messagebox.showerror',side_effect=lambda *a,**kw:errors.append(a)):
                    app=VideoUpscalerApp(root)
                    app.prep_preset_store=PreparationPresets(directory/'presets.json')
                    app.prep_input.set(str(first));app._default_preparation_output()
                    app._apply_preparation_preset('s082 첫·끝',PARAMS);app._save_preparation_preset()
                    first_settings=app._preparation_settings()
                    self.assertEqual(first_settings.prep_adjustments,PARAMS)
                    app._preview_preparation();editor=app.prep_editor;editor.window.attributes('-alpha',0)
                    editor.mode.set('보정만');editor.schedule(0)
                    pump(lambda:editor.applied_version==editor.version)
                    self.assertEqual(len(app.prep_preset_boxes),2)
                    self.assertEqual(str(app.prep_preset_boxes[-1].cget('style')),'Comparison.TCombobox')
                    app.prep_input.set(str(end));app._default_preparation_output()
                    app.prep_format.set('PNG 16비트 (보관용)');app._reset_preparation(False)
                    pump(lambda:editor.applied_version==editor.version and editor.source_label.get()==str(end))
                    editor.wheel_zoom(2,400,300)
                    editor.press(SimpleNamespace(x=100,y=100));editor.drag(SimpleNamespace(x=160,y=130));editor.release()
                    pump(lambda:editor.applied_version==editor.version)
                    view=(editor.zoom_scale,editor.pan,editor.image_box)
                    output=(app.prep_input.get(),app.prep_output.get(),app.prep_format.get())
                    app.prep_preset_name.set('s082 첫·끝');app._load_preparation_preset()
                    pump(lambda:editor.applied_version==editor.version)
                    self.assertEqual(app._preparation_adjustments(),PARAMS)
                    self.assertEqual(app._preparation_settings().prep_adjustments,first_settings.prep_adjustments)
                    self.assertEqual((app.prep_input.get(),app.prep_output.get(),app.prep_format.get()),output)
                    self.assertEqual((editor.zoom_scale,editor.pan,editor.image_box),view)
                    self.assertEqual(editor.decode_count,2)
                    exported=directory/'share.json'
                    with patch('video_upscaler_gui.filedialog.asksaveasfilename',return_value=str(exported)):
                        app._export_preparation_preset()
                    app._reset_preparation(False)
                    with patch('video_upscaler_gui.filedialog.askopenfilename',return_value=str(exported)):
                        app._import_preparation_preset()
                    self.assertEqual(app.prep_preset_name.get(),'s082 첫·끝 (2)')
                    self.assertEqual(app._preparation_adjustments(),PARAMS)
                    for combo in app.prep_preset_boxes:
                        self.assertEqual(tuple(combo.cget('values')),('s082 첫·끝','s082 첫·끝 (2)'))
                    before=app.prep_preset_store.path.read_bytes();name=app.prep_preset_name.get()
                    bad=directory/'bad.json';bad.write_text('{"version":999}',encoding='utf-8')
                    with patch('video_upscaler_gui.filedialog.askopenfilename',return_value=str(bad)),patch('video_upscaler_gui.messagebox.showerror') as error:
                        app._import_preparation_preset();self.assertTrue(error.called)
                    self.assertEqual(app._preparation_adjustments(),PARAMS)
                    self.assertEqual(app.prep_preset_name.get(),name)
                    self.assertEqual(app.prep_preset_store.path.read_bytes(),before)
            finally:
                if editor and not editor.closed:editor.close();editor.thread.join(timeout=2)
                for timer in root.tk.call('after','info'):root.after_cancel(timer)
                root.destroy()


if __name__=='__main__':unittest.main()
