import os
import threading
import webbrowser

import cv2
from kivy.app import App
from kivy.clock import Clock
from kivy.core.clipboard import Clipboard
from kivy.core.window import Window
from kivy.graphics import (
    Color,
    Ellipse,
    InstructionGroup,
    Line,
    Rectangle,
    RoundedRectangle,
)
from kivy.graphics.texture import Texture
from kivy.metrics import dp
from kivy.properties import BooleanProperty
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.image import Image
from kivy.uix.label import Label
from kivy.uix.screenmanager import Screen
from kivy.uix.scrollview import ScrollView
from kivy.uix.spinner import Spinner, SpinnerOption
from kivy.uix.stencilview import StencilView
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget

from services.camera_service import CameraService
from services.image_processor import ImageProcessingError, ImageProcessor
from services.qr_decoder import QRDecoder
from services.qr_type_detector import detect_qr_type, is_valid_http_url


BLUE = (0.12, 0.48, 1, 1)
WHITE = (0.94, 0.96, 1, 1)
MUTED = (0.65, 0.72, 0.84, 1)
PANEL = (0.07, 0.11, 0.18, 1)
SYMBOL_FONT = r"C:\Windows\Fonts\seguisym.ttf"
GLASS = (0.2, 0.3, 0.46, 0.52)


def _button(text, callback, *, disabled=False):
    button = Button(
        text=text,
        size_hint_y=None,
        height=dp(40),
        background_normal="",
        background_color=BLUE if not disabled else PANEL,
        color=WHITE,
        disabled=disabled,
    )
    button.bind(on_release=callback)
    return button


class GlassButton(Button):
    selected = BooleanProperty(False)

    def __init__(self, **kwargs):
        kwargs.setdefault("background_normal", "")
        kwargs.setdefault("background_down", "")
        kwargs.setdefault("background_color", (0, 0, 0, 0))
        kwargs.setdefault("color", WHITE)
        kwargs.setdefault("font_size", "12sp")
        kwargs.setdefault("bold", True)
        super().__init__(**kwargs)
        with self.canvas.before:
            self._surface_fill = Color(*GLASS)
            self._surface = RoundedRectangle(
                pos=self.pos,
                size=self.size,
                radius=[dp(9)],
            )
            self._surface_border_color = Color(0.7, 0.82, 1, 0.3)
            self._surface_border = Line(
                rounded_rectangle=(
                    self.x,
                    self.y,
                    self.width,
                    self.height,
                    dp(9),
                ),
                width=1,
            )
        self.bind(
            pos=self._update_surface,
            size=self._update_surface,
            state=self._update_surface,
            selected=self._update_surface,
        )
        self._update_surface()

    def _update_surface(self, *_args):
        self._surface.pos = self.pos
        self._surface.size = self.size
        self._surface_border.rounded_rectangle = (
            self.x,
            self.y,
            self.width,
            self.height,
            dp(9),
        )
        active = self.selected or self.state == "down"
        self._surface_fill.rgba = BLUE if active else GLASS
        self._surface_border_color.rgba = (
            (0.72, 0.86, 1, 0.78) if active else (0.7, 0.82, 1, 0.3)
        )


def _glass_button(text, callback):
    button = GlassButton(
        text=text,
        size_hint_y=None,
        height=dp(34),
    )
    button.bind(on_release=callback)
    return button


def _panel(widget, color=PANEL):
    with widget.canvas.before:
        Color(*color)
        background = RoundedRectangle(
            pos=widget.pos,
            size=widget.size,
            radius=[dp(12)],
        )
        Color(0.16, 0.25, 0.4, 1)
        border = Line(
            rounded_rectangle=(
                widget.x,
                widget.y,
                widget.width,
                widget.height,
                dp(12),
            ),
            width=1,
        )

    def update(*_args):
        background.pos = widget.pos
        background.size = widget.size
        border.rounded_rectangle = (
            widget.x,
            widget.y,
            widget.width,
            widget.height,
            dp(12),
        )

    widget.bind(pos=update, size=update)


class CameraSpinnerOption(SpinnerOption):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.size_hint_y = None
        self.height = dp(38)
        self.padding = [dp(12), 0]
        self.halign = "left"
        self.valign = "middle"
        self.text_size = self.size
        self.color = WHITE
        self.background_normal = ""
        self.background_down = ""
        self.background_color = (0, 0, 0, 0)
        self.bind(size=self.setter("text_size"))
        _panel(self, (0.065, 0.1, 0.17, 1))


class CropSelectionWidget(StencilView):
    """Show an OpenCV image and let the user drag a crop selection."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.image = None
        self._texture = None
        self._display_rect = (0, 0, 0, 0, 0)
        self._selection = None
        self._selection_view = None
        self._full_image_selection = False
        self._cover = True
        self._zoom = 1.0
        self._pan = (0, 0)
        self._drag_origin = None
        self._drag_selection = None
        self._drag_mode = None
        self._drag_anchor = None
        self._drag_handle = None
        self._drag_pan = None
        self._active_touches = {}
        self._pinch_distance = None
        self._drawing = InstructionGroup()
        self.canvas.add(self._drawing)
        self.register_event_type("on_crop_change")
        self.bind(pos=self._redraw, size=self._redraw)

    def on_crop_change(self, bounds):
        pass

    def set_image(self, image):
        self.image = image.copy()
        self._active_touches.clear()
        self._pinch_distance = None
        preview = ImageProcessor.create_preview(self.image, max_dimension=1400)
        rgb = cv2.cvtColor(preview, cv2.COLOR_BGR2RGB)
        height, width = rgb.shape[:2]
        self._texture = Texture.create(size=(width, height), colorfmt="rgb")
        self._texture.blit_buffer(
            rgb.tobytes(),
            colorfmt="rgb",
            bufferfmt="ubyte",
        )
        self._texture.flip_vertical()
        self._selection = None
        self._selection_view = None
        self._full_image_selection = False
        self._cover = True
        self._zoom = 1.0
        self._pan = (0, 0)
        self._drag_mode = None
        self._redraw()

    def reset_selection(self):
        if self.image is not None:
            self._cover = False
            self._zoom = 1.0
            self._pan = (0, 0)
            self._selection_view = None
            self._full_image_selection = True
            self._drag_mode = None
            self._redraw()

    def reset_view(self):
        self._selection_view = None
        self._full_image_selection = False
        self._drag_mode = None
        self._redraw()

    def set_orientation(self, orientation):
        area = self.parent or self
        left, bottom, right, top = self._visible_image_bounds()
        inset = min(dp(18), max(1, min(right - left, top - bottom)) * 0.08)
        available_width = max(1, right - left - 2 * inset)
        available_height = max(1, top - bottom - 2 * inset)
        aspect = {"portrait": 4 / 5, "landscape": 5 / 4}.get(orientation)
        if aspect is None:
            self._selection_view = (
                left + inset,
                bottom + inset,
                right - inset,
                top - inset,
            )
        else:
            width = min(available_width, available_height * aspect)
            height = width / aspect
            self._selection_view = (
                (left + right) / 2 - width / 2,
                (bottom + top) / 2 - height / 2,
                (left + right) / 2 + width / 2,
                (bottom + top) / 2 + height / 2,
            )
        self._full_image_selection = False
        self._redraw()

    def zoom_by(self, factor):
        area = self.parent or self
        self._zoom_at(area.center, factor)

    def get_crop_bounds(self):
        if self.image is None or self._selection_view is None:
            raise ImageProcessingError("Import or capture an image before cropping.")
        left, bottom, right, top = self._selection_view
        top_left = self._source_point((left, top), clamp=True)
        bottom_right = self._source_point((right, bottom), clamp=True)
        if top_left is None or bottom_right is None:
            raise ImageProcessingError("The crop area is outside the image.")
        self._selection = (
            int(round(top_left[0])),
            int(round(top_left[1])),
            int(round(bottom_right[0])),
            int(round(bottom_right[1])),
        )
        return tuple(self._selection)

    def _image_geometry(self):
        area = self.parent or self
        if self.image is None or area.width <= 0 or area.height <= 0:
            return None
        height, width = self.image.shape[:2]
        fit_scale = (
            max(area.width / width, area.height / height)
            if self._cover
            else min(area.width / width, area.height / height)
        )
        scale = fit_scale * self._zoom
        display_width = width * scale
        display_height = height * scale
        pan_x, pan_y = self._pan
        x = area.center_x - display_width / 2 + pan_x
        y = area.center_y - display_height / 2 + pan_y
        return x, y, display_width, display_height, scale

    def _redraw(self, *_args):
        self._drawing.clear()
        geometry = self._image_geometry()
        if geometry is None:
            return

        x, y, display_width, display_height, scale = geometry
        self._display_rect = geometry
        if self._selection_view is None:
            area = self.parent or self
            if self._full_image_selection:
                self._selection_view = (
                    x,
                    y,
                    x + display_width,
                    y + display_height,
                )
            else:
                inset = min(dp(18), min(area.width, area.height) * 0.08)
                self._selection_view = (
                    area.x + inset,
                    area.y + inset,
                    area.right - inset,
                    area.top - inset,
                )
        if self._texture is None:
            self._update_source_selection()
            self.dispatch("on_crop_change", self._selection)
            return
        self._drawing.add(Color(1, 1, 1, 1))
        self._drawing.add(
            Rectangle(
                pos=(x, y),
                size=(display_width, display_height),
                texture=self._texture,
            )
        )
        left, bottom, right, top = self._selection_view
        self._drawing.add(Color(*BLUE))
        self._drawing.add(
            Line(
                rectangle=(left, bottom, right - left, top - bottom),
                width=dp(2),
            )
        )
        handle_radius = dp(7)
        for center_x, center_y in self._handle_positions():
            self._drawing.add(Color(*BLUE))
            self._drawing.add(
                Ellipse(
                    pos=(
                        center_x - handle_radius,
                        center_y - handle_radius,
                    ),
                    size=(handle_radius * 2, handle_radius * 2),
                )
            )
            self._drawing.add(Color(*WHITE))
            self._drawing.add(
                Line(
                    circle=(center_x, center_y, handle_radius),
                    width=dp(1),
                )
            )
        self._update_source_selection()
        self.dispatch("on_crop_change", self._selection)

    def _handle_positions(self):
        if self._selection_view is None:
            return ()
        left, bottom, right, top = self._selection_view
        return (
            (left, top),
            (right, top),
            (right, bottom),
            (left, bottom),
        )

    def _source_point(self, point, clamp=False):
        geometry = self._display_rect
        x, y, width, height, scale = geometry
        if scale <= 0:
            return None
        if not clamp and not (
            x <= point[0] <= x + width and y <= point[1] <= y + height
        ):
            return None
        image_height, image_width = self.image.shape[:2]
        point_x = min(x + width, max(x, point[0]))
        point_y = min(y + height, max(y, point[1]))
        source_x = (point_x - x) / scale
        source_y = image_height - (point_y - y) / scale
        return (
            min(image_width, max(0, source_x)),
            min(image_height, max(0, source_y)),
        )

    def _visible_image_bounds(self):
        area = self.parent or self
        geometry = self._image_geometry()
        if geometry is None:
            return area.x, area.y, area.right, area.top
        x, y, width, height, _scale = geometry
        return (
            max(area.x, x),
            max(area.y, y),
            min(area.right, x + width),
            min(area.top, y + height),
        )

    def _update_source_selection(self):
        if self._selection_view is None:
            self._selection = None
            return
        left, bottom, right, top = self._selection_view
        top_left = self._source_point((left, top), clamp=True)
        bottom_right = self._source_point((right, bottom), clamp=True)
        if top_left is not None and bottom_right is not None:
            self._selection = (
                int(round(top_left[0])),
                int(round(top_left[1])),
                int(round(bottom_right[0])),
                int(round(bottom_right[1])),
            )

    def _hit_handle(self, point):
        radius = dp(12)
        for index, handle in enumerate(self._handle_positions()):
            if (
                (point[0] - handle[0]) ** 2
                + (point[1] - handle[1]) ** 2
                <= radius ** 2
            ):
                return ("top_left", "top_right", "bottom_right", "bottom_left")[index]
        return None

    def _clamp_to_area(self, point):
        left, bottom, right, top = self._visible_image_bounds()
        return (
            min(right, max(left, point[0])),
            min(top, max(bottom, point[1])),
        )

    def _clamp_pan(self, pan):
        area = self.parent or self
        geometry = self._image_geometry()
        if geometry is None:
            return 0, 0
        max_x = max(0, (geometry[2] - area.width) / 2)
        max_y = max(0, (geometry[3] - area.height) / 2)
        return (
            min(max_x, max(-max_x, pan[0])),
            min(max_y, max(-max_y, pan[1])),
        )

    def _zoom_at(self, point, factor):
        source_point = self._source_point(point, clamp=True)
        if source_point is None:
            return
        self._zoom = min(4.0, max(0.5, self._zoom * factor))
        geometry = self._image_geometry()
        if geometry is None:
            return
        area = self.parent or self
        image_height, image_width = self.image.shape[:2]
        source_x, source_y = source_point
        scale = geometry[4]
        self._pan = (
            point[0] - source_x * scale
            - (area.center_x - image_width * scale / 2),
            point[1] - (image_height - source_y) * scale
            - (area.center_y - image_height * scale / 2),
        )
        self._pan = self._clamp_pan(self._pan)
        self._redraw()

    def _update_selection(self, point):
        x1, y1 = self._clamp_to_area(point)
        x0, y0 = self._drag_origin
        if self._drag_mode == "pan":
            pan_x, pan_y = self._drag_pan
            self._pan = self._clamp_pan(
                (pan_x + x1 - x0, pan_y + y1 - y0)
            )
        elif self._drag_mode == "handle":
            anchor_x, anchor_y = self._drag_anchor
            self._selection_view = (
                min(x1, anchor_x),
                min(y1, anchor_y),
                max(x1, anchor_x),
                max(y1, anchor_y),
            )
        self._redraw()

    def _touch_point(self, touch):
        local_x, local_y = self.to_widget(touch.x, touch.y, relative=True)
        return self.x + local_x, self.y + local_y

    def on_touch_down(self, touch):
        point = self._touch_point(touch)
        if getattr(touch, "is_mouse_scrolling", False):
            factor = 1.15 if touch.button == "scrollup" else 1 / 1.15
            self._zoom_at(point, factor)
            return True
        handle = self._hit_handle(point)
        source_point = self._source_point(point)
        if source_point is None and handle is None:
            return super().on_touch_down(touch)
        touch_id = getattr(touch, "uid", id(touch))
        if self._active_touches:
            self._active_touches[touch_id] = point
            self._drag_mode = "pinch"
            points = tuple(self._active_touches.values())[:2]
            self._pinch_distance = max(
                1,
                ((points[0][0] - points[1][0]) ** 2
                 + (points[0][1] - points[1][1]) ** 2) ** 0.5,
            )
            touch.grab(self)
            return True
        self._active_touches[touch_id] = point
        self._drag_origin = point
        self._drag_selection = self._selection_view
        if handle is not None:
            self._drag_mode = "handle"
            left, bottom, right, top = self._selection_view
            self._drag_anchor = {
                "top_left": (right, bottom),
                "top_right": (left, bottom),
                "bottom_right": (left, top),
                "bottom_left": (right, top),
            }[handle]
            self._drag_handle = handle
        else:
            self._drag_mode = "pan"
            self._drag_pan = self._pan
        touch.grab(self)
        self._redraw()
        return True

    def on_touch_move(self, touch):
        if touch.grab_current is not self or self._drag_mode is None:
            return super().on_touch_move(touch)
        touch_id = getattr(touch, "uid", id(touch))
        if self._drag_mode == "pinch":
            self._active_touches[touch_id] = self._touch_point(touch)
            if len(self._active_touches) >= 2 and self._pinch_distance:
                first, second = tuple(self._active_touches.values())[:2]
                distance = max(
                    1,
                    ((first[0] - second[0]) ** 2
                     + (first[1] - second[1]) ** 2) ** 0.5,
                )
                midpoint = (
                    (first[0] + second[0]) / 2,
                    (first[1] + second[1]) / 2,
                )
                self._zoom_at(midpoint, distance / self._pinch_distance)
                self._pinch_distance = distance
            return True
        self._active_touches[touch_id] = self._touch_point(touch)
        self._update_selection(self._touch_point(touch))
        return True

    def on_touch_up(self, touch):
        if touch.grab_current is not self:
            return super().on_touch_up(touch)
        touch_id = getattr(touch, "uid", id(touch))
        if self._drag_mode == "pinch":
            touch.ungrab(self)
            self._active_touches.clear()
            self._pinch_distance = None
            self._drag_origin = None
            self._drag_selection = None
            self._drag_mode = None
            self._drag_anchor = None
            self._drag_handle = None
            self._drag_pan = None
            self._redraw()
            return True
        previous_selection = self._drag_selection
        if self._drag_mode is not None:
            self._update_selection(self._touch_point(touch))
            left, bottom, right, top = self._selection_view
            if right - left < 2 or top - bottom < 2:
                self._selection_view = previous_selection
        touch.ungrab(self)
        self._active_touches.pop(touch_id, None)
        self._drag_origin = None
        self._drag_selection = None
        self._drag_mode = None
        self._drag_anchor = None
        self._drag_handle = None
        self._drag_pan = None
        self._redraw()
        return True


class ScannerScreen(Screen):
    """Camera and imported-image QR scanner."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._decoder = QRDecoder()
        self._processor = ImageProcessor(self._decoder)
        self._camera = CameraService(decoder=self._decoder)
        self._active = False
        self._camera_started = False
        self._enumerating = False
        self._generation = 0
        self._image_generation = 0
        self._available_cameras = []
        self._selected_camera = None
        self._drop_handler_bound = False
        self._crop_orientation = "free"
        self.mode = "camera"
        self._frame_lock = threading.Lock()
        self._pending_frame = None
        self._camera_frame = None
        self._preview_event = None
        self._source_image = None
        self._result_image = None
        self._result_data = None
        self._result_type = None
        self._crop_preview_event = None
        self._pending_crop_bounds = None
        self._build_ui()

    def _build_ui(self):
        root = BoxLayout(
            orientation="vertical",
            padding=[dp(18), dp(6), dp(18), dp(14)],
            spacing=dp(10),
        )
        _panel(root, (0.035, 0.065, 0.12, 1))
        self.add_widget(root)

        header = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(52),
            spacing=dp(12),
        )
        header.add_widget(Image(
            source="assets/images/scanner.png",
            size_hint=(None, None),
            size=(dp(42), dp(42)),
        ))
        title_box = BoxLayout(orientation="vertical", spacing=dp(1))
        title_box.add_widget(Label(
            text="QR Code Scanner",
            color=WHITE,
            font_size="21sp",
            bold=True,
            halign="left",
            valign="middle",
            text_size=(None, None),
        ))
        title_box.add_widget(Label(
            text="Scan QR code using camera or select an image",
            color=MUTED,
            font_size="12sp",
            halign="left",
            valign="middle",
            text_size=(None, None),
        ))
        header.add_widget(title_box)
        root.add_widget(header)

        tabs = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(42),
            spacing=dp(8),
        )
        self.camera_button = _button("Camera", self._camera_action)
        tabs.add_widget(self.camera_button)
        root.add_widget(tabs)

        body = BoxLayout(orientation="horizontal", spacing=dp(14))
        root.add_widget(body)
        left_column = BoxLayout(
            orientation="vertical",
            size_hint_x=0.56,
            spacing=dp(10),
        )
        body.add_widget(left_column)

        preview_panel = FloatLayout(size_hint_y=0.66)
        _panel(preview_panel)
        self.preview_panel = preview_panel
        left_column.add_widget(preview_panel)
        self.camera_preview = Image(
            fit_mode="contain",
            size_hint=(1, 1),
            pos_hint={"x": 0, "y": 0},
            opacity=0,
        )
        preview_panel.add_widget(self.camera_preview)
        self.status = Label(
            text="",
            color=WHITE,
            size_hint=(0.88, None),
            height=dp(44),
            pos_hint={"center_x": 0.5, "center_y": 0.58},
            opacity=0,
            halign="center",
            valign="middle",
            text_size=(None, None),
        )
        preview_panel.add_widget(self.status)
        camera_badge = BoxLayout(
            orientation="horizontal",
            size_hint=(None, None),
            size=(dp(282), dp(32)),
            padding=[dp(7), 0],
            pos_hint={"right": 0.97, "top": 0.96},
        )
        _panel(camera_badge, (0.035, 0.09, 0.07, 0.95))
        self.camera_badge = camera_badge
        preview_panel.add_widget(camera_badge)
        self.camera_status_dot = Label(
            text="●",
            size_hint_x=None,
            width=dp(16),
            color=(0.12, 0.85, 0.38, 1),
            font_name=SYMBOL_FONT,
        )
        camera_badge.add_widget(self.camera_status_dot)
        self.camera_toggle_button = _button(
            "📷",
            self._camera_action,
        )
        self.camera_toggle_button.size_hint = (None, 1)
        self.camera_toggle_button.width = dp(32)
        self.camera_toggle_button.height = dp(28)
        self.camera_toggle_button.font_size = "17sp"
        self.camera_toggle_button.font_name = SYMBOL_FONT
        camera_badge.add_widget(self.camera_toggle_button)
        self.camera_state_label = Label(
            text="Start Camera",
            size_hint_x=None,
            width=dp(88),
            color=WHITE,
            font_size="10sp",
            halign="left",
            valign="middle",
            text_size=(None, None),
        )
        camera_badge.add_widget(self.camera_state_label)
        self.camera_spinner = Spinner(
            text="Select Camera",
            values=(),
            option_cls=CameraSpinnerOption,
            size_hint=(1, 1),
            background_normal="",
            background_color=(0, 0, 0, 0),
            color=WHITE,
            font_size="11sp",
        )
        self.camera_spinner.bind(text=self._camera_selected)
        camera_badge.add_widget(self.camera_spinner)

        capture_bar = BoxLayout(
            orientation="horizontal",
            size_hint=(1, None),
            height=dp(66),
            padding=[dp(14), dp(5), dp(14), dp(5)],
            pos_hint={"x": 0, "y": 0},
            spacing=dp(8),
        )
        with capture_bar.canvas.before:
            Color(0.04, 0.055, 0.08, 0.78)
            capture_background = RoundedRectangle(
                pos=capture_bar.pos,
                size=capture_bar.size,
                radius=[dp(12), dp(12), 0, 0],
            )
        capture_bar.bind(
            pos=lambda widget, value: setattr(capture_background, "pos", value),
            size=lambda widget, value: setattr(capture_background, "size", value),
        )
        capture_bar.add_widget(Widget())
        self.capture_button = _button(
            "📷",
            self.capture_frame,
            disabled=True,
        )
        self.capture_button.size_hint = (None, None)
        self.capture_button.size = (dp(56), dp(56))
        self.capture_button.font_size = "24sp"
        self.capture_button.font_name = SYMBOL_FONT
        capture_bar.add_widget(self.capture_button)
        capture_bar.add_widget(Widget())
        preview_panel.add_widget(capture_bar)
        self.capture_bar = capture_bar

        crop_card = BoxLayout(
            orientation="vertical",
            padding=dp(6),
            spacing=dp(6),
            size_hint_y=0.34,
        )
        _panel(crop_card)
        self.crop_card = crop_card
        left_column.add_widget(crop_card)
        crop_content = BoxLayout(
            orientation="horizontal",
            spacing=dp(10),
            size_hint_y=1,
        )
        crop_card.add_widget(crop_content)
        crop_preview_card = FloatLayout(size_hint=(0.38, 1))
        _panel(crop_preview_card, (0.5, 0.56, 0.65, 1))
        crop_content.add_widget(crop_preview_card)
        self.crop_preview_card = crop_preview_card
        self.crop_widget = CropSelectionWidget(
            size_hint=(1, 1),
            pos_hint={"x": 0, "y": 0},
            opacity=0,
            disabled=True,
        )
        self.crop_widget.bind(on_crop_change=self._on_crop_selection_change)
        crop_preview_card.add_widget(self.crop_widget)
        self.live_crop_preview = Image(
            fit_mode="contain",
            size_hint=(1, 1),
            pos_hint={"x": 0, "y": 0},
            opacity=0,
        )
        crop_preview_card.add_widget(self.live_crop_preview)
        self.crop_preview_dimensions = Label(
            text="",
            size_hint=(0.96, None),
            height=dp(22),
            pos_hint={"center_x": 0.5, "y": 0.02},
            color=WHITE,
            font_size="11sp",
            bold=True,
            halign="center",
            valign="middle",
            text_size=(None, None),
            opacity=0,
        )
        crop_preview_card.add_widget(self.crop_preview_dimensions)
        self.crop_hint = Label(
            text="Dots resize · frame edge moves crop · inside moves photo · pinch to zoom",
            size_hint=(0.94, None),
            height=dp(30),
            pos_hint={"center_x": 0.5, "top": 0.98},
            color=WHITE,
            bold=True,
            halign="center",
            valign="middle",
            text_size=(None, None),
            opacity=0,
        )
        self.crop_widget.add_widget(self.crop_hint)
        self.crop_placeholder = BoxLayout(
            orientation="vertical",
            size_hint=(1, 1),
            pos_hint={"x": 0, "y": 0},
            padding=[0, dp(8), 0, dp(4)],
            spacing=dp(4),
        )
        self.crop_prompt = Label(
            text="Drag a photo here",
            color=WHITE,
            bold=True,
            halign="center",
            valign="middle",
            text_size=(None, None),
        )
        self.crop_placeholder.add_widget(self.crop_prompt)
        self.crop_prompt_detail = Label(
            text="or choose a file",
            size_hint_y=None,
            height=dp(20),
            color=MUTED,
            halign="center",
            valign="middle",
            text_size=(None, None),
        )
        self.crop_placeholder.add_widget(self.crop_prompt_detail)
        self.choose_photo_button = _glass_button(
            "Choose Photo",
            self.open_image_picker,
        )
        self.choose_photo_button.size_hint_x = 1
        self.choose_photo_button.height = dp(40)
        self.crop_placeholder.add_widget(self.choose_photo_button)
        crop_preview_card.add_widget(self.crop_placeholder)
        self.crop_toolbar = BoxLayout(
            orientation="vertical",
            size_hint_x=0.62,
            spacing=dp(8),
            padding=[dp(2), dp(2)],
        )
        crop_content.add_widget(self.crop_toolbar)
        shape_row = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(34),
            spacing=dp(8),
        )
        self.portrait_crop_button = _glass_button(
            "Portrait",
            lambda *_: self.set_crop_orientation("portrait"),
        )
        self.landscape_crop_button = _glass_button(
            "Landscape",
            lambda *_: self.set_crop_orientation("landscape"),
        )
        self.free_crop_button = _glass_button(
            "Free",
            lambda *_: self.set_crop_orientation("free"),
        )
        for button in (
            self.portrait_crop_button,
            self.landscape_crop_button,
            self.free_crop_button,
        ):
            shape_row.add_widget(button)
        self.crop_toolbar.add_widget(shape_row)

        zoom_row = GridLayout(
            cols=2,
            size_hint_y=None,
            height=dp(76),
            spacing=dp(8),
            row_force_default=True,
            row_default_height=dp(34),
        )
        self.rotate_left_button = _glass_button(
            "Rotate Left",
            lambda *_: self.rotate_image(False),
        )
        self.rotate_right_button = _glass_button(
            "Rotate Right",
            lambda *_: self.rotate_image(True),
        )
        self.zoom_out_button = _glass_button(
            "−",
            lambda *_: self.crop_widget.zoom_by(1 / 1.2),
        )
        self.zoom_in_button = _glass_button(
            "+",
            lambda *_: self.crop_widget.zoom_by(1.2),
        )
        for button in (
            self.rotate_left_button,
            self.rotate_right_button,
            self.zoom_out_button,
            self.zoom_in_button,
        ):
            zoom_row.add_widget(button)
        self.crop_toolbar.add_widget(zoom_row)

        crop_actions = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(36),
            spacing=dp(8),
        )
        self.reset_crop_button = _glass_button("Reset", self.reset_crop)
        self.cancel_crop_button = _glass_button("Cancel", self._camera_action)
        self.apply_crop_button = _glass_button("Apply Crop", self.apply_crop)
        self.reset_crop_button.height = dp(36)
        self.cancel_crop_button.height = dp(36)
        self.apply_crop_button.height = dp(36)
        crop_actions.add_widget(self.reset_crop_button)
        crop_actions.add_widget(self.cancel_crop_button)
        crop_actions.add_widget(self.apply_crop_button)
        self.crop_toolbar.add_widget(crop_actions)
        self._update_crop_preset_highlight()

        results = BoxLayout(
            orientation="vertical",
            size_hint_x=0.44,
            padding=dp(14),
            spacing=dp(8),
        )
        _panel(results, (0.055, 0.085, 0.15, 1))
        body.add_widget(results)
        result_header = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(48),
            spacing=dp(10),
        )
        result_header.add_widget(Image(
            source="assets/images/verified.png",
            size_hint=(None, None),
            size=(dp(36), dp(36)),
        ))
        result_heading = BoxLayout(orientation="vertical")
        self.result_title = Label(
            text="QR Code Detected!",
            color=WHITE,
            font_size="17sp",
            bold=True,
            halign="left",
            valign="middle",
            text_size=(None, None),
        )
        result_heading.add_widget(self.result_title)
        self.result_type = Label(
            text="Type: —",
            size_hint_y=None,
            height=dp(22),
            color=MUTED,
            font_size="13sp",
            halign="left",
            valign="middle",
            text_size=(None, None),
        )
        result_heading.add_widget(self.result_type)
        result_header.add_widget(result_heading)
        results.add_widget(result_header)

        result_visuals = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(150),
            spacing=dp(10),
        )
        self.result_image_view = Image(
            size_hint_x=0.52,
            fit_mode="contain",
        )
        _panel(self.result_image_view, (0.94, 0.96, 0.98, 1))
        result_visuals.add_widget(self.result_image_view)
        result_actions = BoxLayout(
            orientation="vertical",
            size_hint_x=0.48,
            spacing=dp(6),
        )
        self.crop_button = _button("Crop", self.open_crop_editor)
        self.save_button = _button("Save Image", self.save_image, disabled=True)
        self.copy_button = _button("Copy Data", self.copy_data, disabled=True)
        result_actions.add_widget(self.crop_button)
        result_actions.add_widget(self.save_button)
        result_actions.add_widget(self.copy_button)
        result_visuals.add_widget(result_actions)
        results.add_widget(result_visuals)

        decoded_card = BoxLayout(
            orientation="vertical",
            padding=[dp(10), dp(7)],
            spacing=dp(3),
            size_hint_y=None,
            height=dp(88),
        )
        _panel(decoded_card, (0.065, 0.1, 0.17, 1))
        decoded_card.add_widget(Label(
            text="Decoded Data",
            size_hint_y=None,
            height=dp(23),
            color=WHITE,
            bold=True,
            halign="left",
            valign="middle",
            text_size=(None, None),
        ))
        self.result_text = TextInput(
            readonly=True,
            multiline=True,
            background_normal="",
            background_active="",
            background_color=(0, 0, 0, 0),
            foreground_color=BLUE,
            cursor_color=WHITE,
            padding=[dp(4), dp(4)],
        )
        decoded_card.add_widget(self.result_text)
        results.add_widget(decoded_card)

        type_card = BoxLayout(
            orientation="vertical",
            padding=[dp(10), dp(7)],
            spacing=dp(3),
            size_hint_y=None,
            height=dp(62),
        )
        _panel(type_card, (0.065, 0.1, 0.17, 1))
        type_card.add_widget(Label(
            text="QR Type",
            size_hint_y=None,
            height=dp(23),
            color=WHITE,
            bold=True,
            halign="left",
            valign="middle",
            text_size=(None, None),
        ))
        self.qr_type_value = Label(
            text="—",
            size_hint_y=None,
            height=dp(22),
            color=BLUE,
            halign="left",
            valign="middle",
            text_size=(None, None),
        )
        type_card.add_widget(self.qr_type_value)
        results.add_widget(type_card)

        content_card = BoxLayout(
            orientation="vertical",
            padding=[dp(10), dp(7)],
            spacing=dp(3),
            size_hint_y=None,
            height=dp(66),
        )
        _panel(content_card, (0.065, 0.1, 0.17, 1))
        content_card.add_widget(Label(
            text="Content Preview",
            size_hint_y=None,
            height=dp(23),
            color=WHITE,
            bold=True,
            halign="left",
            valign="middle",
            text_size=(None, None),
        ))
        self.content_preview = Label(
            text="Decoded text will appear here",
            color=MUTED,
            halign="left",
            valign="top",
            text_size=(None, None),
            size_hint_y=None,
        )
        self.content_preview.bind(
            width=lambda instance, width: setattr(
                instance,
                "text_size",
                (width, None),
            ),
            texture_size=lambda instance, size: setattr(
                instance,
                "height",
                max(dp(22), size[1]),
            ),
        )
        content_preview_scroll = ScrollView(
            size_hint_y=None,
            height=dp(22),
            do_scroll_x=False,
        )
        content_preview_scroll.add_widget(self.content_preview)
        content_card.add_widget(content_preview_scroll)
        results.add_widget(content_card)

        self.result_choices = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            spacing=dp(4),
        )
        self.result_choices.bind(
            minimum_height=lambda instance, height: setattr(instance, "height", height)
        )
        self.result_scroll = ScrollView(
            size_hint_y=None,
            height=dp(50),
            do_scroll_x=False,
        )
        self.result_scroll.add_widget(self.result_choices)
        results.add_widget(self.result_scroll)
        self.open_button = _button("Open Link", self.open_link, disabled=True)
        self.open_button.size_hint_y = None
        self.open_button.height = dp(44)
        results.add_widget(self.open_button)
        self._set_controls()

    def on_enter(self, *_args):
        self._active = True
        self.mode = "camera"
        self._generation += 1
        if not self._drop_handler_bound:
            Window.bind(on_drop_file=self._on_file_drop)
            self._drop_handler_bound = True
        self._set_controls()
        app = App.get_running_app()
        app_settings = getattr(app.root, "settings", {})
        if app_settings.get("auto_start_camera", True):
            self._enumerate_and_start()
        else:
            self.status.text = "Camera is off. Start it when you are ready."
            self.status.opacity = 1

    def on_leave(self, *_args):
        self._active = False
        if self._drop_handler_bound:
            Window.unbind(on_drop_file=self._on_file_drop)
            self._drop_handler_bound = False
        self._generation += 1
        self._image_generation += 1
        self._enumerating = False
        self._camera.stop()
        self._stop_preview_refresh()
        with self._frame_lock:
            self._pending_frame = None
            self._camera_frame = None
        self._camera_started = False
        self.camera_preview.texture = None
        if self._crop_preview_event is not None:
            self._crop_preview_event.cancel()
            self._crop_preview_event = None
        self._pending_crop_bounds = None

    def _set_controls(self):
        camera_mode = self.mode == "camera"
        photo_mode = not camera_mode and self._source_image is not None
        crop_parent = self.preview_panel if photo_mode else self.crop_preview_card
        if self.crop_widget.parent is not crop_parent:
            self.crop_widget.parent.remove_widget(self.crop_widget)
            crop_parent.add_widget(self.crop_widget)
            self.crop_widget.reset_view()
        self.preview_panel.size_hint_y = 0.66
        self.crop_card.size_hint_y = 0.34
        self.crop_preview_card.opacity = 1
        self.crop_preview_card.size_hint_x = 0.32 if photo_mode else 1
        self.crop_toolbar.size_hint_x = 1 if photo_mode else 0
        self.capture_bar.opacity = 0 if photo_mode else 1
        self.capture_bar.disabled = photo_mode
        self.camera_spinner.disabled = not camera_mode or self._enumerating
        if self._selected_camera in self._available_cameras:
            self.camera_spinner.text = f"Camera {self._selected_camera + 1}"
        elif not self._available_cameras:
            self.camera_spinner.text = "Select Camera"
        self.camera_status_dot.color = (
            (0.12, 0.85, 0.38, 1)
            if self._camera_started
            else (0.55, 0.6, 0.68, 1)
        )
        self.camera_state_label.text = (
            "Camera Active" if self._camera_started else "Start Camera"
        )
        self.camera_toggle_button.background_color = (
            (0.04, 0.42, 0.2, 1) if self._camera_started else BLUE
        )
        self.camera_toggle_button.disabled = self._enumerating
        self.camera_button.text = "Camera"
        self.camera_button.disabled = self._enumerating
        self.camera_button.background_color = BLUE if camera_mode else PANEL
        self.capture_button.disabled = (
            not camera_mode or not self._camera_started or self._camera_frame is None
        )
        self.crop_button.disabled = (
            self._source_image is None and self._result_image is None
        )
        self.camera_preview.opacity = 1 if (
            camera_mode and self._camera_started
        ) else 0
        self.camera_badge.opacity = 1 if camera_mode else 0
        self.crop_widget.opacity = 1 if photo_mode else 0
        self.crop_placeholder.opacity = 1
        self.crop_placeholder.disabled = False
        self.crop_prompt.text = (
            "Photo selected" if photo_mode else "Drag a photo here"
        )
        self.crop_prompt_detail.text = (
            "or choose another file" if photo_mode else "or choose a file"
        )
        self.crop_prompt.opacity = 0 if photo_mode else 1
        self.crop_prompt_detail.opacity = 0 if photo_mode else 1
        self.choose_photo_button.text = (
            "Change Photo" if photo_mode else "Choose Photo"
        )
        self.live_crop_preview.opacity = 1 if photo_mode else 0
        self.crop_preview_dimensions.opacity = 1 if photo_mode else 0
        self.crop_widget.disabled = not photo_mode
        self.crop_hint.opacity = 1 if photo_mode else 0
        self.crop_toolbar.opacity = 1 if not camera_mode else 0
        self.crop_toolbar.disabled = camera_mode or self._source_image is None
        self.choose_photo_button.disabled = self._enumerating

    def _enumerate_and_start(self):
        if self._enumerating or self._camera_started or not self._active:
            return
        self._enumerating = True
        generation = self._generation
        self._set_controls()

        def find_cameras():
            try:
                devices = CameraService.enumerate_cameras()
            except (cv2.error, OSError, RuntimeError) as error:
                Clock.schedule_once(
                    lambda _dt, message=str(error): self._show_error(message, generation),
                    0,
                )
                return
            Clock.schedule_once(
                lambda _dt: self._devices_found(devices, generation),
                0,
            )

        threading.Thread(
            target=find_cameras,
            name="qr-camera-enumeration",
            daemon=True,
        ).start()

    def _devices_found(self, devices, generation):
        if not self._active or generation != self._generation:
            return
        self._enumerating = False
        self._available_cameras = devices
        self._selected_camera = devices[0] if devices else None
        self.camera_spinner.values = tuple(
            f"Camera {index + 1}" for index in devices
        )
        if not devices:
            self._show_error(
                "No camera found. Check the connection and camera permissions.",
                generation,
            )
            return
        self.camera_spinner.text = f"Camera {devices[0] + 1}"
        self._start_camera(devices[0])

    def _camera_selected(self, _spinner, value):
        if not value.startswith("Camera "):
            return
        try:
            index = int(value.split(" ", 1)[1]) - 1
        except ValueError:
            return
        if index in self._available_cameras and index != self._selected_camera:
            self._selected_camera = index
            if self._camera_started:
                self._start_camera(index)

    def _camera_action(self, *_args):
        if self.mode == "photo":
            self.mode = "camera"
            self._set_controls()
            self._activate_camera()
        elif self._camera_started:
            self._stop_camera()
            self.status.text = "Camera is off."
            self.status.opacity = 1
        else:
            self._activate_camera()

    def _activate_camera(self):
        if self._available_cameras:
            selected = self._available_cameras[0]
            if self.camera_spinner.text.startswith("Camera "):
                try:
                    candidate = int(self.camera_spinner.text.split(" ", 1)[1]) - 1
                    if candidate in self._available_cameras:
                        selected = candidate
                except ValueError:
                    pass
            self._start_camera(selected)
        else:
            self._enumerate_and_start()

    def _start_camera(self, index):
        self._camera.stop()
        self._generation += 1
        generation = self._generation
        self._selected_camera = index
        self._camera_started = True
        self._camera_frame = None
        with self._frame_lock:
            self._pending_frame = None
        self.camera_preview.texture = None
        self.status.text = ""
        self.status.opacity = 0
        self._set_controls()
        self._start_preview_refresh()
        try:
            self._camera.start(
                index,
                lambda frame: self._dispatch_frame(frame, generation),
                lambda codes, frame: self._dispatch_codes(codes, frame, generation),
                lambda message: self._dispatch_error(message, generation),
            )
        except RuntimeError as error:
            self._show_error(str(error), generation)

    def _dispatch_frame(self, frame, generation):
        if not self._active or generation != self._generation:
            return
        with self._frame_lock:
            self._camera_frame = frame
            self._pending_frame = frame

    def _dispatch_codes(self, codes, frame, generation):
        Clock.schedule_once(
            lambda _dt: self._handle_camera_codes(codes, frame, generation),
            0,
        )

    def _dispatch_error(self, message, generation):
        Clock.schedule_once(
            lambda _dt: self._show_error(message, generation),
            0,
        )

    def _start_preview_refresh(self):
        self._stop_preview_refresh()
        self._preview_event = Clock.schedule_interval(
            self._refresh_preview,
            1 / 60,
        )

    def _stop_preview_refresh(self):
        if self._preview_event is not None:
            self._preview_event.cancel()
            self._preview_event = None

    def _refresh_preview(self, _dt):
        if not self._active or self.mode != "camera" or not self._camera_started:
            return
        with self._frame_lock:
            frame = self._pending_frame
            self._pending_frame = None
        if frame is not None:
            self._show_frame(frame)

    @staticmethod
    def _mirror_frame(frame):
        height, width = frame.shape[:2]
        scale = min(1, 1280 / width, 720 / height)
        if scale < 1:
            frame = cv2.resize(
                frame,
                (max(1, int(width * scale)), max(1, int(height * scale))),
                interpolation=cv2.INTER_AREA,
            )
        return cv2.flip(frame, 1)

    def _show_frame(self, frame):
        if not self._active or self.mode != "camera":
            return
        mirrored = self._mirror_frame(frame)
        height, width = mirrored.shape[:2]
        texture = self.camera_preview.texture
        if texture is None or texture.size != (width, height):
            texture = Texture.create(size=(width, height), colorfmt="rgb")
            texture.flip_vertical()
            self.camera_preview.texture = texture
        rgb = cv2.cvtColor(mirrored, cv2.COLOR_BGR2RGB)
        texture.blit_buffer(
            rgb.tobytes(),
            colorfmt="rgb",
            bufferfmt="ubyte",
        )
        self.camera_preview.canvas.ask_update()

    def _set_image_texture(self, widget, image, max_dimension):
        preview = ImageProcessor.create_preview(image, max_dimension=max_dimension)
        rgb = cv2.cvtColor(preview, cv2.COLOR_BGR2RGB)
        height, width = rgb.shape[:2]
        texture = Texture.create(size=(width, height), colorfmt="rgb")
        texture.blit_buffer(
            rgb.tobytes(),
            colorfmt="rgb",
            bufferfmt="ubyte",
        )
        texture.flip_vertical()
        widget.texture = texture
        widget.canvas.ask_update()

    def set_crop_orientation(self, orientation):
        if self._source_image is None:
            self._show_status("Choose or capture a photo before adjusting its crop.")
            return
        self._crop_orientation = (
            orientation if orientation in ("portrait", "landscape", "free") else "free"
        )
        self.crop_widget.set_orientation(orientation)
        self._update_crop_preset_highlight()

    def _update_crop_preset_highlight(self):
        if not hasattr(self, "portrait_crop_button"):
            return
        for orientation, button in (
            ("portrait", self.portrait_crop_button),
            ("landscape", self.landscape_crop_button),
            ("free", self.free_crop_button),
        ):
            button.selected = self._crop_orientation == orientation

    def _on_crop_selection_change(self, _widget, bounds):
        if self._source_image is None or bounds is None:
            return
        self._pending_crop_bounds = bounds
        if self._crop_preview_event is None:
            self._crop_preview_event = Clock.schedule_once(
                self._render_crop_preview,
                0.05,
            )

    def _render_crop_preview(self, _dt):
        self._crop_preview_event = None
        bounds = self._pending_crop_bounds
        self._pending_crop_bounds = None
        if self._source_image is None or bounds is None:
            return
        try:
            cropped = self._processor.crop(self._source_image, bounds)
        except ImageProcessingError as error:
            self._show_status(str(error))
            return
        self._set_image_texture(self.live_crop_preview, cropped, 600)
        self.crop_preview_dimensions.text = (
            f"{cropped.shape[1]} × {cropped.shape[0]} px"
        )

    def _handle_camera_codes(self, codes, frame, generation):
        if (
            not self._active
            or generation != self._generation
            or self.mode != "camera"
            or not self._camera_started
        ):
            return
        self._handle_codes(codes, frame)

    def _handle_codes(self, codes, image):
        if not codes:
            self.status.text = "No QR code detected."
            self.status.opacity = 1
            return
        self.result_choices.clear_widgets()
        for code in codes:
            self._add_result(code, image)

    def _add_result(self, code, image):
        data = code.get("data", "")
        if not data:
            return
        qr_type = detect_qr_type(data)
        candidate = self._crop_code(image, code.get("points", []))
        button = Button(
            text=f"{qr_type['type']}: {data[:48]}",
            size_hint_y=None,
            height=dp(36),
            background_normal="",
            background_color=PANEL,
            color=WHITE,
        )
        button.bind(
            on_release=lambda *_: self._select_result(
                data,
                qr_type,
                candidate,
            )
        )
        self.result_choices.add_widget(button)
        self._select_result(data, qr_type, candidate)
        self.status.text = "QR code detected."
        self.status.opacity = 1

    def _select_result(self, data, qr_type, image):
        self._result_data = data
        self._result_type = qr_type["type"]
        self._result_image = image.copy()
        self.result_type.text = f"Type: {self._result_type}"
        self.qr_type_value.text = self._result_type
        details = qr_type.get("details", {})
        detail_text = "\n".join(
            f"{key.replace('_', ' ').title()}: {value}"
            for key, value in details.items()
        )
        self.result_text.text = data
        if detail_text:
            self.result_text.text += "\n\n" + detail_text
        self.content_preview.text = data
        self._set_image_texture(
            self.result_image_view,
            self._result_image,
            300,
        )
        self.result_title.text = "QR Code Detected!"
        self.copy_button.disabled = False
        self.save_button.disabled = False
        self.open_button.disabled = not is_valid_http_url(data)

    def open_crop_editor(self, *_args):
        if self._source_image is None:
            if self._result_image is None:
                self._show_status("Capture or choose an image before cropping.")
                return
            self._load_photo(self._result_image)
            return
        self.mode = "photo"
        self._set_controls()

    @staticmethod
    def _crop_code(image, points):
        if image is None or not points:
            return image.copy()
        try:
            xs = [point[0] for point in points]
            ys = [point[1] for point in points]
            height, width = image.shape[:2]
            padding = int(max(max(xs) - min(xs), max(ys) - min(ys)) * 0.08)
            left = max(0, int(min(xs)) - padding)
            top = max(0, int(min(ys)) - padding)
            right = min(width, int(max(xs)) + padding)
            bottom = min(height, int(max(ys)) + padding)
            if right > left and bottom > top:
                return image[top:bottom, left:right].copy()
        except (ValueError, TypeError, IndexError):
            pass
        return image.copy()

    def capture_frame(self, *_args):
        with self._frame_lock:
            frame = None if self._camera_frame is None else self._camera_frame.copy()
        if frame is None:
            self.status.text = "No camera frame is available yet."
            self.status.opacity = 1
            return
        self._stop_camera()
        self._load_photo(frame)

    def _stop_camera(self):
        self._generation += 1
        self._camera.stop()
        self._camera_started = False
        self._stop_preview_refresh()
        with self._frame_lock:
            self._pending_frame = None
            self._camera_frame = None
        self._set_controls()

    def open_image_picker(self, *_args):
        try:
            import tkinter as tk
            from tkinter import filedialog
        except ImportError as error:
            self._show_status(f"Image picker is unavailable: {error}")
            return
        try:
            dialog = tk.Tk()
            dialog.withdraw()
            dialog.attributes("-topmost", True)
            try:
                path = filedialog.askopenfilename(
                    title="Choose an image containing a QR code",
                    filetypes=[
                        ("Supported images", "*.png *.jpg *.jpeg *.bmp *.webp"),
                        ("All files", "*.*"),
                    ],
                )
            finally:
                dialog.destroy()
        except (OSError, RuntimeError, tk.TclError) as error:
            self._show_status(f"Could not open the image picker: {error}")
            return
        if not path:
            return
        self._load_image_path(path)

    def _on_file_drop(self, _window, filename, x, y):
        if not self._active:
            return
        parent_x, parent_y = self.crop_preview_card.to_widget(
            x,
            Window.height - y,
        )
        if not self.crop_preview_card.collide_point(parent_x, parent_y):
            return
        path = os.fsdecode(filename)
        if path:
            self._load_image_path(path)

    def _load_image_path(self, path):
        self._image_generation += 1
        generation = self._image_generation
        self._show_status("Loading image…")

        def load_image():
            try:
                image = self._processor.load(path)
            except ImageProcessingError as error:
                Clock.schedule_once(
                    lambda _dt, message=str(error): self._show_status(message),
                    0,
                )
                return
            Clock.schedule_once(
                lambda _dt: self._finish_load(image, generation),
                0,
            )

        threading.Thread(target=load_image, name="qr-image-load", daemon=True).start()

    def _finish_load(self, image, generation):
        if not self._active or generation != self._image_generation:
            return
        self._load_photo(image)

    def _load_photo(self, image):
        if self._camera_started:
            self._stop_camera()
        elif self._enumerating:
            self._generation += 1
            self._enumerating = False
        self.mode = "photo"
        self._source_image = image.copy()
        self.crop_widget.set_image(self._source_image)
        self._set_controls()
        self._process_image(self._source_image)

    def _process_image(self, image):
        self._image_generation += 1
        generation = self._image_generation
        self._show_status("Scanning image…")

        def decode():
            try:
                codes = self._processor.decode(image)
            except (ImageProcessingError, OSError, ValueError, cv2.error, MemoryError) as error:
                Clock.schedule_once(
                    lambda _dt, message=str(error): self._image_error(message, generation),
                    0,
                )
                return
            Clock.schedule_once(
                lambda _dt: self._image_decoded(codes, image, generation),
                0,
            )

        threading.Thread(target=decode, name="qr-image-decode", daemon=True).start()

    def _image_error(self, message, generation):
        if self._active and generation == self._image_generation:
            self._show_status(f"Could not scan image: {message}")

    def _image_decoded(self, codes, image, generation):
        if (
            not self._active
            or generation != self._image_generation
            or self.mode != "photo"
        ):
            return
        self.result_choices.clear_widgets()
        if not codes:
            self.result_title.text = "No QR Code Found"
            self.qr_type_value.text = "—"
            self.content_preview.text = "Try adjusting the crop or another image."
            self.result_type.text = "No QR code found"
            self.result_text.text = ""
            self.result_image_view.texture = None
            self.copy_button.disabled = True
            self.save_button.disabled = True
            self.open_button.disabled = True
            self._result_image = None
            self._result_data = None
            self._result_type = None
            self._show_status("No QR code found. Adjust the crop or try another image.")
            return
        self._handle_codes(codes, image)

    def rotate_image(self, clockwise):
        if self._source_image is None:
            self._show_status("Choose or capture an image first.")
            return
        self._source_image = self._processor.rotate(
            self._source_image,
            1 if clockwise else -1,
        )
        self.crop_widget.set_image(self._source_image)
        self._process_image(self._source_image)

    def reset_crop(self, *_args):
        if self._source_image is None:
            return
        self.crop_widget.reset_selection()
        self._process_image(self._source_image)

    def apply_crop(self, *_args):
        if self._source_image is None:
            self._show_status("Choose or capture an image before cropping.")
            return
        try:
            cropped = self._processor.crop(
                self._source_image,
                self.crop_widget.get_crop_bounds(),
            )
        except ImageProcessingError as error:
            self._show_status(str(error))
            return
        self._process_image(cropped)

    def copy_data(self, *_args):
        if self._result_data:
            Clipboard.copy(self._result_data)
            self._show_status("QR data copied.")

    def save_image(self, *_args):
        if self._result_image is None or self._result_data is None:
            return
        app = App.get_running_app()
        root = getattr(app, "root", None)
        if root is None or not hasattr(root, "record_scanned_qr"):
            self._show_status("QR history is unavailable.")
            return
        try:
            path = root.record_scanned_qr(
                self._result_image,
                self._result_data,
                self._result_type,
            )
        except (OSError, RuntimeError) as error:
            self._show_status(str(error))
            return
        self._show_status(f"Saved to history: {path.name}")

    def open_link(self, *_args):
        if self._result_data and is_valid_http_url(self._result_data):
            webbrowser.open(self._result_data)

    def _show_status(self, text):
        self.status.text = text
        self.status.opacity = 1 if text else 0

    def _show_error(self, message, generation):
        if not self._active or generation != self._generation:
            return
        self._enumerating = False
        self._camera_started = False
        self._camera.stop()
        self._stop_preview_refresh()
        with self._frame_lock:
            self._pending_frame = None
            self._camera_frame = None
        self.camera_preview.texture = None
        self._set_controls()
        self._show_status(message)
