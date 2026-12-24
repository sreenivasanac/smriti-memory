"""Secret rules (blocked) and contact-detail rules (tagged sensitive).

High-precision patterns only. The key formats are adapted from gitleaks (https://github.com/gitleaks/gitleaks,
MIT License, Copyright (c) 2019 Zachary Rice). Results carry a rule name and a line, never the value.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

_START = r"(?<![A-Za-z0-9])"  # keeps "task-..." from matching "sk-..."
_SECRET_RULES = [
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z ]+-----|\Z)", re.S)),
    ("sk-key", re.compile(_START + r"sk-(?:(?:ant|proj|svcacct|admin|or)-[\w-]{16,}|[A-Za-z0-9]{20,})")),
    ("xai-key", re.compile(_START + r"xai-[A-Za-z0-9]{20,}")),
    ("github-token", re.compile(_START + r"(?:gh[pousr]_[A-Za-z0-9_]{30,}|github_pat_[A-Za-z0-9_]{30,})")),
    ("gitlab-token", re.compile(_START + r"glpat-[\w-]{20,}")),
    ("aws-key", re.compile(_START + r"(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])")),
    ("google-key", re.compile(_START + r"AIza[\w-]{35}")),
    ("slack-token", re.compile(_START + r"(?:xox[abeoprs]|xapp)-[\w-]{10,}")),
    ("stripe-key", re.compile(_START + r"[rs]k_(?:live|test)_[A-Za-z0-9]{16,}")),
    ("huggingface-token", re.compile(_START + r"hf_[A-Za-z0-9]{30,}")),
    ("npm-token", re.compile(_START + r"npm_[A-Za-z0-9]{36}")),
    ("jwt", re.compile(_START + r"eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]*")),
    (
        "assigned-secret",
        re.compile(
            r"(?<![A-Za-z])(?:password|passwd|pwd|passphrase|passcode|secret|token|(?:api|access|secret)[ _-]?key)"
            r"[\"'`*]{0,3}[ \t]*[:=][ \t]*(?=\S*[0-9])\S{8,}",
            re.I,
        ),
    ),
]

_DIGIT_GROUPS = re.compile(r"(?<![0-9])[0-9]+(?:[ -][0-9]+)*")
# Issuer prefixes with the lengths each uses. The prefix check is what spares 19-digit X post ids.
_CARDS = [
    (re.compile(r"4"), (13, 16, 19)),  # Visa
    (re.compile(r"5[1-5]|222[1-9]|22[3-9]|2[3-6]|27[01]|2720"), (16,)),  # Mastercard
    (re.compile(r"3[47]"), (15,)),  # American Express
    (re.compile(r"6011|65|64[4-9]"), (16, 19)),  # Discover
    (re.compile(r"30[0-5]|3[68]"), (14,)),  # Diners Club
    (re.compile(r"352[89]|35[3-8]"), (16,)),  # JCB
    (re.compile(r"62"), (16, 17, 18, 19)),  # UnionPay
]
_MAX_CARD_DIGITS = 19
# Up to this length a number written as "+..." is read as a phone. Real ones that start like a card are this short; the
# 14 to 19 digit cards stay blocked with a "+" too.
_MAX_PHONE_DIGITS = 13

# International phone: "+", then 8 to 15 digits with usual separators.
_INTERNATIONAL_PHONE = re.compile(r"(?<![\w+])\+[1-9](?:[ ().-]{0,2}[0-9]){7,14}(?![0-9])")
_CONTACT_RULES = [
    # Email. "git@host" is an SSH remote, not a person.
    re.compile(r"(?<![\w.+-])(?!git@)[\w.+-]{1,64}@(?:[\w-]{1,63}\.){1,8}[A-Za-z]{2,}"),
    _INTERNATIONAL_PHONE,
    # North American phone, with one separator used throughout and an optional leading 1.
    re.compile(r"(?<![\w.,-])(?:1[ .-]?)?(?:\([0-9]{3}\)[ -]?[0-9]{3}[ .-]|[0-9]{3}([ .-])[0-9]{3}\1)[0-9]{4}(?![\w-])"),
    # US Social Security number.
    re.compile(r"(?<![\w.-])(?!000|666|9)[0-9]{3}-[0-9]{2}-[0-9]{4}(?![\w-])"),
]


@dataclass(frozen=True)
class Secret:
    rule: str
    line: int  # counted from 1


def _luhn_valid(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def _is_card(digits: str) -> bool:
    return any(len(digits) in lengths and prefix.match(digits) for prefix, lengths in _CARDS) and _luhn_valid(digits)


def _card_spans(text: str) -> Iterator[tuple[int, int]]:
    """Try every digit group as the start, so "order 12 4111 1111 ..." is still caught."""
    # Only what the phone rule matches is spared, so what is not removed here is tagged sensitive there.
    phones = {match.start() + 1 for match in _INTERNATIONAL_PHONE.finditer(text)}
    for run in _DIGIT_GROUPS.finditer(text):
        groups = [(m.start() + run.start(), m.end() + run.start()) for m in re.finditer(r"[0-9]+", run[0])]
        for first, (start, _) in enumerate(groups):
            digits = ""
            for group_start, end in groups[first : first + _MAX_CARD_DIGITS]:
                digits += text[group_start:end]
                if len(digits) > _MAX_CARD_DIGITS:
                    break
                if start in phones and len(digits) <= _MAX_PHONE_DIGITS:
                    continue
                if _is_card(digits):
                    yield start, end


def _spans(text: str) -> list[tuple[int, int, str]]:
    """Every secret as (start, end, rule), in order, with overlaps merged into the first one's rule."""
    found = [(m.start(), m.end(), rule) for rule, pattern in _SECRET_RULES for m in pattern.finditer(text)]
    found += [(start, end, "card-number") for start, end in _card_spans(text)]
    merged: list[tuple[int, int, str]] = []
    for start, end, rule in sorted(found, key=lambda span: (span[0], -span[1])):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]), merged[-1][2])
        else:
            merged.append((start, end, rule))
    return merged


def find_secrets(text: str) -> list[Secret]:
    return [Secret(rule, text.count("\n", 0, start) + 1) for start, _, rule in _spans(text)]


def redact(text: str) -> str:
    """Replace each secret with a marker, one per line it covered, so line numbers still match the file."""
    out, done = [], 0
    for start, end, rule in _spans(text):
        marker = f"[secret removed: {rule}]"
        out += [text[done:start], "\n".join([marker] * (text.count("\n", start, end) + 1))]
        done = end
    return "".join([*out, text[done:]])


def has_contact_details(text: str) -> bool:
    return any(pattern.search(text) for pattern in _CONTACT_RULES)
