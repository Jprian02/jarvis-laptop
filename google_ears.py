"""Listening in Indian English with Google's free online speech recognition.

Only the command after the beep is sent, never the wake-word listening. Without internet,
Jarvis falls back to the listener on this laptop.
"""


def listen(pcm, rate):
    """Returns the words heard, or "" if Google couldn't be used or heard nothing."""
    import speech_recognition as sr
    rec = sr.Recognizer()
    rec.operation_timeout = 7
    try:
        found = rec.recognize_google(sr.AudioData(pcm, rate, 2), language="en-IN", show_all=True)
    except sr.UnknownValueError:
        return ""
    except Exception as e:
        print("  (google) problem:", f"{type(e).__name__} {e}"[:150])
        return ""
    options = found.get("alternative", []) if isinstance(found, dict) else []
    if not options:
        return ""
    print(f"  (google) confidence {float(options[0].get('confidence', 0)):.2f}")
    return options[0].get("transcript", "").strip()
