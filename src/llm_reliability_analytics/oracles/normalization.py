import unicodedata


def normalize_answer(value: str | None) -> str:
    """Lower-case text and keep only letters, marks and digits of any script, separated by single spaces."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFC", value).lower()
    return " ".join("".join(char if unicodedata.category(char)[0] in "LMN" else " " for char in text).split())
