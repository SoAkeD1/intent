"""Detector tests. Valid IDs are *generated* with the real algorithms, not copied."""
import random

from intent_engine import pii


def make_aadhaar(rng):
    body = str(rng.randint(2, 9)) + "".join(str(rng.randint(0, 9)) for _ in range(10))
    return body + pii.verhoeff_check_digit(body)


def make_card(rng, prefix="4", length=16):
    body = prefix + "".join(str(rng.randint(0, 9)) for _ in range(length - len(prefix) - 1))
    for d in "0123456789":
        if pii.luhn_valid(body + d):
            return body + d


def test_verhoeff_generated_numbers_validate():
    rng = random.Random(7)
    for _ in range(200):
        a = make_aadhaar(rng)
        assert pii.verhoeff_valid(a)
        wrong = a[:-1] + str((int(a[-1]) + 1) % 10)
        assert not pii.verhoeff_valid(wrong)       # single-digit error is caught


def test_aadhaar_masked_only_when_checksum_valid():
    rng = random.Random(1)
    good = make_aadhaar(rng)
    bad = good[:-1] + str((int(good[-1]) + 3) % 10)
    spaced = f"{good[:4]} {good[4:8]} {good[8:]}"
    masked, vault, f = pii.mask(f"Aadhaar {spaced} and ref {bad}", use_ner=False)
    kinds = [x.kind for x in f]
    assert kinds.count("AADHAAR") == 1
    assert bad in masked and spaced not in masked


def test_cards_use_luhn():
    rng = random.Random(3)
    card = make_card(rng)
    not_card = card[:-1] + str((int(card[-1]) + 1) % 10)
    _, _, f = pii.mask(f"card {card} order {not_card}", use_ner=False)
    assert [x.value for x in f if x.kind == "CARD"] == [card]


def test_pan_holder_type_checked():
    _, _, f = pii.mask("PAN ABCPE1234F and code ABCQE1234F", use_ner=False)
    pans = [x.value for x in f if x.kind == "PAN"]
    assert pans == ["ABCPE1234F"]                    # Q is not a valid holder type


def test_email_upi_phone_ifsc_secret():
    text = ("mail ravi.k@example.co.in, pay ravi@okaxis, call +91 98765 43210, "
            "IFSC HDFC0001234, key sk-abc123DEF456ghi789JKL012mno")
    _, _, f = pii.mask(text, use_ner=False)
    kinds = {x.kind for x in f}
    assert {"EMAIL", "UPI", "PHONE", "IFSC", "SECRET"} <= kinds


def test_mask_restore_round_trip_and_reuse():
    text = "Send PAN ABCPE1234F to ravi@okaxis. Again: ABCPE1234F"
    masked, vault, _ = pii.mask(text, use_ner=False)
    assert "ABCPE1234F" not in masked
    assert masked.count("<PAN_1>") == 2              # same value -> same placeholder
    assert vault.restore(masked) == text
    assert pii.Vault.from_dict(vault.to_dict()).restore(masked) == text


def test_entropy_secret_but_not_words():
    _, _, f = pii.mask("token Zx9QmT4rL2vB8nK1wP6sD3fG7hJ0 and supercalifragilisticexpialidocious", use_ner=False)
    secrets = [x.value for x in f if x.kind == "SECRET"]
    assert secrets == ["Zx9QmT4rL2vB8nK1wP6sD3fG7hJ0"]
