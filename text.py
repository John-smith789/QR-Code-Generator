import cv2


def camera(index=0):
    """Open the selected camera and show a live preview."""
    capture = cv2.VideoCapture(index)

    if not capture.isOpened():
        capture.release()
        raise RuntimeError(f"Could not open camera {index}")

    try:
        while True:
            success, frame = capture.read()
            if not success:
                raise RuntimeError("Could not read a frame from the camera")

            cv2.imshow("Camera", cv2.flip(frame, 1))
            if cv2.waitKey(1) & 0xFF in (ord("q"), 27):
                break
    finally:
        capture.release()
        cv2.destroyWindow("Camera")


if __name__ == "__main__":
    camera()
