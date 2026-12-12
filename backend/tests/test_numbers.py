import random
from fractions import Fraction

import pytest

from app.lang import registry
from app.lang.numbers import format_inr, parse_numbers, speak_amount, to_words

CASES = [
    ("सौ रुपये", 100), ("నూరు రూపాయలు", 100), ("ನೂರು ರೂಪಾಯಿ", 100), ("நூறு ரூபாய்", 100),
    ("One hundred rupees", 100), ("একশো টাকা", 100), ("સો રૂપિયા", 100), ("നൂറ് രൂപ", 100),
    ("शंभर रुपये", 100), ("ଶହେ ଟଙ୍କା", 100), ("ਸੌ ਰੁਪਏ", 100),
    ("डेढ़ हज़ार", 1500), ("साढ़े तीन सौ", 350), ("सवा सौ", 125), ("ढाई हज़ार", 2500),
    ("दो लाख पचास हज़ार", 250000), ("₹1,500", 1500), ("Rs. 2500", 2500), ("२५०० रुपये", 2500),
    ("ಎರಡು ಸಾವಿರದ ಐನೂರು", 2500), ("రెండు వేల ఐదు వందలు", 2500), ("இரண்டாயிரத்து ஐந்நூறு", 2500),
    ("ആയിരത്തി അഞ്ഞൂറ്", 1500), ("दोनशे पन्नास", 250), ("one hundred and fifty", 150),
    ("দেড় হাজার", 1500), ("ਡੇਢ ਹਜ਼ਾਰ", 1500), ("દોઢ હજાર", 1500), ("दीड हजार", 1500),
    ("Rekha ne sau rupaye", 100), ("do hazar", 2000),
]


@pytest.mark.parametrize("text,value", CASES)
def test_parse_canonical(text, value):
    nums = parse_numbers(text)
    assert len(nums) == 1, nums
    assert nums[0].value == Fraction(value)


def test_reduplication_is_each_not_multiplication():
    nums = parse_numbers("बाकी सबने सौ-सौ जमा किए, गीता ने पचास")
    assert [(n.value, n.each) for n in nums] == [(100, True), (50, False)]


def test_ordinary_words_are_not_numbers():
    assert parse_numbers("नौकरी") == []
    assert parse_numbers("सौदा") == []


@pytest.mark.parametrize("locale", registry.LOCALES)
def test_round_trip_all_languages(locale):
    rnd = random.Random(locale)
    for n in list(range(0, 1001)) + [rnd.randint(1000, 9_999_999) for _ in range(400)]:
        words = to_words(n, locale)
        got = parse_numbers(words)
        assert len(got) == 1 and got[0].value == n, (n, words, got)


def test_indian_grouping():
    assert format_inr(15000000) == "₹1,50,000"
    assert format_inr(10000) == "₹100"
    assert format_inr(150) == "₹1.50"


@pytest.mark.parametrize("locale", registry.LOCALES)
def test_speak_amount_has_no_digits(locale):
    s = speak_amount(1234500, locale)
    assert not any(c.isdigit() for c in s), s
