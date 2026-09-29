"""Conservative, deterministic redaction of explicit private identifiers.

This is a local safety layer, not a claim that arbitrary names or spoken numbers
can be recognized without context. Findings contain offsets and categories only;
the actual private values must not be written into exported reports.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any


REPLACEMENT = "[СКРЫТО]"


@dataclass(frozen=True)
class Finding:
    start: int
    end: int
    kind: str
    confidence: float


EMAIL = re.compile(r"(?<![\w@])(?:[\w.!#$%&'*+/=?^`{|}~-]+)@(?:[\w-]+\.)+[\w-]{2,63}(?![\w@])", re.UNICODE)
SPOKEN_EMAIL = re.compile(r"\b[\w.-]+\s+(?:собака|at)\s+[\w.-]+\s+(?:точка|dot)\s+[a-zа-яё]{2,12}\b", re.IGNORECASE)
NUMBER = re.compile(r"(?<![\w])\+?\d(?:[\d ()\-–]*\d)?(?![\w])")
IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b", re.IGNORECASE)
SECRET = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|Bearer\s+[A-Za-z0-9._~+/-]{16,}=*)\b", re.IGNORECASE)
SECRET_FIELD = re.compile(r"\b(?:access[_ -]?token|api[_ -]?key|client[_ -]?secret|password|пароль|токен)\s*[:=]\s*[\"']?([^\s\"'&,;<>]{3,})", re.IGNORECASE)
LABELLED = re.compile(
    r"\b(?:Ф\.?\s*И\.?\s*О\.?|full\s+name|cardholder|имя\s+владельца|получатель|владелец\s+сч[её]та|"
    r"адрес\s+проживания|домашний\s+адрес|home\s+address|passport|паспорт|СНИЛС|ИНН)\s*[:=]\s*([^\n;<>]{3,100})",
    re.IGNORECASE,
)


def luhn(digits: str) -> bool:
    if not 13 <= len(digits) <= 19 or len(set(digits)) == 1:
        return False
    total = 0
    parity = len(digits) % 2
    for index, char in enumerate(digits):
        value = int(char)
        if index % 2 == parity:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def iban_valid(text: str) -> bool:
    value = re.sub(r"\s", "", text).upper()
    if not 15 <= len(value) <= 34:
        return False
    rearranged = value[4:] + value[:4]
    digits = "".join(str(ord(c)-55) if c.isalpha() else c for c in rearranged)
    return digits.isdecimal() and int(digits) % 97 == 1


def find_private(text: str) -> list[Finding]:
    findings = []
    for pattern, kind, confidence in ((EMAIL, "email", .99), (SPOKEN_EMAIL, "spoken_email", .85),
                                      (SECRET, "secret", .99)):
        findings.extend(Finding(m.start(), m.end(), kind, confidence) for m in pattern.finditer(text))
    for pattern, kind in ((SECRET_FIELD, "secret"), (LABELLED, "labelled_personal_field")):
        findings.extend(Finding(m.start(1), m.end(1), kind, .96) for m in pattern.finditer(text))
    for match in IBAN.finditer(text):
        if iban_valid(match.group()):
            findings.append(Finding(match.start(), match.end(), "bank_account", .99))
    for match in NUMBER.finditer(text):
        token = match.group()
        digits = re.sub(r"\D", "", token)
        if luhn(digits):
            kind, confidence = "payment_card", .99
        elif len(digits) == 20:
            kind, confidence = "bank_account", .95
        elif 10 <= len(digits) <= 15:
            # Even an unformatted identifier is masked conservatively. Short
            # prices, years, frame numbers and timestamps are not matched.
            kind, confidence = "phone_or_identifier", .94 if token.startswith("+") else .8
        elif 16 <= len(digits) <= 19:
            kind, confidence = "long_identifier", .7
        else:
            continue
        findings.append(Finding(match.start(), match.end(), kind, confidence))
    return sorted(findings, key=lambda item: (item.start, -item.end))


def redact(text: str) -> str:
    findings = find_private(text)
    if not findings:
        return text
    intervals = []
    for item in findings:
        if intervals and item.start <= intervals[-1][1]:
            intervals[-1][1] = max(intervals[-1][1], item.end)
        else:
            intervals.append([item.start, item.end])
    for start, end in reversed(intervals):
        text = text[:start] + REPLACEMENT + text[end:]
    return text


def redact_tree(value: Any) -> Any:
    """Redact human-readable strings without rewriting coordinates or hashes."""
    if isinstance(value, str):
        if re.fullmatch(r"(?:sha256:)?[a-f0-9]{40,128}", value):
            return value
        return redact(value)
    if isinstance(value, dict):
        output = {}
        for key, item in value.items():
            safe_key = redact(key) if isinstance(key, str) else key
            if safe_key in output:
                safe_key = f"{safe_key}-{len(output)}"
            private_key = isinstance(key, str) and re.fullmatch(r"(?:access[_-]?token|api[_-]?key|client[_-]?secret|password|authorization|secret|token)", key, re.IGNORECASE)
            output[safe_key] = REPLACEMENT if private_key and item else redact_tree(item)
        return output
    if isinstance(value, (list, tuple)):
        return [redact_tree(item) for item in value]
    return value


def summary(text: str) -> dict:
    counts = {}
    for item in find_private(text):
        counts[item.kind] = counts.get(item.kind, 0) + 1
    return {"categories": counts, "detected": bool(counts)}
