import random

import pytest
from hypothesis import given
from hypothesis import strategies as st

from core.nif import (
    CONSUMIDOR_FINAL,
    NifEntityType,
    check_digit,
    generate_nif,
    has_valid_checksum,
    is_valid_nif,
    nif_entity_type,
    normalize_nif,
)
from tests.strategies import valid_nifs


@pytest.mark.parametrize(
    "nif",
    ["123456789", "500000000", CONSUMIDOR_FINAL, "PT 123 456 789", " 123456789 "],
)
def test_known_valid(nif: str) -> None:
    assert is_valid_nif(nif)


@pytest.mark.parametrize(
    "nif",
    ["123456780", "12345678", "1234567890", "abcdefghi", "", "400000003"],
)
def test_known_invalid(nif: str) -> None:
    assert not is_valid_nif(nif)


def test_unknown_prefix_rejected_only_when_checking_prefix() -> None:
    nif = "4" + "0000000"
    nif += str(check_digit(nif))
    assert has_valid_checksum(nif)
    assert not is_valid_nif(nif)
    assert is_valid_nif(nif, check_prefix=False)


@pytest.mark.parametrize(
    ("nif", "expected"),
    [
        ("123456789", NifEntityType.INDIVIDUAL),
        ("500000000", NifEntityType.COMPANY),
        ("600000000", NifEntityType.PUBLIC_ENTITY),
        ("450000000", NifEntityType.NON_RESIDENT_INDIVIDUAL),
        ("980000000", NifEntityType.NON_RESIDENT_NO_ESTABLISHMENT),
        (CONSUMIDOR_FINAL, NifEntityType.CIVIL_SOCIETY),
        ("400000000", None),
    ],
)
def test_entity_type(nif: str, expected: NifEntityType | None) -> None:
    assert nif_entity_type(nif) == expected


def test_normalize() -> None:
    assert normalize_nif("pt 123.456.789") == "123456789"


def test_check_digit_rejects_bad_body() -> None:
    with pytest.raises(ValueError, match="8 digits"):
        check_digit("1234")


@given(valid_nifs())
def test_generated_nifs_are_valid(nif: str) -> None:
    assert is_valid_nif(nif)


@given(st.text(alphabet="0123456789", min_size=8, max_size=8))
def test_validity_is_exactly_the_check_digit(body: str) -> None:
    for last in range(10):
        nif = body + str(last)
        assert has_valid_checksum(nif) == (last == check_digit(body))


@given(valid_nifs(), st.integers(0, 7), st.integers(1, 9))
def test_single_substitution_detected_unless_remainders_collide(
    nif: str, position: int, delta: int
) -> None:
    digits = list(nif)
    digits[position] = str((int(digits[position]) + delta) % 10)
    mutated = "".join(digits)
    weights = (9, 8, 7, 6, 5, 4, 3, 2)
    old_r = sum(int(d) * w for d, w in zip(nif[:8], weights, strict=True)) % 11
    new_r = sum(int(d) * w for d, w in zip(mutated[:8], weights, strict=True)) % 11
    collide = old_r in (0, 1) and new_r in (0, 1)
    assert has_valid_checksum(mutated) == collide


@pytest.mark.parametrize("prefix", ["1", "5", "45", "98"])
def test_generate_nif(prefix: str) -> None:
    rng = random.Random(1)
    for _ in range(50):
        nif = generate_nif(prefix, rng)
        assert nif.startswith(prefix)
        assert is_valid_nif(nif)


def test_generate_nif_rejects_bad_prefix() -> None:
    with pytest.raises(ValueError, match="invalid prefix"):
        generate_nif("x")
