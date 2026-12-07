import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from main import ManageScreen


class PhoneFormScreen(SimpleNamespace):
    def _validate_local_phone(self, phone):
        return ManageScreen._validate_local_phone(self, phone)


class PhoneCountryCodeTests(unittest.TestCase):
    def test_sms_qr_uses_selected_country_code(self):
        screen = PhoneFormScreen(
            ids=SimpleNamespace(
                label_sms=SimpleNamespace(text=""),
                phone_sms=SimpleNamespace(text="9123456789"),
                country_code_sms=SimpleNamespace(text="+44"),
                message_sms=SimpleNamespace(text="Call me"),
            ),
            qr_create=Mock(),
        )

        ManageScreen.qr_generate(screen, "sms")

        screen.qr_create.assert_called_once_with(
            "sms:+449123456789?body=Call%20me",
            "",
            "sms",
        )

    def test_contact_qr_uses_selected_country_code(self):
        screen = PhoneFormScreen(
            ids=SimpleNamespace(
                label_contact=SimpleNamespace(text=""),
                fullname_contact=SimpleNamespace(text="Jane Doe"),
                phone_contact=SimpleNamespace(text="9123456789"),
                country_code_contact=SimpleNamespace(text="+61"),
                email_contact=SimpleNamespace(text=""),
                organization_contact=SimpleNamespace(text=""),
                website_contact=SimpleNamespace(text=""),
                address_contact=SimpleNamespace(text=""),
            ),
            qr_create=Mock(),
            _escape_vcard_value=ManageScreen._escape_vcard_value,
        )

        ManageScreen.qr_generate(screen, "contact")

        data = screen.qr_create.call_args.args[0]
        self.assertIn("TEL:+619123456789", data)

    def test_phone_qr_uses_selected_country_code(self):
        screen = PhoneFormScreen(
            ids=SimpleNamespace(
                label_phone=SimpleNamespace(text=""),
                phone_phone=SimpleNamespace(text="9123456789"),
                country_code_phone=SimpleNamespace(text="+1"),
            ),
            qr_create=Mock(),
        )

        ManageScreen.qr_generate(screen, "phone")

        screen.qr_create.assert_called_once_with("tel:+19123456789", "", "phone")

    def test_phone_qr_does_not_prepend_a_second_plus(self):
        screen = PhoneFormScreen(
            ids=SimpleNamespace(
                label_phone=SimpleNamespace(text=""),
                phone_phone=SimpleNamespace(text="912345678"),
                country_code_phone=SimpleNamespace(text="+95"),
            ),
            qr_create=Mock(),
        )

        ManageScreen.qr_generate(screen, "phone")

        screen.qr_create.assert_called_once_with("tel:+95912345678", "", "phone")

    def test_whatsapp_qr_uses_selected_country_code(self):
        screen = PhoneFormScreen(
            ids=SimpleNamespace(
                label_whatsapp=SimpleNamespace(text=""),
                phone_whatsapp=SimpleNamespace(text="9123456789"),
                country_code_whatsapp=SimpleNamespace(text="+81"),
                message_whatsapp=SimpleNamespace(text=""),
            ),
            qr_create=Mock(),
        )

        ManageScreen.qr_generate(screen, "whatsapp")

        screen.qr_create.assert_called_once_with(
            "https://wa.me/819123456789",
            "",
            "whatsapp",
        )

    def test_whatsapp_qr_requires_local_number_even_with_country_code(self):
        screen = PhoneFormScreen(
            ids=SimpleNamespace(
                label_whatsapp=SimpleNamespace(text=""),
                phone_whatsapp=SimpleNamespace(text=""),
                country_code_whatsapp=SimpleNamespace(text="+81"),
                message_whatsapp=SimpleNamespace(text=""),
            ),
            qr_create=Mock(),
            _show_history_message=Mock(),
        )

        ManageScreen.qr_generate(screen, "whatsapp")

        screen.qr_create.assert_not_called()
        screen._show_history_message.assert_called_once_with(
            "Invalid phone number",
            "Enter a phone number that starts with 9.",
        )

    def test_phone_qr_rejects_number_not_starting_with_nine(self):
        screen = PhoneFormScreen(
            ids=SimpleNamespace(
                label_phone=SimpleNamespace(text=""),
                phone_phone=SimpleNamespace(text="8123456789"),
                country_code_phone=SimpleNamespace(text="+95"),
            ),
            qr_create=Mock(),
            _show_history_message=Mock(),
        )

        ManageScreen.qr_generate(screen, "phone")

        screen.qr_create.assert_not_called()
        screen._show_history_message.assert_called_once_with(
            "Invalid phone number",
            "Enter a phone number that starts with 9.",
        )

    def test_sms_qr_rejects_number_not_starting_with_nine(self):
        screen = PhoneFormScreen(
            ids=SimpleNamespace(
                label_sms=SimpleNamespace(text=""),
                phone_sms=SimpleNamespace(text="8123456789"),
                country_code_sms=SimpleNamespace(text="+95"),
                message_sms=SimpleNamespace(text=""),
            ),
            qr_create=Mock(),
            _show_history_message=Mock(),
        )

        ManageScreen.qr_generate(screen, "sms")

        screen.qr_create.assert_not_called()
        screen._show_history_message.assert_called_once_with(
            "Invalid phone number",
            "Enter a phone number that starts with 9.",
        )

    def test_contact_qr_rejects_number_not_starting_with_nine(self):
        screen = PhoneFormScreen(
            ids=SimpleNamespace(
                label_contact=SimpleNamespace(text=""),
                fullname_contact=SimpleNamespace(text="Jane Doe"),
                phone_contact=SimpleNamespace(text="8123456789"),
                country_code_contact=SimpleNamespace(text="+95"),
                email_contact=SimpleNamespace(text=""),
                organization_contact=SimpleNamespace(text=""),
                website_contact=SimpleNamespace(text=""),
                address_contact=SimpleNamespace(text=""),
            ),
            qr_create=Mock(),
            _show_history_message=Mock(),
            _escape_vcard_value=ManageScreen._escape_vcard_value,
        )

        ManageScreen.qr_generate(screen, "contact")

        screen.qr_create.assert_not_called()
        screen._show_history_message.assert_called_once_with(
            "Invalid phone number",
            "Enter a phone number that starts with 9.",
        )

    def test_whatsapp_qr_rejects_number_not_starting_with_nine(self):
        screen = PhoneFormScreen(
            ids=SimpleNamespace(
                label_whatsapp=SimpleNamespace(text=""),
                phone_whatsapp=SimpleNamespace(text="8123456789"),
                country_code_whatsapp=SimpleNamespace(text="+81"),
                message_whatsapp=SimpleNamespace(text=""),
            ),
            qr_create=Mock(),
            _show_history_message=Mock(),
        )

        ManageScreen.qr_generate(screen, "whatsapp")

        screen.qr_create.assert_not_called()
        screen._show_history_message.assert_called_once_with(
            "Invalid phone number",
            "Enter a phone number that starts with 9.",
        )


if __name__ == "__main__":
    unittest.main()
