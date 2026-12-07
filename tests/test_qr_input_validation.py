import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from main import ManageScreen


class QRFormScreen(SimpleNamespace):
    _show_input_error = ManageScreen._show_input_error
    _is_valid_email = staticmethod(ManageScreen._is_valid_email)
    _normalize_http_url = staticmethod(ManageScreen._normalize_http_url)
    _escape_wifi_value = staticmethod(ManageScreen._escape_wifi_value)
    _escape_vcard_value = staticmethod(ManageScreen._escape_vcard_value)


def field(text=""):
    return SimpleNamespace(text=text)


class QRInputValidationTests(unittest.TestCase):
    def test_invalid_form_inputs_show_errors_without_generating_qr(self):
        cases = [
            (
                "text",
                {"label_text": field(), "text_text": field()},
                "Enter text before generating a QR code.",
            ),
            (
                "url",
                {"label_url": field(), "url_url": field()},
                "Enter a website URL.",
            ),
            (
                "url",
                {"label_url": field(), "url_url": field("http://[")},
                "Enter a valid website URL.",
            ),
            (
                "wi_fi",
                {
                    "label_wi_fi": field(),
                    "ssid_wi_fi": field(),
                    "password_wi_fi": field("secret"),
                    "security_wi_fi": field("WPA2"),
                    "hidden_wi_fi": SimpleNamespace(active=False),
                },
                "Enter the Wi-Fi network name.",
            ),
            (
                "wi_fi",
                {
                    "label_wi_fi": field(),
                    "ssid_wi_fi": field("network"),
                    "password_wi_fi": field(),
                    "security_wi_fi": field("WPA2"),
                    "hidden_wi_fi": SimpleNamespace(active=False),
                },
                "Enter the Wi-Fi password.",
            ),
            (
                "wi_fi",
                {
                    "label_wi_fi": field(),
                    "ssid_wi_fi": field("network"),
                    "password_wi_fi": field("secret"),
                    "security_wi_fi": field("None"),
                    "hidden_wi_fi": SimpleNamespace(active=False),
                },
                "Select a valid Wi-Fi security type.",
            ),
            (
                "email",
                {
                    "label_email": field(),
                    "email_email": field(),
                    "subject_email": field(),
                    "message_email": field(),
                },
                "Enter an email address.",
            ),
            (
                "email",
                {
                    "label_email": field(),
                    "email_email": field("not-an-email"),
                    "subject_email": field(),
                    "message_email": field(),
                },
                "Enter a valid email address.",
            ),
            (
                "contact",
                {
                    "label_contact": field(),
                    "fullname_contact": field(),
                    "phone_contact": field(),
                    "email_contact": field(),
                    "organization_contact": field(),
                    "website_contact": field(),
                    "address_contact": field(),
                },
                "Enter a contact name.",
            ),
            (
                "contact",
                {
                    "label_contact": field(),
                    "fullname_contact": field("Jane"),
                    "phone_contact": field(),
                    "email_contact": field("invalid"),
                    "organization_contact": field(),
                    "website_contact": field(),
                    "address_contact": field(),
                },
                "Enter a valid contact email address.",
            ),
            (
                "contact",
                {
                    "label_contact": field(),
                    "fullname_contact": field("Jane"),
                    "phone_contact": field(),
                    "email_contact": field(),
                    "organization_contact": field(),
                    "website_contact": field("http://["),
                    "address_contact": field(),
                },
                "Enter a valid contact website URL.",
            ),
            (
                "location",
                {
                    "label_location": field(),
                    "latitude_location": field(),
                    "longitude_location": field(),
                    "location_name": field(),
                },
                "Enter both latitude and longitude.",
            ),
            (
                "location",
                {
                    "label_location": field(),
                    "latitude_location": field("north"),
                    "longitude_location": field("20"),
                    "location_name": field(),
                },
                "Latitude and longitude must be numbers.",
            ),
            (
                "location",
                {
                    "label_location": field(),
                    "latitude_location": field("91"),
                    "longitude_location": field("20"),
                    "location_name": field(),
                },
                "Enter a latitude from -90 to 90 and longitude from -180 to 180.",
            ),
            ("unsupported", {}, "Select a supported QR code type."),
        ]

        for screen_name, values, message in cases:
            with self.subTest(screen_name=screen_name, message=message):
                screen = QRFormScreen(
                    ids=SimpleNamespace(**values),
                    qr_create=Mock(),
                    _show_history_message=Mock(),
                )

                ManageScreen.qr_generate(screen, screen_name)

                screen.qr_create.assert_not_called()
                screen._show_history_message.assert_called_once_with(
                    "Invalid input",
                    message,
                )

    def test_qr_generation_failure_shows_error(self):
        screen = SimpleNamespace(
            _show_history_message=Mock(),
            settings={
                "qr_error_correction": "Medium",
                "qr_module_size": "Standard",
            },
        )
        with patch("main.qrcode.QRCode", side_effect=OSError("disk full")):
            ManageScreen.qr_create(screen, "payload", "label", "text")

        screen._show_history_message.assert_called_once_with(
            "QR generation failed",
            "disk full",
        )

    def test_qr_settings_control_error_correction_and_image_size(self):
        screen = SimpleNamespace(
            _show_history_message=Mock(),
            settings={
                "qr_error_correction": "High",
                "qr_module_size": "Compact",
            },
        )
        with patch("main.qrcode.QRCode", side_effect=OSError("test stop")) as qr:
            ManageScreen.qr_create(screen, "payload", "label", "text")

        self.assertEqual(
            qr.call_args.kwargs["error_correction"],
            2,
        )
        self.assertEqual(qr.call_args.kwargs["box_size"], 6)

    def test_settings_load_persisted_values_and_ignore_invalid_values(self):
        with TemporaryDirectory() as directory:
            settings_path = Path(directory) / "settings.json"
            settings_path.write_text(
                json.dumps({
                    "default_country_code": "+44",
                    "qr_error_correction": "High",
                    "qr_module_size": "invalid",
                    "auto_start_camera": False,
                }),
                encoding="utf-8",
            )
            screen = SimpleNamespace(
                settings_path=settings_path,
                DEFAULT_SETTINGS=ManageScreen.DEFAULT_SETTINGS,
                COUNTRY_CODES=ManageScreen.COUNTRY_CODES,
                _show_history_message=Mock(),
            )

            settings = ManageScreen._load_settings(screen)

        self.assertEqual(settings["default_country_code"], "+44")
        self.assertEqual(settings["qr_error_correction"], "High")
        self.assertEqual(settings["qr_module_size"], "Standard")
        self.assertFalse(settings["auto_start_camera"])
        screen._show_history_message.assert_not_called()

    def test_settings_selection_is_saved_to_disk(self):
        with TemporaryDirectory() as directory:
            settings_path = Path(directory) / "settings.json"
            screen = SimpleNamespace(
                settings_path=settings_path,
                COUNTRY_CODES=ManageScreen.COUNTRY_CODES,
                settings=ManageScreen.DEFAULT_SETTINGS.copy(),
                _apply_settings_to_controls=Mock(),
                _show_history_message=Mock(),
            )
            screen._save_settings = lambda updated: ManageScreen._save_settings(
                screen,
                updated,
            )

            ManageScreen.set_default_country_code(screen, "+44")

            saved = json.loads(settings_path.read_text(encoding="utf-8"))

        self.assertEqual(saved["default_country_code"], "+44")
        self.assertEqual(screen.settings["default_country_code"], "+44")


if __name__ == "__main__":
    unittest.main()
