from contextlib import closing
import tempfile
import threading
import time
import unittest
from pathlib import Path
import sqlite3
from unittest.mock import Mock, patch

import cv2
import numpy as np
import qrcode
import zxingcpp
from kivy.metrics import dp

from main import QRApp
from services.image_processor import ImageProcessingError, ImageProcessor
from services.qr_decoder import QRDecoder
from services.qr_type_detector import detect_qr_type, is_valid_http_url
from screens.scanner_screen import (
    SYMBOL_FONT,
    CameraSpinnerOption,
    CropSelectionWidget,
    ScannerScreen,
)
from services.camera_service import CameraService


class QRTypeDetectorTests(unittest.TestCase):
    def test_valid_payload_types_are_detected_by_structure(self):
        examples = (
            ("https://example.com/path", "URL"),
            ("https://wa.me/15551234567", "WhatsApp"),
            ("WIFI:T:WPA;S:Office;P:secret;;", "Wi-Fi"),
            ("SMSTO:+15551234567:Hello", "SMS"),
            ("sms:+15551234567?body=Hello", "SMS"),
            ("mailto:person@example.com", "Email"),
            ("BEGIN:VCARD\nFN:Example Person\nTEL:+15551234567\nEND:VCARD", "Contact"),
            ("tel:+15551234567", "Phone"),
            ("geo:45.0,-73.0", "Location"),
            ("plain text", "Text"),
            ("URL is just a word", "Text"),
        )
        for payload, expected in examples:
            with self.subTest(payload=payload):
                self.assertEqual(detect_qr_type(payload)["type"], expected)

    def test_wifi_escaped_values_and_invalid_urls(self):
        result = detect_qr_type(r"WIFI:T:WPA;S:Cafe\;Guest;P:secret\;value;;")
        self.assertEqual(result["details"]["ssid"], "Cafe;Guest")
        self.assertEqual(result["details"]["password"], "secret;value")
        self.assertFalse(is_valid_http_url("https://example.com:99999"))
        self.assertFalse(is_valid_http_url("https://"))
        self.assertTrue(is_valid_http_url("https://example.com"))


class ImageProcessingTests(unittest.TestCase):
    def setUp(self):
        self.decoder = QRDecoder()
        self.processor = ImageProcessor(self.decoder)
        self.payload = "https://example.com/small-qr"
        qr_image = np.asarray(qrcode.make(self.payload).convert("RGB"))
        qr_image = cv2.cvtColor(qr_image, cv2.COLOR_RGB2BGR)
        self.small_qr = cv2.resize(
            qr_image,
            (124, 124),
            interpolation=cv2.INTER_NEAREST,
        )
        self.photo = np.full((800, 1100, 3), (190, 205, 210), dtype=np.uint8)
        self.photo[630:754, 900:1024] = self.small_qr

    def test_small_qr_decodes_from_manually_selected_original_pixels(self):
        selected = self.processor.crop(self.photo, (890, 620, 1040, 770))
        self.assertEqual(self.decoder.decode(selected)[0]["data"], self.payload)

    def test_image_without_qr_returns_no_results(self):
        blank = np.full((320, 480, 3), (190, 210, 220), dtype=np.uint8)
        self.assertEqual(self.decoder.decode(blank), [])

    def test_rotation_and_crop_preserve_actual_source_region(self):
        rotated = self.processor.rotate(self.photo, 1)
        self.assertEqual(rotated.shape[:2], (1100, 800))
        selected = self.processor.crop(rotated, (30, 850, 180, 1040))
        self.assertEqual(self.decoder.decode(selected)[0]["data"], self.payload)

    def test_multiple_codes_are_returned_for_user_selection(self):
        first = cv2.cvtColor(
            np.asarray(qrcode.make("first").convert("RGB")),
            cv2.COLOR_RGB2BGR,
        )
        second = cv2.cvtColor(
            np.asarray(qrcode.make("second").convert("RGB")),
            cv2.COLOR_RGB2BGR,
        )
        canvas = np.full(
            (first.shape[0] + 20, first.shape[1] * 2 + 40, 3),
            255,
            dtype=np.uint8,
        )
        canvas[10:10 + first.shape[0], :first.shape[1]] = first
        x = first.shape[1] + 40
        canvas[10:10 + second.shape[0], x:x + second.shape[1]] = second
        values = {code["data"] for code in self.decoder.decode(canvas)}
        self.assertEqual(values, {"first", "second"})

    def test_opencv_fallback_decodes_when_zxing_finds_nothing(self):
        image = cv2.cvtColor(
            np.asarray(qrcode.make("fallback").convert("RGB")),
            cv2.COLOR_RGB2BGR,
        )
        with patch("services.qr_decoder.zxingcpp.read_barcodes", return_value=[]):
            results = self.decoder.decode(image)
        self.assertEqual([result["data"] for result in results], ["fallback"])

    def test_zxing_is_the_primary_decoder(self):
        image = cv2.cvtColor(
            np.asarray(qrcode.make("zxing primary").convert("RGB")),
            cv2.COLOR_RGB2BGR,
        )
        with patch(
            "services.qr_decoder.zxingcpp.read_barcodes",
            wraps=zxingcpp.read_barcodes,
        ) as read_barcodes:
            with patch.object(self.decoder, "_decode_opencv") as fallback:
                results = self.decoder.decode(image)

        self.assertEqual([result["data"] for result in results], ["zxing primary"])
        read_barcodes.assert_called_once()
        fallback.assert_not_called()

    def test_image_loading_uses_opencv_bgr_images(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "photo.png"
            self.assertTrue(cv2.imwrite(str(path), self.photo))

            loaded = self.processor.load(path)

        self.assertIsInstance(loaded, np.ndarray)
        self.assertEqual(loaded.shape, self.photo.shape)
        np.testing.assert_array_equal(loaded, self.photo)

    def test_load_rejects_unsupported_extension(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "photo.gif"
            path.write_bytes(b"not an image")
            with self.assertRaises(ImageProcessingError):
                self.processor.load(path)

class CameraServiceTests(unittest.TestCase):
    def test_windows_camera_tries_opencv_default_backend_first(self):
        class FakeCapture:
            def isOpened(self):
                return True

        capture = FakeCapture()
        with patch("services.camera_service.platform.system", return_value="Windows"):
            with patch(
                "services.camera_service.cv2.VideoCapture",
                return_value=capture,
            ) as open_camera:
                self.assertIs(CameraService._open_camera(0), capture)

        open_camera.assert_called_once_with(0, cv2.CAP_ANY)

    def test_camera_preview_can_run_without_qr_decoding(self):
        class FakeCapture:
            def isOpened(self):
                return True

            def set(self, _property, _value):
                return True

            def read(self):
                time.sleep(1 / 30)
                return True, np.zeros((24, 32, 3), dtype=np.uint8)

            def release(self):
                pass

        decoder = Mock()
        capture = FakeCapture()
        frames = []
        errors = []
        service = CameraService(decoder=decoder)
        with patch("services.camera_service.cv2.VideoCapture", return_value=capture):
            service.start(0, frames.append, None, errors.append)
            time.sleep(0.2)
            service.stop()
            if service._thread:
                service._thread.join(timeout=2)

        self.assertTrue(frames)
        self.assertEqual(errors, [])
        decoder.decode.assert_not_called()

    def test_slow_qr_decode_does_not_stall_camera_preview_frames(self):
        decoded_frames = []

        class FakeCapture:
            def __init__(self):
                self.released = False
                self.release_thread = None

            def isOpened(self):
                return True

            def set(self, _property, _value):
                return True

            def read(self):
                time.sleep(1 / 30)
                return True, np.zeros((24, 32, 3), dtype=np.uint8)

            def release(self):
                self.released = True
                self.release_thread = threading.current_thread().name

        class SlowDecoder:
            def decode(self, frame):
                decoded_frames.append(frame.shape)
                time.sleep(0.2)
                return []

        capture = FakeCapture()
        frames = []
        errors = []
        service = CameraService(decoder=SlowDecoder())
        with patch("services.camera_service.cv2.VideoCapture", return_value=capture):
            service.start(0, frames.append, lambda *_: None, errors.append)
            time.sleep(1.1)
            service.stop()
            deadline = time.monotonic() + 2
            while service._thread and service._thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.01)

        self.assertGreaterEqual(len(frames), 18)
        self.assertGreaterEqual(len(decoded_frames), 2)
        self.assertEqual(errors, [])
        self.assertTrue(capture.released)
        self.assertEqual(capture.release_thread, "qr-camera")
        self.assertFalse(service._thread and service._thread.is_alive())


class ScannerCameraControlsTests(unittest.TestCase):
    def test_scanner_page_restores_camera_and_image_tools(self):
        screen = ScannerScreen()

        self.assertTrue(hasattr(screen, "camera_preview"))
        self.assertTrue(hasattr(screen, "camera_spinner"))
        self.assertTrue(hasattr(screen, "capture_button"))
        self.assertFalse(hasattr(screen, "photo_button"))
        self.assertTrue(hasattr(screen, "choose_photo_button"))
        self.assertTrue(hasattr(screen, "crop_widget"))
        self.assertTrue(hasattr(screen, "portrait_crop_button"))
        self.assertTrue(hasattr(screen, "landscape_crop_button"))
        self.assertTrue(hasattr(screen, "free_crop_button"))
        self.assertTrue(hasattr(screen, "zoom_in_button"))
        self.assertTrue(hasattr(screen, "zoom_out_button"))
        self.assertTrue(hasattr(screen, "live_crop_preview"))
        self.assertTrue(hasattr(screen, "camera_toggle_button"))
        self.assertFalse(hasattr(screen, "rotate_preview_button"))
        self.assertEqual(screen.capture_button.text, "📷")
        self.assertEqual(screen.capture_button.font_name, SYMBOL_FONT)
        self.assertEqual(screen.camera_toggle_button.text, "📷")
        self.assertEqual(screen.camera_toggle_button.font_name, SYMBOL_FONT)
        self.assertIs(screen.camera_spinner.option_cls, CameraSpinnerOption)
        self.assertTrue(hasattr(screen, "result_text"))
        self.assertTrue(hasattr(screen, "status"))

    def test_dragged_file_in_crop_area_uses_shared_image_loader(self):
        screen = ScannerScreen()
        screen._active = True
        screen.crop_preview_card = Mock()
        screen.crop_preview_card.to_widget.return_value = (60, 40)
        screen.crop_preview_card.collide_point.return_value = True
        screen._load_image_path = Mock()

        with patch("screens.scanner_screen.Window", Mock(height=100)):
            screen._on_file_drop(None, b"sample.png", 60, 40)

        screen.crop_preview_card.to_widget.assert_called_once_with(60, 60)
        screen.crop_preview_card.collide_point.assert_called_once_with(60, 40)
        screen._load_image_path.assert_called_once_with("sample.png")

    def test_crop_photo_is_centered_in_drop_area(self):
        screen = ScannerScreen()
        screen.crop_preview_card.pos = (100, 50)
        screen.crop_preview_card.size = (300, 200)
        screen.crop_widget.pos = (100, 50)
        screen.crop_widget.size = (300, 200)
        screen.crop_widget.image = np.zeros((100, 100, 3), dtype=np.uint8)

        geometry = screen.crop_widget._image_geometry()

        self.assertEqual(geometry[:4], (100, 0, 300, 300))

    def test_selected_photo_uses_large_preview_for_crop(self):
        screen = ScannerScreen()
        screen.mode = "photo"
        screen._source_image = np.zeros((100, 100, 3), dtype=np.uint8)

        screen._set_controls()

        self.assertIs(screen.crop_widget.parent, screen.preview_panel)
        self.assertEqual(screen.preview_panel.size_hint_y, 0.66)
        self.assertEqual(screen.crop_card.size_hint_y, 0.34)
        self.assertEqual(screen.crop_toolbar.size_hint_x, 1)
        self.assertEqual(screen.crop_hint.opacity, 1)
        self.assertEqual(screen.live_crop_preview.opacity, 1)
        self.assertEqual(screen.crop_preview_dimensions.opacity, 1)

    def test_available_camera_choices_use_custom_spinner_options(self):
        screen = ScannerScreen()
        screen.camera_spinner.values = ("Camera 1", "Camera 2")
        options = screen.camera_spinner._dropdown.container.children

        self.assertEqual({option.text for option in options}, {"Camera 1", "Camera 2"})
        self.assertTrue(all(isinstance(option, CameraSpinnerOption) for option in options))

    def test_crop_widget_returns_selected_source_bounds(self):
        widget = CropSelectionWidget()
        widget.image = np.zeros((500, 1000, 3), dtype=np.uint8)
        widget._display_rect = (0, 0, 400, 200, 0.4)
        widget._selection_view = (40, 20, 360, 180)

        self.assertEqual(widget.get_crop_bounds(), (100, 50, 900, 450))

    def test_dragging_outside_crop_frame_does_not_create_new_selection(self):
        class Touch:
            def __init__(self, x, y):
                self.x = x
                self.y = y
                self.grab_current = None

            def grab(self, widget):
                self.grab_current = widget

            def ungrab(self, _widget):
                self.grab_current = None

        widget = CropSelectionWidget(size=(100, 100))
        widget.image = np.zeros((100, 100, 3), dtype=np.uint8)
        widget._display_rect = (0, 0, 100, 100, 1)
        widget._selection_view = (10, 10, 90, 90)
        touch = Touch(0, 40)

        self.assertTrue(widget.on_touch_down(touch))
        touch.x, touch.y = 150, 120
        self.assertTrue(widget.on_touch_move(touch))
        self.assertTrue(widget.on_touch_up(touch))

        self.assertEqual(widget._selection_view, (10, 10, 90, 90))

    def test_crop_corner_handles_resize_and_pan_photo(self):
        class Touch:
            def __init__(self, x, y):
                self.x = x
                self.y = y
                self.grab_current = None

            def grab(self, widget):
                self.grab_current = widget

            def ungrab(self, _widget):
                self.grab_current = None

        widget = CropSelectionWidget(size=(100, 100))
        widget.image = np.zeros((100, 100, 3), dtype=np.uint8)
        widget._cover = True
        widget._zoom = 2
        widget._display_rect = (-50, -50, 200, 200, 2)
        widget._selection_view = (10, 10, 90, 90)
        touch = Touch(10, 90)

        widget.on_touch_down(touch)
        touch.x, touch.y = 30, 70
        widget.on_touch_move(touch)
        widget.on_touch_up(touch)
        self.assertEqual(
            widget._handle_positions(),
            (
                (30, 70),
                (90, 70),
                (90, 10),
                (30, 10),
            ),
        )
        self.assertEqual(widget.get_crop_bounds(), (40, 40, 70, 70))

        touch.x, touch.y = 60, 40
        widget.on_touch_down(touch)
        touch.x, touch.y = 70, 40
        widget.on_touch_move(touch)
        widget.on_touch_up(touch)
        self.assertEqual(widget._pan, (10, 0))
        self.assertEqual(widget.get_crop_bounds(), (35, 40, 65, 70))

    def test_crop_frame_edge_drag_pans_photo_without_moving_frame(self):
        class Touch:
            def __init__(self, x, y):
                self.x = x
                self.y = y
                self.grab_current = None

            def grab(self, widget):
                self.grab_current = widget

            def ungrab(self, _widget):
                self.grab_current = None

        widget = CropSelectionWidget(size=(100, 100))
        widget.image = np.zeros((100, 100, 3), dtype=np.uint8)
        widget._cover = True
        widget._zoom = 2
        widget._display_rect = (-50, -50, 200, 200, 2)
        widget._selection_view = (20, 20, 80, 80)
        touch = Touch(35, 80)

        widget.on_touch_down(touch)
        touch.x, touch.y = 45, 70
        widget.on_touch_move(touch)
        widget.on_touch_up(touch)

        self.assertEqual(widget._selection_view, (20, 20, 80, 80))
        self.assertEqual(widget._pan, (10, -10))

    def test_crop_zoom_keeps_pointer_over_same_photo_point(self):
        widget = CropSelectionWidget(size=(100, 100))
        widget.image = np.zeros((100, 100, 3), dtype=np.uint8)
        widget._display_rect = (0, 0, 100, 100, 1)
        widget._selection_view = (10, 10, 90, 90)
        before = widget._source_point((50, 50))

        widget._zoom_at((50, 50), 2)

        after = widget._source_point((50, 50))
        self.assertEqual(widget._zoom, 2)
        self.assertEqual(before, after)

    def test_crop_zoom_out_can_reduce_photo_below_cover_size(self):
        widget = CropSelectionWidget(size=(100, 100))
        widget.image = np.zeros((100, 100, 3), dtype=np.uint8)
        widget._display_rect = (0, 0, 100, 100, 1)
        widget._selection_view = (10, 10, 90, 90)

        widget._zoom_at((50, 50), 0.75)

        self.assertEqual(widget._zoom, 0.75)

    def test_crop_frame_orientation_presets_are_portrait_and_landscape(self):
        widget = CropSelectionWidget(size=(200, 100))

        widget.set_orientation("portrait")
        left, bottom, right, top = widget._selection_view
        portrait_ratio = (right - left) / (top - bottom)
        widget.set_orientation("landscape")
        left, bottom, right, top = widget._selection_view
        landscape_ratio = (right - left) / (top - bottom)

        self.assertAlmostEqual(portrait_ratio, 0.8)
        self.assertAlmostEqual(landscape_ratio, 1.25)

    def test_corner_crop_handle_stays_draggable_on_letterboxed_photo(self):
        class Touch:
            def __init__(self, x, y):
                self.x = x
                self.y = y
                self.grab_current = None

            def grab(self, widget):
                self.grab_current = widget

            def ungrab(self, _widget):
                self.grab_current = None

        widget = CropSelectionWidget(size=(300, 200))
        widget.image = np.zeros((200, 100, 3), dtype=np.uint8)
        widget._cover = False
        widget.set_orientation("landscape")
        left, bottom, right, top = widget._selection_view
        self.assertGreaterEqual(left, 100)
        self.assertLessEqual(right, 200)

        touch = Touch(right, top)
        self.assertTrue(widget.on_touch_down(touch))
        touch.x, touch.y = right - 20, top - 10
        self.assertTrue(widget.on_touch_move(touch))
        self.assertTrue(widget.on_touch_up(touch))

        self.assertLess(widget._selection_view[2], right)
        self.assertLess(widget._selection_view[3], top)

    def test_crop_pinch_gesture_zooms_photo(self):
        class Touch:
            def __init__(self, uid, x, y):
                self.uid = uid
                self.x = x
                self.y = y
                self.grab_current = None

            def grab(self, widget):
                self.grab_current = widget

            def ungrab(self, _widget):
                self.grab_current = None

        widget = CropSelectionWidget(size=(100, 100))
        widget.image = np.zeros((100, 100, 3), dtype=np.uint8)
        widget._display_rect = (0, 0, 100, 100, 1)
        widget._selection_view = (10, 10, 90, 90)
        first = Touch("first", 30, 50)
        second = Touch("second", 70, 50)

        self.assertTrue(widget.on_touch_down(first))
        self.assertTrue(widget.on_touch_down(second))
        second.x = 90
        self.assertTrue(widget.on_touch_move(second))

        self.assertEqual(widget._zoom, 1.5)

    def test_scanner_live_crop_preview_uses_selected_source_pixels(self):
        image = np.arange(20 * 30 * 3, dtype=np.uint8).reshape((20, 30, 3))
        screen = ScannerScreen()
        screen._source_image = image
        screen._pending_crop_bounds = (4, 3, 20, 15)
        screen._set_image_texture = Mock()

        screen._render_crop_preview(0)

        preview = screen._set_image_texture.call_args.args[1]
        np.testing.assert_array_equal(preview, image[3:15, 4:20])
        self.assertEqual(screen.crop_preview_dimensions.text, "16 × 12 px")

    def test_scanner_content_preview_wraps_long_payloads(self):
        screen = ScannerScreen()
        preview = screen.content_preview
        preview.width = 120
        preview.text = "A" * 100
        preview.texture_update()

        self.assertFalse(preview.shorten)
        self.assertEqual(preview.text_size[0], preview.width)
        self.assertGreater(preview.texture_size[1], dp(22))
        self.assertEqual(preview.parent.height, dp(22))

    def test_scanner_crop_shape_buttons_set_portrait_and_landscape_frames(self):
        screen = ScannerScreen()
        screen._source_image = np.zeros((100, 100, 3), dtype=np.uint8)
        screen.preview_panel.size = (300, 200)
        screen._set_controls()

        screen.portrait_crop_button.dispatch("on_release")
        self.assertTrue(screen.portrait_crop_button.selected)
        self.assertFalse(screen.landscape_crop_button.selected)
        left, bottom, right, top = screen.crop_widget._selection_view
        portrait_ratio = (right - left) / (top - bottom)
        screen.landscape_crop_button.dispatch("on_release")
        self.assertTrue(screen.landscape_crop_button.selected)
        self.assertFalse(screen.portrait_crop_button.selected)
        left, bottom, right, top = screen.crop_widget._selection_view
        landscape_ratio = (right - left) / (top - bottom)

        self.assertAlmostEqual(portrait_ratio, 0.8)
        self.assertAlmostEqual(landscape_ratio, 1.25)

    def test_choose_photo_card_expands_then_becomes_side_action(self):
        screen = ScannerScreen()

        self.assertEqual(screen.crop_preview_card.size_hint_x, 1)
        self.assertEqual(screen.crop_toolbar.size_hint_x, 0)
        self.assertEqual(screen.choose_photo_button.size_hint_x, 1)
        self.assertEqual(screen.choose_photo_button.text, "Choose Photo")

        screen._source_image = np.zeros((100, 100, 3), dtype=np.uint8)
        screen.mode = "photo"
        screen._set_controls()

        self.assertEqual(screen.crop_preview_card.size_hint_x, 0.32)
        self.assertEqual(screen.crop_toolbar.size_hint_x, 1)
        self.assertEqual(screen.choose_photo_button.text, "Change Photo")
        self.assertEqual(screen.crop_placeholder.opacity, 1)
        self.assertFalse(screen.crop_placeholder.disabled)
        self.assertEqual(screen.crop_prompt.opacity, 0)
        self.assertEqual(screen.crop_prompt_detail.opacity, 0)
        self.assertEqual(screen.choose_photo_button.opacity, 1)

    def test_crop_touch_point_maps_back_to_widget_position(self):
        widget = CropSelectionWidget(pos=(120, 70))

        self.assertEqual(widget._touch_point(Mock(x=130, y=80)), (130, 80))

    def test_leaving_scanner_stops_camera_and_clears_pending_frame(self):
        screen = ScannerScreen()
        screen._active = True
        screen._camera_started = True
        screen._pending_frame = object()
        screen._camera.stop = Mock()
        refresh_event = Mock()
        screen._preview_event = refresh_event

        screen.on_leave()

        screen._camera.stop.assert_called_once_with()
        refresh_event.cancel.assert_called_once_with()
        self.assertFalse(screen._active)
        self.assertIsNone(screen._pending_frame)
        self.assertFalse(screen._camera_started)

    def test_camera_start_enables_qr_decoder_callback(self):
        screen = ScannerScreen()
        screen._active = True
        screen._camera.stop = Mock()
        screen._camera.start = Mock()
        screen._start_preview_refresh = Mock()

        screen._start_camera(0)

        args = screen._camera.start.call_args.args
        self.assertEqual(args[0], 0)
        self.assertTrue(callable(args[2]))

    def test_custom_camera_button_toggles_selected_camera(self):
        screen = ScannerScreen()
        screen._active = True
        screen._available_cameras = [0]
        screen._selected_camera = 0
        screen._camera.stop = Mock()
        screen._camera.start = Mock()
        screen._start_preview_refresh = Mock()

        screen.camera_toggle_button.dispatch("on_release")

        screen._camera.start.assert_called_once()
        self.assertEqual(screen.camera_state_label.text, "Camera Active")

        screen.camera_toggle_button.dispatch("on_release")

        self.assertFalse(screen._camera_started)
        self.assertEqual(screen.camera_state_label.text, "Start Camera")

    def test_reset_crop_restores_the_full_source_image(self):
        screen = ScannerScreen()
        screen.mode = "photo"
        screen.preview_panel.size = (300, 200)
        image = np.zeros((60, 90, 3), dtype=np.uint8)
        screen._source_image = image
        screen.crop_widget.set_image(image)
        screen._set_controls()
        screen.crop_widget._selection_view = (10, 10, 40, 40)
        screen._process_image = Mock()

        screen.reset_crop_button.dispatch("on_release")

        self.assertEqual(screen.crop_widget.get_crop_bounds(), (0, 0, 90, 60))
        screen._process_image.assert_called_once_with(image)

    def test_decoded_photo_updates_result_choices(self):
        screen = ScannerScreen()
        screen._active = True
        screen.mode = "photo"
        screen._image_generation = 1
        image = np.zeros((32, 32, 3), dtype=np.uint8)

        screen._image_decoded(
            [{"data": "https://example.com", "points": []}],
            image,
            1,
        )

        self.assertEqual(screen._result_data, "https://example.com")
        self.assertEqual(len(screen.result_choices.children), 1)
        self.assertFalse(screen.save_button.disabled)

    def test_photo_without_qr_clears_previous_result(self):
        screen = ScannerScreen()
        screen._active = True
        screen.mode = "photo"
        screen._image_generation = 1
        screen._result_data = "previous"
        screen._result_image = np.zeros((8, 8, 3), dtype=np.uint8)
        image = np.zeros((32, 32, 3), dtype=np.uint8)

        screen._image_decoded([], image, 1)

        self.assertIsNone(screen._result_data)
        self.assertIsNone(screen._result_image)
        self.assertTrue(screen.save_button.disabled)

    def test_mirror_frame_reverses_horizontal_direction(self):
        frame = np.array([[[1, 0, 0], [2, 0, 0]]], dtype=np.uint8)
        mirrored = ScannerScreen._mirror_frame(frame)

        np.testing.assert_array_equal(mirrored, frame[:, ::-1])

    def test_mirror_frame_caps_large_preview_size(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)

        preview = ScannerScreen._mirror_frame(frame)

        self.assertEqual(preview.shape[:2], (720, 1280))


class ScannerHistoryTests(unittest.TestCase):
    def test_saved_scan_is_added_to_existing_history_schema(self):
        root = QRApp().build()
        with tempfile.TemporaryDirectory() as directory:
            root.generated_qr_dir = Path(directory) / "generated"
            root.history_db_path = Path(directory) / "history.sqlite"
            root._initialize_history_database()
            image = np.full((32, 32, 3), 255, dtype=np.uint8)

            saved_path = root.record_scanned_qr(
                image,
                "https://example.com/saved",
                "URL",
            )

            with closing(sqlite3.connect(root.history_db_path)) as connection:
                record = connection.execute(
                    "SELECT file_name, qr_type, qr_content FROM qr_history"
                ).fetchone()
            self.assertTrue(saved_path.is_file())
            self.assertEqual(
                record,
                (saved_path.name, "url", "https://example.com/saved"),
            )


if __name__ == "__main__":
    unittest.main()
