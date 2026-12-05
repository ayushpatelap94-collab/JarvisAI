"""
Run this ONCE to register your voice with Jarvis.
Run it as:  python -m src.enroll_voice
(from the JarvisAI root folder, same way you'd run main.py)
"""

from .voice_auth import enroll_voice


if __name__ == "__main__":

    enroll_voice()