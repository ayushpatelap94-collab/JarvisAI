"""Config-driven parser for numbered search and disambiguation selections."""

import re

from .config_loader import get_numbered_selection_config


def parse_numbered_selection(text):
    config = get_numbered_selection_config()
    normalized = re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()
    if not normalized:
        return None

    prefixes = sorted(
        (str(value).strip().lower() for value in config["prefixes"] if str(value).strip()),
        key=len,
        reverse=True,
    )
    prefix = ""
    remainder = normalized
    for candidate in prefixes:
        if normalized == candidate:
            return None
        if normalized.startswith(candidate + " "):
            prefix = candidate
            remainder = normalized[len(candidate):].strip()
            break
    if not prefix and not config.get("allow_bare_selection", False):
        return None

    tokens = remainder.split()
    if not tokens:
        return None

    result_labels = sorted(
        (str(value).strip().lower() for value in config["result_labels"] if str(value).strip()),
        key=len,
        reverse=True,
    )
    qualifier_words = {
        str(value).strip().lower()
        for value in config["qualifier_words"]
        if str(value).strip()
    }
    ordinal_words = {
        str(word).strip().lower(): int(number)
        for word, number in config["ordinal_words"].items()
    }
    suffixes = {
        str(number): str(suffix).strip().lower()
        for number, suffix in config["numeric_ordinal_suffixes"].items()
    }

    explicit_result = False
    first = tokens[0]
    for label in result_labels:
        if first.startswith(label) and len(first) > len(label):
            first = first[len(label):]
            explicit_result = True
            break
        if first == label:
            explicit_result = True
            tokens = tokens[1:]
            first = tokens[0] if tokens else ""
            break

    if first in qualifier_words:
        tokens = tokens[1:]
        first = tokens[0] if tokens else ""
    if not first:
        return None

    if first in ordinal_words:
        number = ordinal_words[first]
    elif first.isdigit():
        number = int(first)
    else:
        ordinal = re.fullmatch(r"(\d+)([a-z]+)", first)
        if not ordinal or suffixes.get(ordinal.group(1)) != ordinal.group(2):
            return None
        number = int(ordinal.group(1))

    if number < 1:
        return None
    return {
        "index": number,
        "prefix": prefix,
        "explicit_result": explicit_result,
    }
