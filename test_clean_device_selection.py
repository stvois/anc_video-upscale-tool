"""Mode checkboxes select a valid recommended filter without changing encoding."""
import unittest
from tkinter import Tk,Checkbutton
from video_upscaler_gui import VideoUpscalerApp


class CleanDeviceSelectionTests(unittest.TestCase):
    def test_checkbox_routing_manual_override_and_general_mode(self):
        root=Tk();root.withdraw()
        try:
            app=VideoUpscalerApp(root)
            def widgets(parent):
                for child in parent.winfo_children():
                    yield child;yield from widgets(child)
            buttons={}
            for widget in widgets(app.clean_tab):
                if isinstance(widget,Checkbutton):
                    text=str(widget.cget('text'))
                    for key,prefix in (('shadow','암부 얼룩'),('glow','발광부 갈라짐'),('combined','통합 완화')):
                        if text.startswith(prefix):buttons[key]=widget
            self.assertEqual(set(buttons),{'shadow','glow','combined'})
            flags={'shadow':app.clean_shadow_only,'glow':app.clean_glow_only,'combined':app.clean_combined}
            app.clean_hardware_encode.set(False)
            for key,expected in (('shadow','cpu'),('glow','cuda'),('combined','cuda'),('shadow','cpu'),('combined','cuda')):
                buttons[key].invoke()
                self.assertEqual(app._clean_settings().filter_device,expected)
                self.assertEqual({k:v.get() for k,v in flags.items()},{k:k==key for k in flags})
                self.assertFalse(app.clean_hardware_encode.get())
            # Users can override the recommendation after selecting a mode.
            app.clean_filter_device.set('CPU (기존 방식)')
            app.clean_quality.set('작은 용량')
            self.assertEqual(app._clean_settings().filter_device,'cpu')
            buttons['combined'].invoke()
            self.assertFalse(any(v.get() for v in flags.values()))
            self.assertEqual(app._clean_settings().filter_device,'cpu')
            # Re-enable from format-only mode and reset cleanly back to none.
            for key,expected in (('shadow','cpu'),('glow','cuda'),('combined','cuda')):
                app.clean_strength.set('처리 안 함 (형식 변환만)')
                buttons[key].invoke()
                self.assertEqual(app._clean_settings().strength,'balanced')
                self.assertEqual(app._clean_settings().filter_device,expected)
                buttons[key].invoke()
                self.assertEqual(app._clean_settings().filter_device,'cpu')
            buttons['glow'].invoke()
            app.clean_strength.set('처리 안 함 (형식 변환만)')
            self.assertFalse(any(v.get() for v in flags.values()))
            self.assertEqual(app._clean_settings().filter_device,'cpu')
        finally:
            for timer in root.tk.call('after','info'):root.after_cancel(timer)
            root.destroy()


if __name__=='__main__':unittest.main()
