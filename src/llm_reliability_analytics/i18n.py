"""Minimal locale resolution and localization helpers for backend responses."""

from __future__ import annotations

from collections.abc import Mapping

SUPPORTED_LOCALES: tuple[str, ...] = ("en", "ru")
DEFAULT_LOCALE: str = "en"


def normalize_locale(locale: str | None) -> str:
    """Normalize a locale string to a supported language code, defaulting to English."""
    if not locale:
        return DEFAULT_LOCALE
    normalized = locale.strip().lower()
    if normalized.startswith("ru"):
        return "ru"
    if normalized.startswith("en"):
        return "en"
    return DEFAULT_LOCALE


def resolve_locale(accept_language: str | None = None, lang: str | None = None) -> str:
    """Resolve the active locale from an explicit `lang` parameter or `Accept-Language` header."""
    if lang:
        normalized = lang.strip().lower()
        if normalized.startswith("ru"):
            return "ru"
        if normalized.startswith("en"):
            return "en"

    if not accept_language:
        return DEFAULT_LOCALE

    best_locale: str | None = None
    best_rank: tuple[float, int] = (-1.0, 0)

    for index, raw_entry in enumerate(accept_language.split(",")):
        entry = raw_entry.strip()
        if not entry:
            continue
        parts = [part.strip() for part in entry.split(";")]
        tag = parts[0].lower()
        primary = tag.split("-")[0].split("_")[0]
        if primary not in SUPPORTED_LOCALES:
            continue

        quality = 1.0
        valid_quality = True
        for param in parts[1:]:
            if param.lower().startswith("q="):
                try:
                    quality = float(param[2:].strip())
                except ValueError:
                    valid_quality = False
                break

        if not valid_quality or quality <= 0.0:
            continue

        rank = (min(quality, 1.0), -index)
        if rank > best_rank:
            best_rank = rank
            best_locale = primary

    return best_locale or DEFAULT_LOCALE


def localize(messages: Mapping[str, str], locale: str = DEFAULT_LOCALE) -> str:
    """Return the localized string for `locale`, falling back to `DEFAULT_LOCALE`."""
    resolved = normalize_locale(locale)
    return messages.get(resolved) or messages[DEFAULT_LOCALE]
