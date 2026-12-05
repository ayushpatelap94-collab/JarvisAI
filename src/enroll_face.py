"""
Run this ONCE to register your face with Jarvis.
Run it as:  python -m src.enroll_face
(from the JarvisAI root folder, same way you'd run main.py)
"""

from .face_auth import enroll_face


if __name__ == "__main__":

    enroll_face()