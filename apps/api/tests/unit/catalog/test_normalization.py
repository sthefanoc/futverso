import pytest

from futverso.modules.catalog.normalization import normalize_name


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Atlético-Fictício F.C.", "atletico ficticio f c"),
        ("  Clube   Atlético  Imaginário ", "clube atletico imaginario"),
        ("CA IMAGINÁRIO", "ca imaginario"),
        ("Estrela_Fictícia__FC", "estrela ficticia fc"),
        ("Estrela \uff11\uff19\uff10\uff11", "estrela 1901"),  # full-width digits fold to ASCII
        ("Straße", "strasse"),  # casefold, not lower
        ("ﬁctício", "ficticio"),  # compatibility ligature
    ],
)
def test_normalize_name(raw: str, expected: str) -> None:
    assert normalize_name(raw) == expected


@pytest.mark.parametrize("raw", ["", "   ", "--.--", "\u0301"])
def test_normalize_name_rejects_names_without_letters_or_digits(raw: str) -> None:
    with pytest.raises(ValueError, match="no letters or digits"):
        normalize_name(raw)
