"""Synthetic surfaces and fake bridges only: no desktop capture or input."""
import ctypes
import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import numpy as np
from av import VideoFrame

from remmie.cursor import Pointer, Shape, ShapeInfo, ObservedDuplicator, observe, read_shape
from remmie.capture import AdaptiveCapture
from remmie.service_bridge import BridgeCapture
from remmie.session import DesktopSession


class PointerTests(unittest.TestCase):
    def pointer(self, shape, position=(0, 0)):
        p = Pointer(); p.visible = True; p.shape = shape; p.position = position
        return p

    def test_color_alpha_pitch_and_restore_on_error(self):
        p = self.pointer(Shape(2, 1, 1, 8, bytes([200, 100, 50, 128, 9, 9, 9, 9])))
        frame = np.full((2, 2, 4), 20, np.uint8)
        original = frame.copy()
        with self.assertRaisesRegex(RuntimeError, 'encoder'):
            with p.paint(frame):
                np.testing.assert_array_equal(frame[0, 0, :3], [110, 60, 35])
                raise RuntimeError('encoder')
        np.testing.assert_array_equal(frame, original)

    def test_masked_color_replaces_or_xors_background(self):
        p = self.pointer(Shape(4, 2, 1, 8, bytes([1, 2, 3, 0, 15, 15, 15, 255])))
        frame = np.full((1, 2, 4), 10, np.uint8)
        with p.paint(frame):
            np.testing.assert_array_equal(frame[0, :, :3], [[1, 2, 3], [5, 5, 5]])
        self.assertTrue(np.all(frame == 10))

    def test_monochrome_transparent_black_white_and_inverted(self):
        p = self.pointer(Shape(1, 4, 2, 1, bytes([0b10010000, 0b00110000])))
        frame = np.full((1, 4, 4), 10, np.uint8)
        with p.paint(frame):
            np.testing.assert_array_equal(frame[0, :, 0], [10, 0, 255, 245])

    def test_negative_origin_and_right_bottom_clipping(self):
        icon = bytes([255, 255, 255, 255]) * 4
        p = self.pointer(Shape(2, 2, 2, 8, icon), (-1, -1))
        frame = np.zeros((2, 2, 4), np.uint8)
        for position, expected in [((-1, -1), (0, 0)), ((1, 1), (1, 1))]:
            p.position = position
            with p.paint(frame):
                self.assertEqual(np.count_nonzero(frame[:, :, 0]), 1)
                self.assertEqual(frame[expected][0], 255)
            self.assertFalse(frame.any())

    def test_hidden_embedded_and_off_monitor_pointer_leave_pixels_untouched(self):
        p = self.pointer(Shape(2, 1, 1, 4, bytes([255] * 4)))
        frame = np.zeros((2, 2, 4), np.uint8)
        for visible, position in [(False, (0, 0)), (True, (3, 0)), (True, (-2, 0))]:
            p.visible, p.position = visible, position
            with p.paint(frame): self.assertFalse(frame.any())

    def test_invalid_shapes_rejected(self):
        for args in [(3, 1, 1, 4, bytes(4)), (1, 1, 3, 1, bytes(3)),
                     (2, 2, 1, 4, bytes(8)), (2, 1, 1, 4, b'')]:
            with self.assertRaises(ValueError): Shape(*args)

    def test_zero_mouse_timestamp_retains_state_and_shape_failure_hides_pointer(self):
        p = Pointer()
        info = NS(LastMouseUpdateTime=1, PointerPosition=NS(Visible=1, Position=NS(x=7, y=9)), PointerShapeBufferSize=4)
        p.update(info, None, lambda *_: Shape(2, 1, 1, 4, bytes([255] * 4)))
        info.LastMouseUpdateTime = 0; info.PointerShapeBufferSize = 0
        info.PointerPosition.Visible = 0
        p.update(info, None)
        self.assertTrue(p.visible); self.assertEqual(p.position, (7, 9))
        info.PointerShapeBufferSize = 4
        original = NS(AcquireNextFrame=lambda *_: None)
        wrapped = ObservedDuplicator(original, p, lambda *_: (_ for _ in ()).throw(OSError('shape')))
        with self.assertLogs('remmie.cursor', level='WARNING'):
            wrapped.AcquireNextFrame(0, NS(_obj=info), None)
        self.assertFalse(p.visible); self.assertIsNone(p.shape)

    def test_observer_reads_shape_before_release_and_rebinds_after_recovery(self):
        events = []
        info = NS(LastMouseUpdateTime=1, PointerPosition=NS(Visible=1, Position=NS(x=2, y=3)), PointerShapeBufferSize=4)
        original = NS(AcquireNextFrame=lambda *_: events.append('acquire'), ReleaseFrame=lambda: events.append('release'))
        p = Pointer()
        wrapped = ObservedDuplicator(original, p, lambda *_: events.append('shape') or Shape(2, 1, 1, 4, bytes(4)))
        wrapped.AcquireNextFrame(0, NS(_obj=info), None); wrapped.ReleaseFrame()
        self.assertEqual(events, ['acquire', 'shape', 'release'])
        camera = NS(_duplicator=NS(duplicator=original))
        observe(camera, p); first = camera._duplicator.duplicator
        observe(camera, p); self.assertIs(camera._duplicator.duplicator, first)
        camera._duplicator = NS(duplicator=original)
        observe(camera, p); self.assertIsNone(p.shape); self.assertFalse(p.visible)

    def test_native_shape_vtable_contract_with_synthetic_com_object(self):
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_uint,
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ShapeInfo))
        def callback(this, size, data, required, info):
            self.assertEqual(size, 4)
            ctypes.memmove(data, bytes([1, 2, 3, 255]), 4)
            required[0] = 4
            info.contents.Type = 2; info.contents.Width = 1
            info.contents.Height = 1; info.contents.Pitch = 4
            return 0
        function = callback_type(callback)
        table = (ctypes.c_void_p * 15)(); table[11] = ctypes.cast(function, ctypes.c_void_p)
        instance = ctypes.pointer(ctypes.cast(table, ctypes.POINTER(ctypes.c_void_p)))
        self.assertEqual(read_shape(instance, 4), Shape(2, 1, 1, 4, bytes([1, 2, 3, 255])))
        self.assertEqual(ctypes.sizeof(ShapeInfo), 24)

    def test_missing_initial_shape_is_requested_even_without_shape_change(self):
        p = Pointer(); sizes = []
        info = NS(LastMouseUpdateTime=1, PointerPosition=NS(Visible=1, Position=NS(x=0, y=0)), PointerShapeBufferSize=0)
        p.update(info, None, lambda _, size: sizes.append(size) or Shape(2, 1, 1, 4, bytes(4)))
        self.assertIsNotNone(p.shape); self.assertEqual(sizes, [1024 * 1024])


class CaptureTests(unittest.TestCase):
    def fixture(self):
        bridge = NS(call=lambda *_args, **_kw: ({'protocol': 2, 'desktop': 'Default'}, b''))
        capture = AdaptiveCapture(bridge, 1, 8, 8)
        base = np.zeros((8, 8, 4), np.uint8)
        capture.geometry = (-100, 10, 8, 8)
        sequence = [base, None, None, None, None, None]
        capture.camera = NS(grab=lambda **_: sequence.pop(0), release=lambda: None)
        capture.pointer.visible = True
        capture.pointer.shape = Shape(2, 1, 1, 4, bytes([255] * 4))
        return capture, base

    def test_static_surface_cursor_move_hide_and_unlock_rebuild_without_trails(self):
        capture, base = self.fixture(); rendered = []
        def encode(raw, w, h, *_):
            rendered.append(np.frombuffer(raw, np.uint8).reshape(h, w, 4).copy())
            return VideoFrame(w, h, 'yuv420p')
        with patch('remmie.capture.observe'), patch('remmie.capture.bgra_frame', side_effect=encode):
            capture.set_relative_cursor(True); first, bounds = capture.grab()
            self.assertEqual(bounds, (-100, 10, 8, 8)); self.assertEqual(rendered[-1][0, 0, 0], 255)
            capture.pointer.position = (3, 4); capture.pointer.revision += 1
            capture.grab(); self.assertEqual(rendered[-1][4, 3, 0], 255)
            self.assertEqual(rendered[-1][0, 0, 0], 0)
            capture.pointer.visible = False; capture.pointer.revision += 1
            capture.grab(); self.assertFalse(rendered[-1].any())
            capture.pointer.visible = True; capture.pointer.revision += 1
            capture.grab(); capture.set_relative_cursor(False); capture.grab()
            self.assertFalse(rendered[-1].any())
            retained = capture.cached; reused, _ = capture.grab()
            self.assertIsNot(reused, retained)
            self.assertEqual(len(rendered), 5)
        self.assertFalse(base.any())

    def test_secure_desktop_discards_pointer_and_uses_worker(self):
        capture, _ = self.fixture(); capture.set_relative_cursor(True)
        capture.bridge.call = lambda *_args, **_kw: ({'protocol': 2, 'desktop': 'Winlogon'}, b'')
        with patch.object(BridgeCapture, 'grab', return_value=('secure', (0, 0, 8, 8))) as fallback:
            self.assertEqual(capture.grab()[0], 'secure'); fallback.assert_called_once()
        self.assertIsNone(capture.pixels); self.assertIsNone(capture.pointer.shape)

    def test_worker_receives_explicit_cursor_flag_and_rejects_non_boolean_mode(self):
        calls = []
        capture = BridgeCapture(NS(call=lambda op, **fields: (calls.append(fields) or
            ({'width': 2, 'height': 2, 'left': 0, 'top': 0}, bytes(16)))), 1, 2, 2)
        capture.grab(); capture.set_relative_cursor(True); capture.grab()
        self.assertEqual([c['cursor'] for c in calls], [False, True])
        with self.assertRaises(ValueError): capture.set_relative_cursor(1)


class SessionTests(unittest.TestCase):
    def test_cursor_control_requires_authenticated_active_mouse_permission_and_boolean(self):
        calls = []
        session = DesktopSession.__new__(DesktopSession)
        session.close_task = None; session.authenticated = True; session.handover_from = None
        session.permissions = {'mouse': True}; session.track = NS(capture=NS(set_relative_cursor=calls.append))
        session.manager = NS(active=session, allow_input=True, input_policy={'immersive_mouse':True})
        def send(value): session.receive(json.dumps({'type': 'relative-cursor', 'enabled': value}))
        send(True); send(False); self.assertEqual(calls, [True, False])
        send(1); send('true'); self.assertEqual(len(calls), 2)
        for field in ('auth', 'active', 'input', 'permission'):
            session.authenticated = field != 'auth'
            session.manager.active = None if field == 'active' else session
            session.manager.allow_input = field != 'input'
            session.permissions['mouse'] = field != 'permission'
            send(True)
        self.assertEqual(calls, [True, False])


if __name__ == '__main__': unittest.main()
