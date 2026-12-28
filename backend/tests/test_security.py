"""Хэширование паролей (FR-025): без БД и сети."""

from dozor.security import hash_password, verify_password


def test_hash_is_argon2id_and_not_plain():
    h = hash_password("secret-pass-1")
    assert h != "secret-pass-1"
    assert h.startswith("$argon2id$")


def test_verify_correct_and_wrong():
    h = hash_password("secret-pass-1")
    assert verify_password(h, "secret-pass-1")
    assert not verify_password(h, "other-pass-2")


def test_hashes_differ_for_same_password():
    assert hash_password("same-pass-1") != hash_password("same-pass-1")
