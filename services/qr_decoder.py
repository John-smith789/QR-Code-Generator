"""QR decoding with ZXing-C++ and an OpenCV fallback."""

import threading

import cv2
import numpy as np
import zxingcpp


class QRDecoder:
    def __init__(self):
        self._detector = cv2.QRCodeDetector()
        self._lock = threading.Lock()

    def decode(self, image):
        """Decode distinct QR payloads from an OpenCV image or Pillow image."""
        if image is None:
            return []

        if isinstance(image, np.ndarray):
            source = image
        else:
            source = np.asarray(image.convert("RGB"))
            source = cv2.cvtColor(source, cv2.COLOR_RGB2BGR)

        if source.size == 0:
            return []

        with self._lock:
            try:
                results = self._decode_zxing(source)
            except (cv2.error, RuntimeError, TypeError, ValueError):
                results = []

            if not results:
                results = self._decode_opencv(source)

        return self._remove_duplicates(results)

    @staticmethod
    def _decode_zxing(image):
        results = []
        for barcode in zxingcpp.read_barcodes(
            image,
            formats=zxingcpp.BarcodeFormat.QRCode,
        ):
            if not barcode.text:
                continue
            position = barcode.position
            points = [
                [position.top_left.x, position.top_left.y],
                [position.top_right.x, position.top_right.y],
                [position.bottom_right.x, position.bottom_right.y],
                [position.bottom_left.x, position.bottom_left.y],
            ]
            results.append({"data": barcode.text, "points": points})
        return results

    def _decode_opencv(self, image):
        results = []
        try:
            found, decoded, points, _ = self._detector.detectAndDecodeMulti(image)
            if found:
                for index, value in enumerate(decoded):
                    if value:
                        polygon = points[index].tolist() if points is not None else []
                        results.append({"data": value, "points": polygon})
        except cv2.error:
            pass

        if not results:
            try:
                value, points, _ = self._detector.detectAndDecode(image)
                if value:
                    polygon = (
                        points[0].tolist()
                        if points is not None and len(points)
                        else []
                    )
                    results.append({"data": value, "points": polygon})
            except cv2.error:
                pass
        return results

    @staticmethod
    def _remove_duplicates(results):
        unique = []
        seen = set()
        for result in results:
            if result["data"] not in seen:
                unique.append(result)
                seen.add(result["data"])
        return unique
