"""
STANDALONE DIAGNOSTIC TOOL -- not part of Jarvis itself.
Run this directly to check your microphone setup.
"""

import sounddevice as sd
import audioop


SAMPLE_RATE = 16000
CHUNK_SIZE = 1600   # 100ms


print("=" * 50)
print("STEP 1: AVAILABLE AUDIO INPUT DEVICES")
print("=" * 50)

devices = sd.query_devices()

for i, d in enumerate(devices):

    if d["max_input_channels"] > 0:

        marker = ""

        try:
            if i == sd.default.device[0]:
                marker = "   <-- CURRENTLY DEFAULT (Jarvis uses this)"
        except Exception:
            pass

        print(f"[{i}] {d['name']}  "
              f"(inputs: {d['max_input_channels']}){marker}")

print()
print("=" * 50)
print("STEP 2: LIVE MIC LEVEL TEST (10 seconds)")
print("=" * 50)
print("Stay SILENT for the first 3 seconds.")
print("Then SPEAK NORMALLY (say something) for the rest.")
print()


levels = []


def callback(indata, frames, time, status):

    volume = audioop.rms(bytes(indata), 2)

    levels.append(volume)

    bar = "#" * min(int(volume / 50), 60)

    print(f"RMS: {volume:5d}  {bar}")


with sd.RawInputStream(
    samplerate=SAMPLE_RATE,
    blocksize=CHUNK_SIZE,
    dtype="int16",
    channels=1,
    callback=callback
):

    sd.sleep(10000)


print()
print("=" * 50)
print("SUMMARY")
print("=" * 50)

if levels:

    print(f"Minimum RMS seen : {min(levels)}")
    print(f"Maximum RMS seen : {max(levels)}")
    print(f"Average RMS      : {sum(levels)//len(levels)}")

else:

    print("No audio captured -- microphone may not be working "
          "or wrong device is selected.")