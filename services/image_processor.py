"""OpenCV image loading, rotation, cropping, and QR decoding helpers."""

from pathlib import Path

import cv2
import numpy as np

from .qr_decoder import QRDecoder


SUPPORTED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_IMAGE_PIXELS = 50_000_000


class ImageProcessingError(ValueError):
    """An image could not be safely opened or processed."""


class ImageProcessor:
    def __init__(self, decoder=None):
        self.decoder = decoder or QRDecoder()

    def load(self, path):
        path = Path(path)
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            raise ImageProcessingError("Choose a PNG, JPG, JPEG, BMP, or WEBP image.")
        try:
            if not path.is_file():
                raise ImageProcessingError("The selected image is no longer available.")
            file_size = path.stat().st_size
            if file_size > MAX_IMAGE_BYTES:
                raise ImageProcessingError("The image is larger than the 20 MB limit.")
            encoded = np.fromfile(path, dtype=np.uint8)
            image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
            if image is None:
                raise ImageProcessingError("Could not decode the selected image.")
            height, width = image.shape[:2]
            if width * height > MAX_IMAGE_PIXELS:
                raise ImageProcessingError("The image dimensions are too large to process.")
            return image
        except ImageProcessingError:
            raise
        except (OSError, cv2.error, ValueError) as error:
            raise ImageProcessingError(f"Could not open this image: {error}") from error

    @staticmethod
    def create_preview(image, max_dimension=1600):
        height, width = image.shape[:2]
        scale = min(1, max_dimension / max(height, width))
        if scale >= 1:
            return image.copy()
        return cv2.resize(
            image,
            (max(1, int(width * scale)), max(1, int(height * scale))),
            interpolation=cv2.INTER_AREA,
        )

    @staticmethod
    def rotate(image, quarter_turns):
        turns = quarter_turns % 4
        if turns == 0:
            return image.copy()
        rotation = {
            1: cv2.ROTATE_90_CLOCKWISE,
            2: cv2.ROTATE_180,
            3: cv2.ROTATE_90_COUNTERCLOCKWISE,
        }[turns]
        return cv2.rotate(image, rotation)

    @staticmethod
    def crop(image, bounds):
        left, top, right, bottom = bounds
        height, width = image.shape[:2]
        if (
            not all(isinstance(value, (int, float)) for value in bounds)
            or not all(np.isfinite(value) for value in bounds)
            or left < 0
            or top < 0
            or right > width
            or bottom > height
            or right <= left
            or bottom <= top
        ):
            raise ImageProcessingError("The selected crop area is invalid.")
        left, top, right, bottom = (
            int(round(value))
            for value in (left, top, right, bottom)
        )
        if right <= left or bottom <= top:
            raise ImageProcessingError("The selected crop area is invalid.")
        return image[top:bottom, left:right].copy()

    def decode(self, image):
        return self.decoder.decode(image)
