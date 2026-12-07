from datetime import datetime
from contextlib import closing
from pathlib import Path
import json
import math
import shutil
import sqlite3
import subprocess
from urllib.parse import quote, urlparse, urlencode

import cv2
from kivy.app import App
from kivy.clock import Clock
from kivy.lang.builder import Builder
from kivy.core.window import Window
from kivy.graphics import Color, Line, RoundedRectangle
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.checkbox import CheckBox
from kivy.uix.image import Image
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.dropdown import DropDown
from kivy.uix.popup import Popup
from kivy.uix.textinput import TextInput
import qrcode

from screens.scanner_screen import ScannerScreen

Window.maximize()

class LimitedMessageInput(TextInput):
    MAX_CHARACTERS = 300

    def insert_text(self, substring, from_undo=False):
        remaining = self.MAX_CHARACTERS - len(self.text)
        if remaining <= 0:
            return
        super().insert_text(substring[:remaining], from_undo=from_undo)

class DigitsOnlyTextInput(TextInput):
    def insert_text(self, substring, from_undo=False):
        if isinstance(substring, bytes):
            substring = substring.decode("utf-8")
        digits = "".join(char for char in substring if "0" <= char <= "9")
        if digits:
            super().insert_text(digits, from_undo=from_undo)


class HistoryActionDropDown(DropDown):
    def _reposition(self, *args):
        window = self._win
        anchor = self.attach_to
        if window is None or anchor is None or not anchor.get_parent_window():
            return

        corners = (
            anchor.to_window(anchor.x, anchor.y),
            anchor.to_window(anchor.right, anchor.y),
            anchor.to_window(anchor.x, anchor.top),
            anchor.to_window(anchor.right, anchor.top),
        )
        left = min(point[0] for point in corners)
        right = max(point[0] for point in corners)
        bottom = min(point[1] for point in corners)
        top = max(point[1] for point in corners)
        height = (
            min(self.max_height, self.container.minimum_height)
            if self.max_height is not None
            else self.container.minimum_height
        )
        self.height = height

        popup_x = right
        if popup_x + self.width > window.width:
            popup_x = left - self.width
        self.pos = (
            max(0, min(window.width - self.width, popup_x)),
            max(
                0,
                min(
                    window.height - self.height,
                    (bottom + top - self.height) / 2,
                ),
            ),
        )


Builder.load_file("main.kv")
class ManageScreen(BoxLayout):
    COUNTRY_CODES = (
        "+1", "+44", "+61", "+91", "+81", "+82", "+65", "+60", "+66",
        "+63", "+62", "+84", "+95", "+880", "+971", "+966", "+49",
        "+33", "+39", "+34", "+55", "+27",
    )
    DEFAULT_SETTINGS = {
        "default_country_code": "+95",
        "qr_error_correction": "Medium",
        "qr_module_size": "Standard",
        "auto_start_camera": True,
    }

    def on_kv_post(self, base_widget):
        message_counters = (
            (self.ids.message_sms, self.ids.letter_sms),
            (self.ids.message_email, self.ids.letter_email),
            (self.ids.message_whatsapp, self.ids.letter_whatsapp),
        )
        for message_input, counter in message_counters:
            message_input.bind(
                text=lambda instance, text, counter=counter: setattr(
                    counter, "text", f"{len(text)}/300"
                )
            )
        for country_code_id in (
            "country_code_sms",
            "country_code_contact",
            "country_code_phone",
            "country_code_whatsapp",
        ):
            self.ids[country_code_id].parent.spacing = dp(2)
        self.history_selection_mode = False
        self.history_db_path = Path(__file__).resolve().parent / "qr_history.db"
        self.generated_qr_dir = Path(__file__).resolve().parent / "generated_qr"
        self.history_gallery_items = {}
        self.current_qr_path = None
        self.settings_path = Path(App.get_running_app().user_data_dir) / "settings.json"
        self.settings = self._load_settings()
        self._apply_settings_to_controls()
        self.ids.setting_country_code.bind(
            text=lambda _instance, value: self.set_default_country_code(value)
        )
        self.ids.setting_error_correction.bind(
            text=lambda _instance, value: self.set_qr_error_correction(value)
        )
        self.ids.setting_module_size.bind(
            text=lambda _instance, value: self.set_qr_module_size(value)
        )
        self.ids.setting_auto_start_camera.bind(
            active=lambda _instance, value: self.set_auto_start_camera(value)
        )
        self._initialize_history_database()
        self._load_history()
        self.ids.history_select_all.bind(active=self._select_all_history_rows)
        self.ids.history_search.bind(text=lambda *_: self._load_history())
        self.ids.app_screen.bind(current=self._on_app_screen_change)

    def _load_settings(self):
        settings = self.DEFAULT_SETTINGS.copy()
        if not self.settings_path.exists():
            return settings
        try:
            loaded = json.loads(self.settings_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            self._show_history_message(
                "Settings could not be loaded",
                f"Default settings are active. Could not read settings: {error}",
            )
            return settings
        if not isinstance(loaded, dict):
            self._show_history_message(
                "Settings could not be loaded",
                "Default settings are active because the settings file is invalid.",
            )
            return settings

        if loaded.get("default_country_code") in self.COUNTRY_CODES:
            settings["default_country_code"] = loaded["default_country_code"]
        if loaded.get("qr_error_correction") in ("Low", "Medium", "Quartile", "High"):
            settings["qr_error_correction"] = loaded["qr_error_correction"]
        if loaded.get("qr_module_size") in ("Compact", "Standard", "High"):
            settings["qr_module_size"] = loaded["qr_module_size"]
        if isinstance(loaded.get("auto_start_camera"), bool):
            settings["auto_start_camera"] = loaded["auto_start_camera"]
        return settings

    def _apply_settings_to_controls(self):
        self.ids.setting_country_code.text = self.settings["default_country_code"]
        self.ids.setting_error_correction.text = self.settings["qr_error_correction"]
        self.ids.setting_module_size.text = self.settings["qr_module_size"]
        self.ids.setting_auto_start_camera.active = self.settings["auto_start_camera"]
        for country_code_id in (
            "country_code_sms",
            "country_code_contact",
            "country_code_phone",
            "country_code_whatsapp",
        ):
            self.ids[country_code_id].text = self.settings["default_country_code"]

    def _save_settings(self, updated):
        try:
            self.settings_path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = self.settings_path.with_suffix(".json.tmp")
            temporary_path.write_text(
                json.dumps(updated, indent=2),
                encoding="utf-8",
            )
            temporary_path.replace(self.settings_path)
        except OSError as error:
            self._show_history_message(
                "Settings could not be saved",
                f"Your previous settings are still active: {error}",
            )
            self._apply_settings_to_controls()
            return False
        self.settings = updated
        self._apply_settings_to_controls()
        return True

    def set_default_country_code(self, value):
        if value not in self.COUNTRY_CODES:
            return
        updated = self.settings.copy()
        updated["default_country_code"] = value
        self._save_settings(updated)

    def set_qr_error_correction(self, value):
        if value not in ("Low", "Medium", "Quartile", "High"):
            return
        updated = self.settings.copy()
        updated["qr_error_correction"] = value
        self._save_settings(updated)

    def set_qr_module_size(self, value):
        if value not in ("Compact", "Standard", "High"):
            return
        updated = self.settings.copy()
        updated["qr_module_size"] = value
        self._save_settings(updated)

    def set_auto_start_camera(self, value):
        updated = self.settings.copy()
        updated["auto_start_camera"] = bool(value)
        self._save_settings(updated)

    def reset_settings(self):
        self._save_settings(self.DEFAULT_SETTINGS.copy())
        self._show_history_message(
            "Settings reset",
            "The default settings have been restored.",
        )

    def _on_app_screen_change(self, screen_manager, current):
        if current == "history":
            self._load_history()

    def navigate_to_content(self, screen_name):
        content_manager = self.ids.content_manager
        if content_manager.current != screen_name:
            self.clear(content_manager.current)
        self.ids.app_screen.current = "main"
        content_manager.current = screen_name

    def navigate_to_app_screen(self, screen_name):
        if self.ids.app_screen.current != screen_name:
            self.clear(self.ids.content_manager.current)
        self.ids.app_screen.current = screen_name

    def _initialize_history_database(self):
        with closing(sqlite3.connect(self.history_db_path)) as connection:
            with connection:
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS qr_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        file_name TEXT NOT NULL,
                        qr_type TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        qr_content TEXT
                    )
                    """
                )
                columns = {
                    row[1]
                    for row in connection.execute(
                        "PRAGMA table_info(qr_history)"
                    ).fetchall()
                }
                if "qr_content" not in columns:
                    connection.execute(
                        "ALTER TABLE qr_history ADD COLUMN qr_content TEXT"
                    )

    def _load_history(self):
        search_text = self.ids.history_search.text.strip()
        with closing(sqlite3.connect(self.history_db_path)) as connection:
            with connection:
                if search_text:
                    search = f"%{search_text}%"
                    records = connection.execute(
                        """
                        SELECT id, file_name, qr_type, created_at
                        FROM qr_history
                        WHERE LOWER(COALESCE(file_name, '')) LIKE LOWER(?)
                           OR LOWER(COALESCE(qr_type, '')) LIKE LOWER(?)
                           OR LOWER(COALESCE(qr_content, '')) LIKE LOWER(?)
                           OR LOWER(COALESCE(created_at, '')) LIKE LOWER(?)
                        ORDER BY id DESC
                        """,
                        (search, search, search, search),
                    ).fetchall()
                else:
                    records = connection.execute(
                        """
                        SELECT id, file_name, qr_type, created_at
                        FROM qr_history
                        ORDER BY id DESC
                        """
                    ).fetchall()
        self.history_checkboxes = []
        self.history_record_ids = []
        self.history_rows = []
        self.history_selection_mode = False
        self.ids.history_select_all.active = False
        self.ids.history_select_all.opacity = 0
        self.ids.history_select_all.disabled = True
        self.ids.history_select_button.text = "Select"
        self.ids.history_list.clear_widgets()
        for record in records:
            self._add_history_row(*record)

    def _add_history_row(self, record_id, file_name, qr_type, created_at):
        row = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(80),
            spacing=dp(14),
            padding=[dp(16), dp(6)],
        )

        row_index = len(self.ids.history_list.children)
        default_row_color = (
            (0.102, 0.141, 0.212, 0.55)
            if row_index % 2
            else (0.082, 0.118, 0.173, 0.35)
        )
        with row.canvas.before:
            row_fill = Color(rgba=default_row_color)
            row_background = RoundedRectangle(
                pos=row.pos,
                size=row.size,
                radius=[dp(2), dp(2), dp(2), dp(2)],
            )
        with row.canvas.after:
            Color(rgba=(0.188, 0.239, 0.325, 0.8))
            row_separator = Line(
                points=(row.x, row.y, row.right, row.y),
                width=dp(1),
            )

        def update_row_geometry(instance, value):
            row_background.pos = row.pos
            row_background.size = row.size
            row_separator.points = (row.x, row.y, row.right, row.y)

        row.bind(pos=update_row_geometry, size=update_row_geometry)

        def update_row_selection(checkbox, active):
            row_fill.rgba = (
                (0.055, 0.20, 0.45, 0.85)
                if active
                else default_row_color
            )

        selection = CheckBox(
            size_hint=(None, None),
            size=(dp(28), dp(28)),
            color=(0.094, 0.467, 0.949, 1),
            pos_hint={"center_y": 0.5},
            opacity=1 if self.history_selection_mode else 0,
            disabled=not self.history_selection_mode,
        )
        selection.bind(active=update_row_selection)
        self.history_checkboxes.append(selection)
        self.history_record_ids.append(record_id)
        row.add_widget(selection)

        image_path = Path(__file__).resolve().parent / "generated_qr" / file_name
        preview = Image(
            source=str(image_path) if image_path.is_file() else "assets/images/qr.png",
            size_hint=(None, None),
            size=(dp(64), dp(64)),
            fit_mode="contain",
        )

        qr_details = BoxLayout(
            orientation="horizontal",
            size_hint=(None, 1),
            width=dp(396),
            spacing=dp(16),
        )
        preview_group = BoxLayout(
            orientation="horizontal",
            size_hint_x=None,
            width=dp(80),
            padding=[dp(8), 0],
        )
        preview_group.add_widget(preview)
        qr_details.add_widget(preview_group)
        details = BoxLayout(
            orientation="vertical",
            spacing=dp(2),
        )
        filename_label = Label(
            text=file_name,
            color=(1, 1, 1, 1),
            font_size="14sp",
            halign="left",
            valign="bottom",
            shorten=True,
            shorten_from="right",
        )
        filename_label.bind(size=filename_label.setter("text_size"))
        type_label = Label(
            text=f"{self._display_qr_type(qr_type)}  |  ID {record_id}",
            color=(0.647, 0.706, 0.812, 1),
            font_size="12sp",
            halign="left",
            valign="top",
            shorten=True,
            shorten_from="right",
        )
        type_label.bind(size=type_label.setter("text_size"))
        details.add_widget(filename_label)
        details.add_widget(type_label)
        qr_details.add_widget(details)
        row.add_widget(qr_details)
        row.add_widget(BoxLayout())

        type_column = BoxLayout(
            orientation="horizontal",
            size_hint_x=None,
            width=dp(130),
            spacing=dp(10),
        )
        type_icon = Image(
            source=str(
                Path(__file__).resolve().parent
                / "assets"
                / "images"
                / self._qr_type_icon(qr_type)
            ),
            size_hint=(1, 1),
            fit_mode="contain",
        )
        type_icon_background = BoxLayout(
            size_hint=(None, None),
            size=(dp(26), dp(26)),
            padding=dp(3),
            pos_hint={"center_y": 0.5},
        )
        with type_icon_background.canvas.before:
            Color(0.094, 0.467, 0.949, 1)
            rounded_background = RoundedRectangle(
                pos=type_icon_background.pos,
                size=type_icon_background.size,
                radius=[dp(5), dp(5), dp(5), dp(5)],
            )
        type_icon_background.bind(
            pos=lambda instance, pos: setattr(rounded_background, "pos", pos),
            size=lambda instance, size: setattr(rounded_background, "size", size),
        )
        type_icon_background.add_widget(type_icon)
        type_name = Label(
            text=self._display_qr_type(qr_type),
            color=(1, 1, 1, 1),
            font_size="13sp",
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
        )
        type_name.bind(size=type_name.setter("text_size"))
        type_column.add_widget(type_icon_background)
        type_column.add_widget(type_name)
        row.add_widget(type_column)

        date = datetime.strptime(created_at, "%Y-%m-%d %H:%M:%S")
        date_label = Label(
            text=(
                f"{date.strftime('%B')} {date.day}, {date.year} "
                f"{date.strftime('%I:%M %p')}"
            ),
            size_hint_x=None,
            width=dp(190),
            color=(1, 1, 1, 1),
            font_size="13sp",
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
        )
        date_label.bind(size=date_label.setter("text_size"))
        row.add_widget(date_label)

        menu_button = Button(
            text="⋮",
            size_hint_x=None,
            width=dp(32),
            color=(0.647, 0.706, 0.812, 1),
            font_size="24sp",
            font_name=r"C:\Windows\Fonts\seguisym.ttf",
            background_normal="",
            background_down="",
            background_color=(0, 0, 0, 0),
        )
        menu_button.bind(
            on_release=lambda button: self.show_history_item_menu(
                button, record_id, file_name, qr_type, created_at
            )
        )
        row.add_widget(menu_button)
        row.bind(
            size=lambda instance, size: instance.do_layout(),
        )
        self.ids.history_list.add_widget(row)
        self.history_rows.append(row)

    def show_history_item_menu(self, anchor, record_id, file_name, qr_type, created_at):
        content = BoxLayout(
            orientation="vertical",
            spacing=dp(6),
            padding=dp(12),
        )
        self._style_popup_card(content)
        content.add_widget(Label(
            text="QR code actions",
            size_hint_y=None,
            height=dp(30),
            color=(1, 1, 1, 1),
            font_size="15sp",
            bold=True,
            halign="left",
            valign="middle",
            text_size=(dp(220), dp(30)),
        ))

        actions = (
            ("↓", "Download", lambda: self.download_qr(self.generated_qr_dir / file_name)),
            ("ⓘ", "About", lambda: self.show_history_item_about(
                record_id,
                file_name,
                qr_type,
                created_at,
                popup_position=popup.pos,
                popup_size=popup.size,
            )),
            ("↗", "Share", lambda: self.share_history_item(file_name)),
        )
        buttons = []
        for icon, title, action in actions:
            button = self._history_action_button(icon, title)
            content.add_widget(button)
            buttons.append((button, action))

        content.size_hint_y = None
        content.height = dp(214)
        popup = HistoryActionDropDown(
            auto_width=False,
            width=dp(250),
            max_height=dp(214),
        )
        popup.add_widget(content)
        close_event = Clock.schedule_once(lambda _dt: popup.dismiss(), 8)
        popup.open(anchor)
        position_event = Clock.schedule_interval(popup._reposition, 0)

        def cancel_popup_events(*_):
            close_event.cancel()
            position_event.cancel()

        popup.bind(on_dismiss=cancel_popup_events)
        for button, action in buttons:
            button.bind(
                on_release=lambda instance, callback=action: self._run_history_action(
                    popup, callback
                )
            )
        return popup

    @staticmethod
    def _history_action_button(icon, title):
        button = Button(
            text=f"{icon}    {title}",
            size_hint_y=None,
            height=dp(38),
            color=(0.93, 0.95, 0.98, 1),
            font_name=r"C:\Windows\Fonts\seguisym.ttf",
            font_size="14sp",
            halign="left",
            padding=(dp(12), 0),
            background_normal="",
            background_down="",
            background_color=(0, 0, 0, 0),
        )
        with button.canvas.before:
            fill = Color(rgba=(0.102, 0.141, 0.212, 1))
            background = RoundedRectangle(
                pos=button.pos,
                size=button.size,
                radius=[dp(8), dp(8), dp(8), dp(8)],
            )
        button.bind(
            pos=lambda instance, pos: setattr(background, "pos", pos),
            size=lambda instance, size: setattr(background, "size", size),
            state=lambda instance, state: setattr(
                fill,
                "rgba",
                (0.16, 0.29, 0.47, 1)
                if state == "down"
                else (0.102, 0.141, 0.212, 1),
            ),
        )
        return button

    @staticmethod
    def _style_popup_card(content):
        with content.canvas.before:
            Color(rgba=(0.129, 0.169, 0.247, 1))
            background = RoundedRectangle(
                pos=content.pos,
                size=content.size,
                radius=[dp(14), dp(14), dp(14), dp(14)],
            )
            Color(rgba=(0.247, 0.404, 0.655, 1))
            border = Line(
                rounded_rectangle=(
                    content.x,
                    content.y,
                    content.width,
                    content.height,
                    dp(14),
                ),
                width=1,
            )

        def update_card(instance, value):
            background.pos = instance.pos
            background.size = instance.size
            border.rounded_rectangle = (
                instance.x,
                instance.y,
                instance.width,
                instance.height,
                dp(14),
            )

        content.bind(pos=update_card, size=update_card)

    def _open_modern_popup(
        self, content, size, close_after, center=None
    ):
        self._style_popup_card(content)
        popup = Popup(
            title="",
            title_size=0,
            separator_height=0,
            background="",
            background_color=(0, 0, 0, 0),
            content=content,
            size_hint=(None, None),
            size=size,
            auto_dismiss=True,
        )
        close_event = Clock.schedule_once(lambda _dt: popup.dismiss(), close_after)
        popup.bind(on_dismiss=lambda *_: close_event.cancel())
        popup.open()
        if center is not None:
            popup.funbind("center", popup._align_center)
            popup.funbind("size", popup._align_center)
            Window.unbind(on_resize=popup._align_center)
            def position_popup(_dt):
                popup.pos = (
                    max(0, min(Window.width - popup.width, center[0] - popup.width / 2)),
                    max(0, min(Window.height - popup.height, center[1] - popup.height / 2)),
                )

            Clock.schedule_once(position_popup, 0)
        return popup

    @staticmethod
    def _run_history_action(popup, action):
        popup.dismiss()
        action()

    def show_history_item_about(
        self,
        record_id,
        file_name,
        qr_type,
        created_at,
        popup_position=None,
        popup_size=None,
    ):
        content = BoxLayout(
            orientation="vertical",
            spacing=dp(10),
            padding=dp(16),
        )
        content.add_widget(Label(
            text="QR code details",
            size_hint_y=None,
            height=dp(30),
            color=(1, 1, 1, 1),
            font_size="17sp",
            bold=True,
        ))
        details = BoxLayout(
            orientation="horizontal",
            spacing=dp(14),
        )
        details.add_widget(Image(
            source=str(
                Path(__file__).resolve().parent
                / "assets"
                / "images"
                / self._qr_type_icon(qr_type)
            ),
            size_hint=(None, None),
            size=(dp(56), dp(56)),
            fit_mode="contain",
        ))
        details_text = BoxLayout(
            orientation="vertical",
            spacing=dp(4),
        )
        details_text.add_widget(Label(
            text=self._display_qr_type(qr_type),
            color=(1, 1, 1, 1),
            font_size="15sp",
            halign="left",
            valign="middle",
            text_size=(dp(290), dp(24)),
        ))
        details_text.add_widget(Label(
            text=f"ID {record_id}  ·  {file_name}\nCreated {created_at}",
            color=(0.647, 0.706, 0.812, 1),
            font_size="12sp",
            halign="left",
            valign="middle",
            text_size=(dp(290), dp(50)),
        ))
        details.add_widget(details_text)
        content.add_widget(details)
        center = None
        if popup_position is not None and popup_size is not None:
            center = (
                popup_position[0] + popup_size[0] / 2,
                popup_position[1] + popup_size[1] / 2,
            )
        return self._open_modern_popup(
            content,
            size=(dp(410), dp(190)),
            close_after=7,
            center=center,
        )

    def share_history_item(self, file_name):
        image_path = self.generated_qr_dir / file_name
        try:
            image_path = image_path.resolve()
            if (
                image_path.parent != self.generated_qr_dir.resolve()
                or not image_path.is_file()
            ):
                raise ValueError("the QR image is not available")
            subprocess.Popen(["explorer.exe", f"/select,{image_path}"])
        except (OSError, RuntimeError, ValueError) as error:
            self._show_history_message(
                "Share unavailable",
                f"Could not open the QR image in File Explorer: {error}",
            )
            return

        self._show_history_message(
            "Ready to share",
            "The QR image is selected in File Explorer. Attach it to a message to share.",
        )

    def _select_all_history_rows(self, checkbox, active):
        for row_checkbox in self.history_checkboxes:
            row_checkbox.active = active

    def toggle_history_selection_mode(self):
        self.history_selection_mode = not self.history_selection_mode
        selection_control = self.ids.history_select_all
        selection_control.opacity = 1 if self.history_selection_mode else 0
        selection_control.disabled = not self.history_selection_mode
        self.ids.history_select_button.text = (
            "Done" if self.history_selection_mode else "Select"
        )
        if not self.history_selection_mode:
            selection_control.active = False
        for checkbox in self.history_checkboxes:
            checkbox.opacity = 1 if self.history_selection_mode else 0
            checkbox.disabled = not self.history_selection_mode
            if not self.history_selection_mode:
                checkbox.active = False

    def delete_selected_history(self):
        selected_ids = [
            record_id
            for record_id, checkbox in zip(
                self.history_record_ids, self.history_checkboxes
            )
            if checkbox.active
        ]
        if not selected_ids:
            self._show_history_message(
                "Nothing selected",
                "Click Select, check the QR codes to remove, then choose Delete Selected.",
            )
            return
        self._confirm_history_deletion(
            selected_ids,
            f"Delete {len(selected_ids)} selected QR code(s)? "
            "Their generated PNG files will also be permanently deleted.",
        )

    def delete_all_history(self):
        if not self.history_record_ids:
            self._show_history_message(
                "History is empty",
                "There are no QR codes to delete.",
            )
            return
        self._confirm_history_deletion(
            list(self.history_record_ids),
            "Delete all QR codes in history? Their generated PNG files will also "
            "be permanently deleted.",
        )

    def _confirm_history_deletion(self, record_ids, message):
        content = BoxLayout(
            orientation="vertical",
            spacing=dp(14),
            padding=dp(16),
        )
        content.add_widget(Label(
            text=message,
            color=(1, 1, 1, 1),
            halign="center",
            valign="middle",
        ))
        actions = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(42),
            spacing=dp(10),
        )
        popup = Popup(
            title="Confirm deletion",
            content=content,
            size_hint=(None, None),
            size=(dp(440), dp(210)),
            auto_dismiss=False,
        )
        cancel_button = Button(text="Cancel")
        delete_button = Button(text="Delete")
        actions.add_widget(cancel_button)
        actions.add_widget(delete_button)
        content.add_widget(actions)

        cancel_button.bind(on_release=lambda *_: popup.dismiss())

        def confirm_deletion(*_):
            popup.dismiss()
            self._delete_history_records(record_ids)

        delete_button.bind(on_release=confirm_deletion)
        popup.open()

    def _delete_history_records(self, record_ids):
        if not record_ids:
            return

        placeholders = ", ".join("?" for _ in record_ids)
        try:
            with closing(sqlite3.connect(self.history_db_path)) as connection:
                with connection:
                    records = connection.execute(
                        f"""
                        SELECT id, file_name
                        FROM qr_history
                        WHERE id IN ({placeholders})
                        """,
                        record_ids,
                    ).fetchall()
                    connection.execute(
                        f"DELETE FROM qr_history WHERE id IN ({placeholders})",
                        record_ids,
                    )
        except sqlite3.Error as error:
            self._show_history_message(
                "Delete failed",
                f"Could not update QR history: {error}",
            )
            return

        failed_files = []
        clear_current_preview = False
        for _, file_name in records:
            image_path = self.generated_qr_dir / file_name
            image_removed = False
            try:
                if image_path.resolve().parent != self.generated_qr_dir.resolve():
                    raise ValueError("the file is outside the generated QR folder")
                image_path.unlink()
                image_removed = True
            except FileNotFoundError:
                image_removed = True
            except (OSError, RuntimeError, ValueError) as error:
                failed_files.append(f"{file_name}: {error}")

            if (
                image_removed
                and self.current_qr_path is not None
                and self.current_qr_path.name == file_name
            ):
                clear_current_preview = True

            gallery_item = self.history_gallery_items.pop(file_name, None)
            if gallery_item is not None and gallery_item.parent is not None:
                gallery_item.parent.remove_widget(gallery_item)

        self._load_history()
        if clear_current_preview:
            self._clear_qr_preview()
        if failed_files:
            self._show_history_message(
                "Some files could not be deleted",
                "The history entries were removed, but these PNG files could not "
                "be deleted:\n" + "\n".join(failed_files),
            )

    def _clear_qr_preview(self):
        self.current_qr_path = None
        self.ids.qr.source = ""
        self.ids.qr.opacity = 0
        self.ids.qr_placeholder.opacity = 1
        self.ids.qr.reload()

    def download_qr(self, image_path=None):
        if image_path is None:
            image_path = self.current_qr_path
        if image_path is None or not image_path.is_file():
            self._show_history_message(
                "No QR code to download",
                "Generate a QR code first.",
            )
            return

        source_path = image_path
        try:
            if source_path.resolve().parent != self.generated_qr_dir.resolve():
                self._show_history_message(
                    "Download failed",
                    "The selected QR image is not in the generated QR folder.",
                )
                return

            download_dir = Path.home() / "Downloads"
            download_dir.mkdir(parents=True, exist_ok=True)
            destination = download_dir / source_path.name
            suffix = 1
            while destination.exists():
                destination = download_dir / (
                    f"{source_path.stem}_{suffix}{source_path.suffix}"
                )
                suffix += 1
            shutil.copy2(source_path, destination)
        except (OSError, RuntimeError) as error:
            self._show_history_message(
                "Download failed",
                f"Could not save the QR image: {error}",
            )
            return

        self._show_history_message(
            "Download complete",
            f"QR image saved to:\n{destination}",
        )

    def _show_history_message(self, title, message):
        content = BoxLayout(
            orientation="vertical",
            spacing=dp(8),
            padding=dp(18),
        )
        content.add_widget(Label(
            text=title,
            size_hint_y=None,
            height=dp(30),
            color=(1, 1, 1, 1),
            font_size="16sp",
            bold=True,
        ))
        content.add_widget(Label(
            text=message,
            color=(0.647, 0.706, 0.812, 1),
            font_size="13sp",
            halign="center",
            valign="middle",
        ))
        self._open_modern_popup(
            content,
            size=(dp(440), dp(180)),
            close_after=4,
        )

    @staticmethod
    def _display_qr_type(qr_type):
        return {
            "wi_fi": "Wi-Fi",
            "whatsapp": "WhatsApp",
        }.get(qr_type, qr_type.title())

    @staticmethod
    def _qr_type_icon(qr_type):
        return {
            "sms": "comment.png",
            "text": "text.png",
            "url": "browser.png",
            "wi_fi": "wifi.png",
            "email": "email.png",
            "contact": "contact.png",
            "phone": "phone-call.png",
            "whatsapp": "whatsapp.png",
            "location": "pin.png",
        }.get(qr_type, "qr.png")

    def _validate_local_phone(self, phone):
        if phone.startswith("9"):
            return True
        self._show_history_message(
            "Invalid phone number",
            "Enter a phone number that starts with 9.",
        )
        return False

    def _show_input_error(self, message):
        self._show_history_message("Invalid input", message)

    @staticmethod
    def _is_valid_email(email):
        if not email or any(char.isspace() for char in email) or email.count("@") != 1:
            return False
        local_part, domain = email.split("@")
        if not local_part or "." not in domain:
            return False
        return all(domain_part for domain_part in domain.split("."))

    @staticmethod
    def _normalize_http_url(url):
        try:
            parsed = urlparse(url)
            if not parsed.scheme:
                url = f"https://{url}"
                parsed = urlparse(url)
            hostname = parsed.hostname
            parsed.port
        except ValueError:
            return None
        if parsed.scheme not in ("http", "https") or not hostname:
            return None
        return url

    def qr_generate(self, screen_name):
        if screen_name == 'sms':
            label = self.ids.label_sms.text
            phone = self.ids.phone_sms.text.strip()
            message = self.ids.message_sms.text
            if not self._validate_local_phone(phone):
                return
            phone = f"{self.ids.country_code_sms.text}{phone}"

            data = f"sms:{phone}?body={quote(message, safe='')}"
            self.qr_create(data, label, screen_name)
        elif screen_name == 'text':
            label = self.ids.label_text.text
            text = self.ids.text_text.text
            data = text
            if not text.strip():
                self._show_input_error("Enter text before generating a QR code.")
                return

            self.qr_create(data, label, screen_name)
        elif screen_name == 'url':
            label = self.ids.label_url.text
            url = self.ids.url_url.text.strip()

            if not url:
                self._show_input_error("Enter a website URL.")
                return
            url = self._normalize_http_url(url)
            if url is None:
                self._show_input_error("Enter a valid website URL.")
                return

            self.qr_create(url, label, screen_name)
        elif screen_name == 'wi_fi':
            label = self.ids.label_wi_fi.text
            wifi_name = self.ids.ssid_wi_fi.text
            password = self.ids.password_wi_fi.text
            security_choice = self.ids.security_wi_fi.text
            if not wifi_name.strip():
                self._show_input_error("Enter the Wi-Fi network name.")
                return
            if not password.strip():
                self._show_input_error("Enter the Wi-Fi password.")
                return
            if security_choice not in ("WPA", "WPA2", "WPA3"):
                self._show_input_error("Select a valid Wi-Fi security type.")
                return

            security = security_choice
            wifi_name = self._escape_wifi_value(wifi_name)
            password = self._escape_wifi_value(password)
            hidden_wi_fi = "true" if self.ids.hidden_wi_fi.active else "false"
            data = f"WIFI:T:{security};S:{wifi_name};P:{password};H:{hidden_wi_fi};;"
            self.qr_create(data, label, screen_name)
        elif screen_name == 'email':
            label = self.ids.label_email.text
            email = self.ids.email_email.text.strip()
            subject = self.ids.subject_email.text
            message = self.ids.message_email.text
            if not email:
                self._show_input_error("Enter an email address.")
                return

            if not self._is_valid_email(email):
                self._show_input_error("Enter a valid email address.")
                return

            params = urlencode({
                "subject": f"{subject}",
                "body": f"{message}"
            })

            data = f"mailto:{email}?{params}"
            self.qr_create(data, label, screen_name)

        elif screen_name == 'contact':
            label = self.ids.label_contact.text
            fullname_input = self.ids.fullname_contact
            fullname = fullname_input.text.strip().title()
            phone_number = self.ids.phone_contact.text.strip()
            email = self.ids.email_contact.text.strip()
            organization = self.ids.organization_contact.text.strip()
            website = self.ids.website_contact.text.strip()
            address = self.ids.address_contact.text.strip()

            if not fullname:
                self._show_input_error("Enter a contact name.")
                return

            if phone_number:
                if not self._validate_local_phone(phone_number):
                    return
                phone_number = f"{self.ids.country_code_contact.text}{phone_number}"
            if email and not self._is_valid_email(email):
                self._show_input_error("Enter a valid contact email address.")
                return
            if website:
                website = self._normalize_http_url(website)
                if website is None:
                    self._show_input_error("Enter a valid contact website URL.")
                    return
            fullname_input.text = fullname

            fields = [
                "BEGIN:VCARD",
                "VERSION:3.0",
                f"N:;{self._escape_vcard_value(fullname)};;;",
                f"FN:{self._escape_vcard_value(fullname)}",
            ]
            for field, value in (
                ("TEL", phone_number),
                ("EMAIL", email),
                ("ORG", organization),
                ("URL", website),
            ):
                if value:
                    fields.append(f"{field}:{self._escape_vcard_value(value)}")
            if address:
                escaped_address = self._escape_vcard_value(address)
                fields.append(f"ADR;TYPE=HOME:;;{escaped_address};;;;")
            fields.append("END:VCARD")
            self.qr_create("\r\n".join(fields), label, screen_name)
        elif screen_name == 'phone':
            label = self.ids.label_phone.text
            phone = self.ids.phone_phone.text.strip()
            if not self._validate_local_phone(phone):
                return
            phone = f"{self.ids.country_code_phone.text}{phone}"
            data = f"tel:{phone}"
            self.qr_create(data, label, screen_name)
        elif screen_name == 'whatsapp':
            label = self.ids.label_whatsapp.text
            phone_number = self.ids.phone_whatsapp.text.strip()
            message = self.ids.message_whatsapp.text
            local_phone_digits = "".join(
                char for char in phone_number if char.isdigit()
            )
            if not self._validate_local_phone(local_phone_digits):
                return

            phone_digits = "".join(
                char
                for char in f"{self.ids.country_code_whatsapp.text}{local_phone_digits}"
                if char.isdigit()
            )
            data = f"https://wa.me/{phone_digits}"
            if message:
                data += f"?text={quote(message, safe='')}"
            self.qr_create(data, label, screen_name)

        elif screen_name == 'location':
            label = self.ids.label_location.text
            latitude = self.ids.latitude_location.text.strip()
            longitude = self.ids.longitude_location.text.strip()
            location_name = self.ids.location_name.text

            if not latitude or not longitude:
                self._show_input_error("Enter both latitude and longitude.")
                return

            try:
                latitude_value = float(latitude)
                longitude_value = float(longitude)
            except ValueError:
                self._show_input_error("Latitude and longitude must be numbers.")
                return
            if (
                not math.isfinite(latitude_value)
                or not math.isfinite(longitude_value)
                or not -90 <= latitude_value <= 90
                or not -180 <= longitude_value <= 180
            ):
                self._show_input_error(
                    "Enter a latitude from -90 to 90 and longitude from -180 to 180."
                )
                return
            data = f"geo:{latitude},{longitude}"
            self.qr_create(data, label, screen_name)
        else:
            self._show_input_error("Select a supported QR code type.")

    @staticmethod
    def _escape_wifi_value(value):
        return "".join(f"\\{char}" if char in '\\;,:\"' else char for char in value)

    @staticmethod
    def _escape_vcard_value(value):
        return (
            value.replace("\\", "\\\\")
            .replace("\r\n", "\n")
            .replace("\r", "\n")
            .replace("\n", r"\n")
            .replace(";", r"\;")
            .replace(",", r"\,")
        )

    def qr_create(self, data, label, screen_name):
        output_path = None
        try:
            qr = qrcode.QRCode(
                version=None,
                error_correction={
                    "Low": qrcode.constants.ERROR_CORRECT_L,
                    "Medium": qrcode.constants.ERROR_CORRECT_M,
                    "Quartile": qrcode.constants.ERROR_CORRECT_Q,
                    "High": qrcode.constants.ERROR_CORRECT_H,
                }[self.settings["qr_error_correction"]],
                box_size={
                    "Compact": 6,
                    "Standard": 10,
                    "High": 16,
                }[self.settings["qr_module_size"]],
                border=4,
            )
            qr.add_data(data)
            qr.make(fit=True)
            image = qr.make_image(fill_color="black", back_color="white")

            output_dir = self.generated_qr_dir
            output_dir.mkdir(exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            invalid_filename_chars = '<>:"/\\|?*'
            filename_stem = "".join(
                "_" if char in invalid_filename_chars or ord(char) < 32 else char
                for char in label.strip()
            ).rstrip(" .")
            if filename_stem.lower().endswith(".png"):
                filename_stem = filename_stem[:-4].rstrip(" .")

            reserved_names = {
                "CON", "PRN", "AUX", "NUL",
                *(f"COM{number}" for number in range(1, 10)),
                *(f"LPT{number}" for number in range(1, 10)),
            }
            if filename_stem.upper().split(".", 1)[0] in reserved_names:
                filename_stem = f"_{filename_stem}"
            if not filename_stem:
                filename_stem = f"{screen_name.upper()}_{timestamp}"

            output_path = output_dir / f"{filename_stem}.png"
            suffix = 1
            while output_path.exists():
                output_path = output_dir / f"{filename_stem}_{suffix}.png"
                suffix += 1

            image.save(str(output_path))
            created_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
            with closing(sqlite3.connect(self.history_db_path)) as connection:
                with connection:
                    connection.execute(
                        """
                        INSERT INTO qr_history (file_name, qr_type, created_at, qr_content)
                        VALUES (?, ?, ?, ?)
                        """,
                        (output_path.name, screen_name, created_at, data),
                    )
        except (
            OSError,
            sqlite3.Error,
            qrcode.exceptions.DataOverflowError,
            ValueError,
        ) as error:
            if output_path is not None:
                try:
                    output_path.unlink(missing_ok=True)
                except OSError as cleanup_error:
                    error = RuntimeError(
                        f"{error}; generated image cleanup also failed: {cleanup_error}"
                    )
            self._show_history_message("QR generation failed", str(error))
            return

        self._load_history()

        self.ids.qr.source = str(output_path)
        self.ids.qr.reload()
        self.ids.qr.opacity = 1
        self.ids.qr_placeholder.opacity = 0
        self.current_qr_path = output_path

        gallery_item = BoxLayout(
            orientation="horizontal",
            size_hint_y=None,
            height=dp(64),
            spacing=dp(12),
            padding=dp(6),
        )
        gallery_item.add_widget(Image(
            source=str(output_path),
            size_hint=(None, None),
            size=(dp(52), dp(52)),
        ))
        gallery_item.add_widget(Label(
            text=output_path.name,
            color=(1, 1, 1, 1),
            halign="left",
            valign="middle",
        ))
        self.ids.qr_gallery.add_widget(gallery_item)
        self.history_gallery_items[output_path.name] = gallery_item

    def record_scanned_qr(self, image, data, qr_type):
        type_names = {
            "Wi-Fi": "wi_fi",
            "WhatsApp": "whatsapp",
        }
        history_type = type_names.get(qr_type, qr_type.lower())
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        output_path = self.generated_qr_dir / f"SCANNED_{timestamp}.png"
        self.generated_qr_dir.mkdir(parents=True, exist_ok=True)
        try:
            if not cv2.imwrite(str(output_path), image):
                raise OSError("OpenCV could not write the scanned QR image.")
            created_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
            with closing(sqlite3.connect(self.history_db_path)) as connection:
                with connection:
                    connection.execute(
                        """
                        INSERT INTO qr_history (file_name, qr_type, created_at, qr_content)
                        VALUES (?, ?, ?, ?)
                        """,
                        (output_path.name, history_type, created_at, data),
                    )
        except (OSError, sqlite3.Error, cv2.error) as error:
            try:
                output_path.unlink(missing_ok=True)
            except OSError as cleanup_error:
                raise RuntimeError(
                    f"Could not update QR history ({error}); the image copy also "
                    f"could not be removed ({cleanup_error})."
                ) from cleanup_error
            raise RuntimeError(f"Could not add the scanned QR to history: {error}") from error
        self._load_history()
        return output_path

    def clear(self, screen_name):
        if screen_name == 'sms':
            self.ids.label_sms.text = ""
            self.ids.phone_sms.text = ""
            self.ids.country_code_sms.text = self.settings["default_country_code"]
            self.ids.message_sms.text = ""

        if screen_name == 'text':
            self.ids.label_text.text = ""
            self.ids.text_text.text = ""

        if screen_name == 'url':
            self.ids.label_url.text = ""
            self.ids.url_url.text = ""

        if screen_name == 'wi_fi':
            self.ids.label_wi_fi.text = ""
            self.ids.ssid_wi_fi.text = ""
            self.ids.password_wi_fi.text = ""
            self.ids.security_wi_fi.text = "WPA2"
            self.ids.hidden_wi_fi.active = False

        if screen_name == 'email':
            self.ids.label_email.text = ""
            self.ids.email_email.text = ""
            self.ids.subject_email.text = ""
            self.ids.message_email.text = ""

        if screen_name == 'contact':
            self.ids.label_contact.text = ""
            self.ids.fullname_contact.text = ""
            self.ids.phone_contact.text = ""
            self.ids.country_code_contact.text = self.settings["default_country_code"]
            self.ids.email_contact.text = ""
            self.ids.organization_contact.text = ""
            self.ids.website_contact.text = ""
            self.ids.address_contact.text = ""

        if screen_name == 'phone':
            self.ids.label_phone.text = ""
            self.ids.phone_phone.text = ""
            self.ids.country_code_phone.text = self.settings["default_country_code"]

        if screen_name == 'whatsapp':
            self.ids.label_whatsapp.text = ""
            self.ids.phone_whatsapp.text = ""
            self.ids.country_code_whatsapp.text = self.settings["default_country_code"]
            self.ids.message_whatsapp.text = ""

        if screen_name == 'location':
            self.ids.label_location.text = ""
            self.ids.latitude_location.text = ""
            self.ids.longitude_location.text = ""
            self.ids.location_name.text = ""

class QRApp(App):
    def build(self):
        return ManageScreen()

if __name__ == "__main__":
    QRApp().run()