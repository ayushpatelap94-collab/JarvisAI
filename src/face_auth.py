try:
    from .camera_utils import acquire_camera, release_camera_later, release_camera_now
    from .config_loader import get_owner_name
    from .timing_log import mark
except ImportError:
    from camera_utils import acquire_camera, release_camera_later, release_camera_now
    from config_loader import get_owner_name
    from timing_log import mark
import os
import time

import numpy as np
import cv2


FACE_DIR = os.path.join(
    os.path.dirname(__file__),
    "..",
    "face_data"
)

MODEL_PATH = os.path.join(FACE_DIR, "face_model.yml")

# CASCADE FILE: pointed at our OWN project folder instead
# of cv2.data.haarcascades, because that package-internal
# path was missing the actual .xml file on this machine
# (a known OpenCV packaging issue). Download it once from:
# raw.githubusercontent.com/opencv/opencv/master/data/
#   haarcascades/haarcascade_frontalface_default.xml
# and place it at face_data/haarcascade_frontalface_default.xml

CASCADE_PATH = os.path.join(
    FACE_DIR,
    "haarcascade_frontalface_default.xml"
)

CONFIDENCE_THRESHOLD = 78

OWNER_LABEL = 1

if not os.path.exists(CASCADE_PATH):
    _cv_data = getattr(cv2, "data", None)
    _fallback = (
        os.path.join(_cv_data.haarcascades, "haarcascade_frontalface_default.xml")
        if _cv_data is not None and hasattr(_cv_data, "haarcascades")
        else None
    )
    if _fallback and os.path.exists(_fallback):
        CASCADE_PATH = _fallback
    else:
        raise FileNotFoundError(
            "Haar Cascade file not found at: " + CASCADE_PATH +
            "  Download it from raw.githubusercontent.com/"
            "opencv/opencv/master/data/haarcascades/"
            "haarcascade_frontalface_default.xml and place "
            "it in the face_data folder."
        )

_face_cascade = cv2.CascadeClassifier(CASCADE_PATH)


# =================================================
# HELPERS
# =================================================

def _emit_event(callback, **payload):
    if callback is None:
        return
    try:
        callback(**payload)
    except TypeError:
        try:
            callback(payload)
        except Exception:
            pass
    except Exception:
        pass


def _detect_face_with_box(gray_frame):

    faces = _face_cascade.detectMultiScale(
        gray_frame,
        scaleFactor=1.1,
        minNeighbors=5,
        minSize=(100, 100)
    )

    if len(faces) == 0:

        return None, None

    # Pick the largest detected face (closest to camera).
    x, y, w, h = max(
        faces,
        key=lambda f: f[2] * f[3]
    )

    return (
        gray_frame[y:y + h, x:x + w],
        (int(x), int(y), int(w), int(h)),
    )


def _detect_face(gray_frame):

    face, _box = _detect_face_with_box(
        gray_frame
    )

    return face


# =================================================
# ENROLL (run once, manually, via enroll_face.py)
# =================================================

def enroll_face(num_samples=20, timeout_seconds=45):
    """Capture a replacement owner profile transactionally.

    The existing face model is preserved until a new model has been captured,
    trained and successfully re-opened.  This makes re-enrollment safe: a
    camera failure or interrupted capture cannot destroy the last good profile.
    """

    os.makedirs(FACE_DIR, exist_ok=True)

    try:
        num_samples = max(5, int(num_samples))
    except Exception:
        num_samples = 20

    try:
        timeout_seconds = max(10.0, float(timeout_seconds))
    except Exception:
        timeout_seconds = 45.0

    cap = acquire_camera()

    if cap is None:
        print("Webcam not available. Cannot enroll.")
        return False

    print("=" * 50)
    print("FACE ENROLLMENT")
    print(
        "Look at the camera. Slowly turn your head "
        "slightly left/right/up/down while it captures."
    )
    print(
        "Your current face profile will stay untouched until "
        "the new profile is fully saved."
    )
    print("=" * 50)

    samples = []
    started = time.monotonic()
    time.sleep(1)

    try:
        while (
            len(samples) < num_samples
            and (time.monotonic() - started) < timeout_seconds
        ):
            ret, frame = cap.read()

            if not ret:
                time.sleep(0.05)
                continue

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            face = _detect_face(gray)

            if face is not None:
                face_resized = cv2.resize(face, (200, 200))
                samples.append(face_resized)
                print(f"Captured {len(samples)}/{num_samples}")
                time.sleep(0.25)

    finally:
        release_camera_now()

    required_samples = max(5, min(num_samples, 12))
    if len(samples) < required_samples:
        print(
            "Not enough face samples captured before the enrollment timeout. "
            "Your previous face profile was preserved. Try again with better lighting."
        )
        return False

    recognizer = cv2.face.LBPHFaceRecognizer_create()
    labels = [OWNER_LABEL] * len(samples)

    temp_model = os.path.join(
        FACE_DIR,
        f".face_model.{os.getpid()}.tmp.yml",
    )

    try:
        recognizer.train(samples, np.array(labels))
        recognizer.save(temp_model)

        if not os.path.exists(temp_model) or os.path.getsize(temp_model) <= 0:
            raise RuntimeError("OpenCV did not create a valid temporary face model.")

        # Re-open the temporary model before replacing the known-good profile.
        validator = cv2.face.LBPHFaceRecognizer_create()
        validator.read(temp_model)

        os.replace(temp_model, MODEL_PATH)

        print("\nFace profile saved successfully.")
        print(f"Saved to: {MODEL_PATH}")
        return True

    except Exception as exc:
        print(
            "Face enrollment failed while building the new profile. "
            "Your previous face profile was preserved."
        )
        try:
            import logging
            logging.getLogger(__name__).exception("Face enrollment failed: %s", exc)
        except Exception:
            pass
        return False

    finally:
        try:
            if os.path.exists(temp_model):
                os.remove(temp_model)
        except Exception:
            pass


# =================================================
# BASIC LIVENESS CHECK (light deterrent, not strong
# anti-spoof security -- see notes above)
# =================================================

def _check_liveness(
    cap,
    frames=6,
    delay=0.2,
    min_diff=0.2,
    event_callback=None,
):

    prev = None
    diffs = []
    last_frame = None
    last_box = None

    for _ in range(frames):

        ret, frame = cap.read()

        if not ret:

            continue

        last_frame = frame

        gray = cv2.cvtColor(
            frame,
            cv2.COLOR_BGR2GRAY
        )

        face, face_box = _detect_face_with_box(
            gray
        )

        if face is None:

            _emit_event(
                event_callback,
                phase="LIVENESS",
                message="Checking liveness...",
                frame=frame,
                frame_size=(
                    int(frame.shape[1]),
                    int(frame.shape[0]),
                ),
                face_box=None,
            )

            continue

        last_box = face_box

        face_resized = cv2.resize(
            face,
            (200, 200)
        ).astype("float32")

        if prev is not None:

            diff = float(
                np.mean(
                    np.abs(face_resized - prev)
                )
            )

            diffs.append(diff)

        prev = face_resized

        _emit_event(
            event_callback,
            phase="LIVENESS",
            message="Checking liveness...",
            frame=frame,
            frame_size=(
                int(frame.shape[1]),
                int(frame.shape[0]),
            ),
            face_box=face_box,
            liveness_score=(
                float(sum(diffs) / len(diffs))
                if diffs
                else None
            ),
        )

        time.sleep(delay)

    if not diffs:

        _emit_event(
            event_callback,
            phase="FAILED",
            message="Liveness could not be confirmed.",
            frame=last_frame,
            frame_size=(
                (int(last_frame.shape[1]), int(last_frame.shape[0]))
                if last_frame is not None
                else None
            ),
            face_box=last_box,
            liveness_passed=False,
        )

        return False, None

    avg_diff = sum(diffs) / len(diffs)
    live = avg_diff >= min_diff

    _emit_event(
        event_callback,
        phase=(
            "LIVENESS_PASS"
            if live
            else "FAILED"
        ),
        message=(
            "Liveness verified."
            if live
            else "Liveness check failed."
        ),
        frame=last_frame,
        frame_size=(
            (int(last_frame.shape[1]), int(last_frame.shape[0]))
            if last_frame is not None
            else None
        ),
        face_box=last_box,
        liveness_score=float(avg_diff),
        liveness_passed=bool(live),
    )

    return bool(live), float(avg_diff)


# =================================================
# VERIFY (used automatically as voice-auth fallback)
# =================================================

def verify_face(
    timeout_seconds=8,
    event_callback=None,
):
    """
    Returns True only if:
      1. A face is detected within the timeout, AND
      2. It matches the enrolled owner profile, AND
      3. The basic liveness check passes.

    event_callback is optional and receives real authentication progress
    (camera frames, detected face bounds, confidence score and liveness result)
    for the HUD. Authentication behavior remains fail-safe if the HUD is absent.
    """

    _emit_event(
        event_callback,
        phase="STARTING",
        message="Loading enrolled face profile...",
        threshold=CONFIDENCE_THRESHOLD,
        verified=None,
    )

    if not os.path.exists(MODEL_PATH):

        print("No face profile enrolled yet.")

        _emit_event(
            event_callback,
            phase="FAILED",
            message="No enrolled face profile was found.",
            threshold=CONFIDENCE_THRESHOLD,
            verified=False,
        )

        return False

    try:

        recognizer = cv2.face.LBPHFaceRecognizer_create()

        recognizer.read(MODEL_PATH)

    except Exception as e:

        print("Face Model Load Error:", e)

        _emit_event(
            event_callback,
            phase="FAILED",
            message="Face model could not be loaded.",
            threshold=CONFIDENCE_THRESHOLD,
            verified=False,
        )

        return False

    cap = acquire_camera()

    if cap is None:

        print(
            "Webcam not available -- "
            "face verification failed."
        )

        _emit_event(
            event_callback,
            phase="FAILED",
            message="Camera is unavailable.",
            threshold=CONFIDENCE_THRESHOLD,
            verified=False,
        )

        return False

    # Smaller capture resolution = faster per-frame face detection.
    # cap.set(cv2.CAP_PROP_FRAME_WIDTH, 480)
    # cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 360)

    _emit_event(
        event_callback,
        phase="CAMERA_READY",
        message=f"Camera ready. Looking for {get_owner_name()}...",
        threshold=CONFIDENCE_THRESHOLD,
        verified=None,
    )

    try:

        start = time.time()

        matched = False
        matched_frame = None
        matched_box = None
        matched_confidence = None

        while time.time() - start < timeout_seconds:

            ret, frame = cap.read()

            if not ret:

                time.sleep(0.03)
                continue

            gray = cv2.cvtColor(
                frame,
                cv2.COLOR_BGR2GRAY
            )

            face, face_box = _detect_face_with_box(
                gray
            )

            if face is None:

                _emit_event(
                    event_callback,
                    phase="SEARCHING",
                    message="Searching for a face...",
                    frame=frame,
                    frame_size=(
                        int(frame.shape[1]),
                        int(frame.shape[0]),
                    ),
                    face_box=None,
                    threshold=CONFIDENCE_THRESHOLD,
                    verified=None,
                )

                continue

            face_resized = cv2.resize(
                face,
                (200, 200)
            )

            label, confidence = recognizer.predict(
                face_resized
            )

            print(
                f"Face match confidence: {confidence:.1f} "
                f"(lower is better, threshold "
                f"{CONFIDENCE_THRESHOLD})"
            )

            _emit_event(
                event_callback,
                phase="MATCHING",
                message="Comparing face with owner profile...",
                frame=frame,
                frame_size=(
                    int(frame.shape[1]),
                    int(frame.shape[0]),
                ),
                face_box=face_box,
                confidence=float(confidence),
                threshold=CONFIDENCE_THRESHOLD,
                verified=None,
            )

            if (
                label == OWNER_LABEL
                and confidence <= CONFIDENCE_THRESHOLD
            ):

                matched = True
                matched_frame = frame
                matched_box = face_box
                matched_confidence = float(confidence)

                break

        if not matched:

            print("Face did not match.")

            _emit_event(
                event_callback,
                phase="FAILED",
                message="Owner face was not verified.",
                confidence=matched_confidence,
                threshold=CONFIDENCE_THRESHOLD,
                verified=False,
            )

            return False

        _emit_event(
            event_callback,
            phase="MATCHED",
            message="Face matched. Checking liveness...",
            frame=matched_frame,
            frame_size=(
                (
                    int(matched_frame.shape[1]),
                    int(matched_frame.shape[0]),
                )
                if matched_frame is not None
                else None
            ),
            face_box=matched_box,
            confidence=matched_confidence,
            threshold=CONFIDENCE_THRESHOLD,
            verified=None,
        )

        print("Checking liveness...")

        live, _liveness_score = _check_liveness(
            cap,
            event_callback=event_callback,
        )

        if not live:

            print(
                "Liveness check failed -- "
                "possible static photo."
            )

            _emit_event(
                event_callback,
                phase="FAILED",
                message="Liveness check failed.",
                confidence=matched_confidence,
                threshold=CONFIDENCE_THRESHOLD,
                liveness_passed=False,
                verified=False,
            )

            return False

        _emit_event(
            event_callback,
            phase="VERIFIED",
            message=f"Face and liveness verified. Welcome, {get_owner_name()}.",
            confidence=matched_confidence,
            threshold=CONFIDENCE_THRESHOLD,
            liveness_passed=True,
            verified=True,
        )

        return True

    except Exception as e:

        print("Face Verify Error:", e)

        _emit_event(
            event_callback,
            phase="FAILED",
            message="Face verification encountered an internal error.",
            threshold=CONFIDENCE_THRESHOLD,
            verified=False,
        )

        return False

    finally:

        release_camera_later()
