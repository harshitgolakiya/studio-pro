"""Whole-word pronunciation substitutions for rendered narration."""
import re


def parse_pronunciations(text: str) -> dict[str, str]:
    rules = {}
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        term, separator, spoken = (part.strip() for part in line.partition("=>"))
        if not separator or not term or not spoken or "=>" in spoken:
            raise ValueError(f"Line {line_number} needs a term and its spoken form, separated by =>.")
        if term in rules:
            raise ValueError(f"Line {line_number} repeats a term. Keep one pronunciation per term.")
        rules[term] = spoken
    return rules


def load_pronunciations(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {
        term: spoken for term, spoken in value.items()
        if isinstance(term, str) and isinstance(spoken, str) and term.strip() and spoken.strip()
        and len(term.splitlines()) == 1 and len(spoken.splitlines()) == 1
        and "=>" not in term and "=>" not in spoken
    }


def apply_pronunciations(text: str, rules: dict[str, str]) -> str:
    if not rules:
        return text
    terms = "|".join(re.escape(term) for term in sorted(rules, key=len, reverse=True))
    return re.sub(rf"(?<!\w)(?:{terms})(?!\w)", lambda match: rules[match[0]], text)
