"""Validate and classify decoded QR payloads."""

import re
from urllib.parse import parse_qs, urlparse


_PHONE_CHARS = re.compile(r"^[+0-9().\-\s]+$")


def _phone_number(value):
    value = value.strip()
    digits = "".join(character for character in value if character.isdigit())
    return value if digits and _PHONE_CHARS.fullmatch(value) else ""


def _vcard_fields(data):
    fields = {}
    for line in data.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.split(";", 1)[0].upper()
        if key in {"FN", "N", "TEL", "EMAIL", "ORG"} and value.strip():
            fields.setdefault(key, value.strip())
    return fields


def is_valid_http_url(value):
    if not isinstance(value, str) or any(
        character.isspace() or ord(character) < 32 or ord(character) == 127
        for character in value
    ):
        return False
    try:
        parsed = urlparse(value)
        return (
            parsed.scheme.lower() in {"http", "https"}
            and bool(parsed.hostname)
            and (parsed.port is None or 1 <= parsed.port <= 65535)
        )
    except ValueError:
        return False


def detect_qr_type(data):
    """Return a type and validated display fields without altering the payload."""
    if not isinstance(data, str) or not data.strip():
        return {"type": "Invalid", "valid": False, "details": {}}

    payload = data.strip()
    lower = payload.lower()

    if is_valid_http_url(payload):
        host = urlparse(payload).hostname.lower()
        if host == "wa.me" or host == "api.whatsapp.com":
            return {"type": "WhatsApp", "valid": True, "details": {"url": payload}}
        return {"type": "URL", "valid": True, "details": {"url": payload}}

    if lower.startswith("whatsapp://send"):
        parsed = urlparse(payload)
        details = parse_qs(parsed.query)
        phone = _phone_number(details.get("phone", [""])[0])
        if phone or details.get("text"):
            return {
                "type": "WhatsApp",
                "valid": True,
                "details": {"phone": phone, "message": details.get("text", [""])[0]},
            }

    if payload.upper().startswith("WIFI:"):
        fields = {}
        pieces = []
        current = []
        escaped = False
        for character in payload[5:]:
            if escaped:
                current.extend(("\\", character))
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == ";":
                pieces.append("".join(current))
                current = []
            else:
                current.append(character)
        if escaped:
            current.append("\\")
        pieces.append("".join(current))
        for field in pieces:
            if ":" in field:
                key, value = field.split(":", 1)
                fields[key.upper()] = re.sub(r"\\([\\;,:\"'])", r"\1", value)
        if fields.get("S"):
            return {
                "type": "Wi-Fi",
                "valid": True,
                "details": {
                    "ssid": fields["S"],
                    "security": fields.get("T", "unknown"),
                    "password": fields.get("P", ""),
                },
            }

    if lower.startswith("smsto:"):
        remainder = payload[6:]
        number, separator, message = remainder.partition(":")
        number = _phone_number(number)
        if number:
            return {
                "type": "SMS",
                "valid": True,
                "details": {"phone": number, "message": message if separator else ""},
            }
    if lower.startswith("sms:"):
        parsed = urlparse(payload)
        number = _phone_number(parsed.path)
        if number:
            return {
                "type": "SMS",
                "valid": True,
                "details": {
                    "phone": number,
                    "message": parse_qs(parsed.query).get("body", [""])[0],
                },
            }

    if lower.startswith("mailto:"):
        address = payload[7:].split("?", 1)[0].strip()
        if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", address):
            return {"type": "Email", "valid": True, "details": {"email": address}}

    if lower.startswith("begin:vcard") and "end:vcard" in lower:
        fields = _vcard_fields(payload)
        if fields:
            return {
                "type": "Contact",
                "valid": True,
                "details": {
                    "name": fields.get("FN", fields.get("N", "")),
                    "phone": fields.get("TEL", ""),
                    "email": fields.get("EMAIL", ""),
                    "organization": fields.get("ORG", ""),
                },
            }

    if lower.startswith("tel:"):
        number = _phone_number(payload[4:].split(";", 1)[0])
        if number:
            return {"type": "Phone", "valid": True, "details": {"phone": number}}

    if lower.startswith("geo:"):
        coordinates = payload[4:].split(";", 1)[0].split(",", 1)
        try:
            latitude, longitude = (float(value) for value in coordinates)
            if -90 <= latitude <= 90 and -180 <= longitude <= 180:
                return {
                    "type": "Location",
                    "valid": True,
                    "details": {"latitude": latitude, "longitude": longitude},
                }
        except (ValueError, TypeError):
            pass

    return {"type": "Text", "valid": True, "details": {"text": payload}}
