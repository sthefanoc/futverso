"""Name normalization for alias matching (``club_alias.normalized_name``)."""

import re
import unicodedata

_NON_ALPHANUMERIC = re.compile(r"[\W_]+")


def normalize_name(text: str) -> str:
    """Return the matching key for a club name or alias.

    NFKD decomposition, combining marks (category ``Mn``) removed, ``casefold``, every run
    of non-alphanumeric characters collapsed to one space, then stripped. NFKD also folds
    compatibility forms such as full-width digits to ASCII.

    The result is only a lookup key: it is never an identifier and never unique.

    Raises:
        ValueError: if nothing alphanumeric is left.
    """
    decomposed = unicodedata.normalize("NFKD", text)
    without_marks = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    normalized = _NON_ALPHANUMERIC.sub(" ", without_marks.casefold()).strip()
    if not normalized:
        msg = "The name has no letters or digits."
        raise ValueError(msg)
    return normalized
