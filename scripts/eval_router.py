from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.agent.tool_router import _has_tool_or_os_intent

# (query, expected_is_tool, category)
CASES = [
    # English OS / Tool commands
    ("open notepad", True, "en_os"),
    ("close chrome", True, "en_os"),
    ("increase volume", True, "en_os"),
    ("mute audio", True, "en_os"),
    ("turn off wifi", True, "en_os"),
    ("turn on bluetooth", True, "en_os"),
    ("take a screenshot", True, "en_os"),
    ("minimize vscode", True, "en_os"),
    ("lock my laptop", True, "en_os"),
    ("check battery percentage", True, "en_os"),
    ("search my notes for bayes theorem", True, "en_os"),
    ("analyze my screen", True, "en_os"),
    ("organize downloads folder", True, "en_os"),
    ("open https://github.com", True, "en_os"),
    ("create folder test_demo", True, "en_os"),
    ("delete old.txt", True, "en_os"),
    ("set a reminder at 6 pm", True, "en_os"),
    ("pause music", True, "en_os"),
    ("set brightness to 50 percent", True, "en_os"),
    ("switch window to edge", True, "en_os"),
    # Hinglish OS / Tool commands
    ("notepad kholo", True, "hi_os"),
    ("chrome band kar do", True, "hi_os"),
    ("volume badha do", True, "hi_os"),
    ("awaaz kam karo", True, "hi_os"),
    ("wifi band karo", True, "hi_os"),
    ("bluetooth chalu karo", True, "hi_os"),
    ("battery kitni hai", True, "hi_os"),
    ("screenshot le lo", True, "hi_os"),
    ("screen dekho kya likha hai", True, "hi_os"),
    ("mere notes search karo", True, "hi_os"),
    ("downloads folder saaf kar do", True, "hi_os"),
    ("iska pdf bana do", True, "hi_os"),
    ("laptop lock kar do", True, "hi_os"),
    ("gaana rok do", True, "hi_os"),
    # Normal plain chat
    ("who is our prime minister", False, "chat"),
    ("what is photosynthesis", False, "chat"),
    ("explain recursion in python", False, "chat"),
    ("tell me a short joke", False, "chat"),
    ("difference between stack and queue", False, "chat"),
    ("capital of madhya pradesh", False, "chat"),
    ("how are you jarvis", False, "chat"),
    ("kya haal hai", False, "chat"),
    # Tricky plain chat (contains OS-like words in conceptual questions)
    ("who opened the batting for india", False, "tricky_chat"),
    ("how does a lithium battery work", False, "tricky_chat"),
    ("what is sliding window algorithm", False, "tricky_chat"),
    ("explain open source software", False, "tricky_chat"),
    ("what is the volume of a cylinder", False, "tricky_chat"),
    ("difference between close and quit in python", False, "tricky_chat"),
    ("how to create a good resume", False, "tricky_chat"),
    ("history of bluetooth technology", False, "tricky_chat"),
]

tp = tn = fp = fn = 0
failures = []
t0 = time.perf_counter()

for query, expected, cat in CASES:
    pred = bool(_has_tool_or_os_intent(query))
    if pred and expected:
        tp += 1
    elif not pred and not expected:
        tn += 1
    elif pred and not expected:
        fp += 1
        failures.append((cat, "FALSE_POS", query))
    else:
        fn += 1
        failures.append((cat, "FALSE_NEG", query))

elapsed_ms = (time.perf_counter() - t0) * 1000
total = len(CASES)
acc = (tp + tn) / total * 100

print(f"=== Router Accuracy Eval ({total} cases in {elapsed_ms:.2f} ms) ===")
print(f"Accuracy : {acc:.1f}% ({tp + tn}/{total})")
print(f"TP={tp} | TN={tn} | FP={fp} (chat misrouted as tool) | FN={fn} (tool missed)")
if failures:
    print("\nMismatches:")
    for cat, kind, q in failures:
        print(f"  [{kind:9s}] ({cat:11s}) -> {q}")
if acc < 95.0:
    sys.exit(1)
