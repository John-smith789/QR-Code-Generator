
"""Background webcam capture and rate-limited QR decoding.

Designed for the existing Kivy ScannerScreen.

Callback contract:
    on_frame(frame)             -> Background thread
    on_codes(codes, frame)      -> Background thread, optional
    on_error(message)           -> Background thread

The ScannerScreen is responsible for dispatching UI updates
through Kivy Clock.
"""

from contextlib import contextmanager
import platform
import threading
import time

import cv2

from .qr_decoder import QRDecoder

_OPENCV_LOG_LOCK = threading.RLock()

@contextmanager
def _quiet_camera_backend_logs():
    """Temporarily suppress OpenCV backend logs."""

    logging = getattr(
        getattr(cv2, "utils", None),
        "logging",
        None,
    )

    get_level = getattr(logging, "getLogLevel", None)
    set_level = getattr(logging, "setLogLevel", None)
    silent_level = getattr(logging, "LOG_LEVEL_SILENT", 0)

    if get_level is None or set_level is None:
        get_level = getattr(cv2, "getLogLevel", None)
        set_level = getattr(cv2, "setLogLevel", None)
        silent_level = getattr(cv2, "LOG_LEVEL_SILENT", 0)

    if get_level is None or set_level is None:
        yield
        return

    with _OPENCV_LOG_LOCK:
        try:
            previous_level = get_level()
            set_level(silent_level)
        except (cv2.error, AttributeError, TypeError):
            yield
            return

        try:
            yield
        finally:
            try:
                set_level(previous_level)
            except (cv2.error, AttributeError, TypeError):
                pass

class CameraService:
    """Manage webcam capture and background QR decoding."""

    def __init__(
        self,
        decoder=None,
        preview_fps=60,
        decode_interval=0.30,
        duplicate_window=3.0,
    ):
        self.decoder = decoder or QRDecoder()

        self.preview_fps = max(1, preview_fps)
        self.decode_interval = max(0.05, decode_interval)
        self.duplicate_window = max(0.0, duplicate_window)

        self._lock = threading.RLock()

        self._stop_event = threading.Event()

        self._thread = None
        self._decoder_thread = None
        self._capture = None

        self._generation = 0

    # --------------------------------------------------
    # CALLBACKS
    # --------------------------------------------------

    @staticmethod
    def _safe_callback(callback, *args):
        """Execute a callback without killing the worker thread."""

        try:
            callback(*args)
        except Exception as error:
            print(
                f"[CameraService] Callback error: {error}"
            )

    # --------------------------------------------------
    # CAMERA DISCOVERY
    # --------------------------------------------------

    @staticmethod
    def _open_camera(index):
        """Open a camera using the appropriate backend."""

        if platform.system() == "Windows":
            backends = (
                cv2.CAP_ANY,
                cv2.CAP_DSHOW,
                cv2.CAP_MSMF,
            )
        else:
            backends = (cv2.CAP_ANY,)

        with _quiet_camera_backend_logs():

            for backend in backends:
                capture = None

                try:
                    capture = cv2.VideoCapture(
                        index,
                        backend,
                    )

                    if capture.isOpened():
                        return capture

                except (cv2.error, OSError, RuntimeError):
                    pass

                if capture is not None:
                    try:
                        capture.release()
                    except Exception:
                        pass

        return None

    @staticmethod
    def enumerate_cameras(max_devices=5):
        """Find available cameras and release every probe."""

        available = []

        for index in range(max_devices):
            
            capture = CameraService._open_camera(index)
            
            if capture is None:
                continue

            try:
                success, frame = capture.read()

                if success and frame is not None:
                    available.append(index)

            except (cv2.error, OSError, RuntimeError):
                pass

            finally:
                try:
                    capture.release()
                except Exception:
                    pass

        return available

    # --------------------------------------------------
    # START
    # --------------------------------------------------

    def start(
        self,
        index,
        on_frame,
        on_codes,
        on_error,
    ):
        """Start camera capture.

        Callbacks are called from background threads. Pass ``None`` for
        ``on_codes`` to disable QR decoding. UI callbacks must schedule
        their own Kivy updates.
        """

        previous = self.stop()

        with self._lock:

            generation = self._generation

            stop_event = threading.Event()
            self._stop_event = stop_event

            thread = threading.Thread(
                target=self._start_after_previous,
                args=(
                    previous,
                    generation,
                    stop_event,
                    index,
                    on_frame,
                    on_codes,
                    on_error,
                ),
                name="qr-camera",
                daemon=True,
            )

            self._thread = thread

        thread.start()

    def _start_after_previous(
        self,
        previous,
        generation,
        stop_event,
        index,
        on_frame,
        on_codes,
        on_error,
    ):
        """Wait for the previous camera session to terminate."""

        if (
            previous is not None
            and previous is not threading.current_thread()
        ):
            previous.join()

        with self._lock:

            if (
                generation != self._generation
                or stop_event.is_set()
            ):
                return

        self._capture_loop(
            index,
            generation,
            stop_event,
            on_frame,
            on_codes,
            on_error,
        )

    # --------------------------------------------------
    # CAPTURE LOOP
    # --------------------------------------------------

    def _capture_loop(
        self,
        index,
        generation,
        stop_event,
        on_frame,
        on_codes,
        on_error,
    ):
        """Capture frames and run QR decoding separately."""

        capture = None
        decoder_thread = None

        try:

            capture = self._open_camera(index)

            if capture is None:

                if not stop_event.is_set():
                    self._safe_callback(
                        on_error,
                        "Camera unavailable. Check camera connection and permissions.",
                    )

                return

            with self._lock:

                if (
                    generation != self._generation
                    or stop_event.is_set()
                ):
                    capture.release()
                    return

                self._capture = capture

            if not capture.isOpened():

                self._safe_callback(
                    on_error,
                    "Could not initialize the camera.",
                )

                return

            # Reduce internal camera buffering.
            capture.set(
                cv2.CAP_PROP_BUFFERSIZE,
                1,
            )

            # Shared latest-frame storage.
            latest_frame = [None]
            latest_sequence = [0]

            frame_lock = threading.Lock()

            # ------------------------------------------
            # DECODER THREAD
            # ------------------------------------------

            def decode_latest_frames():

                recent_codes = {}
                last_decoded_sequence = 0

                while not stop_event.wait(
                    self.decode_interval
                ):

                    with frame_lock:

                        frame = latest_frame[0]
                        sequence = latest_sequence[0]

                    if frame is None:
                        continue

                    # Skip already processed frames.
                    if sequence == last_decoded_sequence:
                        continue

                    last_decoded_sequence = sequence

                    now = time.monotonic()

                    try:

                        decoded = self.decoder.decode(frame)

                    except Exception as error:

                        if not stop_event.is_set():

                            self._safe_callback(
                                on_error,
                                f"QR detection error: {error}",
                            )

                        return

                    if not decoded:
                        continue

                    fresh_codes = []

                    for code in decoded:

                        value = code.get("data")

                        if value is None:
                            continue

                        if isinstance(value, bytes):
                            key = value.decode(
                                "utf-8",
                                errors="replace",
                            )
                        else:
                            key = str(value)

                        if not key:
                            continue

                        previous_time = recent_codes.get(
                            key,
                            0,
                        )

                        if (
                            now - previous_time
                            > self.duplicate_window
                        ):
                            fresh_codes.append(code)

                        recent_codes[key] = now

                    # Remove expired duplicate entries.
                    recent_codes = {
                        key: timestamp
                        for key, timestamp in recent_codes.items()
                        if now - timestamp <= self.duplicate_window
                    }

                    if fresh_codes and not stop_event.is_set():

                        self._safe_callback(
                            on_codes,
                            fresh_codes,
                            frame.copy(),
                        )

            if on_codes is not None:
                decoder_thread = threading.Thread(
                    target=decode_latest_frames,
                    name="qr-camera-decoder",
                    daemon=True,
                )

                with self._lock:
                    if generation != self._generation:
                        stop_event.set()
                        return

                    self._decoder_thread = decoder_thread

                decoder_thread.start()

            # ------------------------------------------
            # CAMERA FRAME THREAD
            # ------------------------------------------

            frame_interval = 1.0 / self.preview_fps
            last_frame_time = 0.0

            while not stop_event.is_set():

                success, frame = capture.read()

                if stop_event.is_set():
                    break

                if not success or frame is None:

                    self._safe_callback(
                        on_error,
                        "Camera disconnected. Reconnect it and try again.",
                    )

                    break

                now = time.monotonic()

                if on_codes is not None:
                    with frame_lock:
                        latest_frame[0] = frame
                        latest_sequence[0] += 1

                # Send preview frames at a limited rate.
                if now - last_frame_time >= frame_interval:

                    self._safe_callback(
                        on_frame,
                        frame.copy(),
                    )

                    last_frame_time = now

        except Exception as error:

            if not stop_event.is_set():

                self._safe_callback(
                    on_error,
                    f"Camera processing error: {error}",
                )

        finally:

            stop_event.set()

            # Wait for decoder to stop.
            if (
                decoder_thread is not None
                and decoder_thread.is_alive()
                and decoder_thread is not threading.current_thread()
            ):
                decoder_thread.join(timeout=1.5)

            # Release camera.
            if capture is not None:

                try:
                    capture.release()
                except Exception:
                    pass

            with self._lock:

                if self._capture is capture:
                    self._capture = None

                if self._decoder_thread is decoder_thread:
                    self._decoder_thread = None

    # --------------------------------------------------
    # STOP
    # --------------------------------------------------

    def stop(self):
        """Stop the current camera session.

        Returns the previous camera thread so a new session
        can wait for its termination.
        """

        with self._lock:

            self._generation += 1

            stop_event = self._stop_event
            stop_event.set()

            capture = self._capture
            previous_thread = self._thread

        # Releasing the device may unblock capture.read().
        if capture is not None:

            try:
                capture.release()
            except Exception:
                pass

        # Do not join the current thread.
        if (
            previous_thread is not None
            and previous_thread.is_alive()
            and previous_thread is not threading.current_thread()
        ):

            previous_thread.join(timeout=2.0)

        return previous_thread

    # --------------------------------------------------
    # STATUS
    # --------------------------------------------------

    @property
    def is_running(self):
        """Return whether the camera worker is running."""

        with self._lock:

            return (
                self._thread is not None
                and self._thread.is_alive()
                and not self._stop_event.is_set()
            )

    @property
    def is_open(self):
        """Return whether a camera capture exists."""

        with self._lock:
            return self._capture is not None
