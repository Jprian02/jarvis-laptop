"""What Jarvis calls you. Set in the window's Settings and kept in config.json on this laptop."""
NAME = ""


def comma() -> str:
    return f", {NAME}" if NAME else ""


def user() -> str:
    return NAME or "the user"
