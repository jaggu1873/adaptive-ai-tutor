"""Deterministic, source-gated numerical question generation."""

from __future__ import annotations

from dataclasses import dataclass
import math
import random
import re

from src.documents.schemas import RetrievedDocumentPassage
from src.teaching.schemas import TeachingPracticeQuestion


SUPPORTED_SKILLS = (
    "addition",
    "subtraction",
    "multiplication",
    "division",
    "hcf",
    "lcm",
    "squares",
    "prime_factorization",
)


class UnsupportedMathSourceError(ValueError):
    """The selected source does not teach the requested numerical skill."""


@dataclass(frozen=True)
class MathQuestion:
    question: TeachingPracticeQuestion
    skill: str
    operands: tuple[int, ...]
    expected: int | str


_SKILL_PATTERNS = (
    ("prime_factorization", r"\bprime\s+factor(?:s|ization|isation)?\b|\bfactoriz(?:e|ation)\b"),
    ("hcf", r"\b(?:hcf|gcd|greatest\s+common\s+divisor|highest\s+common\s+factor)\b"),
    ("lcm", r"\b(?:lcm|least\s+common\s+multiple)\b"),
    ("squares", r"\b(?:square|squared|perfect\s+squares?)\b"),
    ("addition", r"\b(?:addition|add|sum|plus)\b|\+"),
    ("subtraction", r"\b(?:subtraction|subtract|difference|minus)\b|(?<!\w)-(?!\w)"),
    ("multiplication", r"\b(?:multiplication|multiply|multiplying|multiplied|times|product)\b|[\u00d7*\ufffd]"),
    ("division", r"\b(?:division|divide|divided|quotient)\b|[÷/]"),
)

_SOURCE_SUPPORT = {
    "addition": r"\b(?:add(?:ition|ed)?|sum|plus)\b|\+",
    "subtraction": r"\b(?:subtract(?:ion|ed)?|difference|minus)\b|[-−]",
    "multiplication": r"\b(?:multiplication|multiplying|multiplied|times|product)\b|[\u00d7*\ufffd]",
    "division": r"\b(?:divis(?:ion|e|ed)|quotient)\b|[÷/]",
    "hcf": r"\b(?:hcf|gcd|greatest\s+common\s+divisor|highest\s+common\s+factor)\b",
    "lcm": r"\b(?:lcm|least\s+common\s+multiple)\b",
    "squares": r"\b(?:square|squared|perfect\s+squares?)\b|²|\^2",
    "prime_factorization": r"\bprime\s+factor(?:s|ization|isation)?\b|\bfactoriz(?:e|ation)\b",
}


def detect_math_skill(topic: str) -> str | None:
    normalized = topic.casefold()
    for skill, pattern in _SKILL_PATTERNS:
        if re.search(pattern, normalized, re.IGNORECASE):
            return skill
    return None


def source_supports_skill(skill: str, passages: list[RetrievedDocumentPassage]) -> bool:
    pattern = _SOURCE_SUPPORT.get(skill)
    return bool(pattern and any(re.search(pattern, passage.text, re.IGNORECASE) for passage in passages))


def generate_math_questions(
    *,
    topic: str,
    passages: list[RetrievedDocumentPassage],
    count: int,
    rng: random.Random | None = None,
) -> list[MathQuestion] | None:
    """Generate and calculate questions locally when a source teaches the skill.

    ``None`` means the topic is conceptual and should use the grounded LLM path.
    A recognized but unsupported numerical skill raises instead of falling back
    to an unrelated question.
    """
    skill = detect_math_skill(topic)
    if skill is None:
        return None
    supporting = next(
        (passage for passage in passages if re.search(_SOURCE_SUPPORT[skill], passage.text, re.IGNORECASE)),
        None,
    )
    if supporting is None:
        raise UnsupportedMathSourceError(
            f"The selected source does not teach the requested {skill.replace('_', ' ')} skill."
        )
    if not 1 <= count <= 10:
        raise ValueError("Question count must be from 1 to 10.")

    randomizer = rng or random.SystemRandom()
    questions: list[MathQuestion] = []
    for _ in range(count):
        stem, operands, expected, options, expression, explanation, labels = _make_item(
            skill,
            topic,
            randomizer,
        )
        answer = str(expected)
        question_type = (
            "multiple_choice"
            if skill == "prime_factorization"
            else "calculation"
            if expression
            else "numeric"
        )
        question = TeachingPracticeQuestion(
            question=stem,
            arithmetic_expression=expression,
            answer=answer,
            explanation=explanation,
            citations=[supporting.chunk_id],
            question_type=question_type,
            options=options,
            answer_verified=True,
            misconception_options=labels,
        )
        questions.append(MathQuestion(question, skill, operands, expected))
    return questions


def _make_item(skill: str, topic: str, rng: random.Random):
    if skill == "addition":
        a, b = rng.randint(12, 80), rng.randint(11, 65)
        expected = a + b
        distractors = [(a - b, "subtracted_instead_of_added"), (a * b, "multiplied_instead_of_added"), (a + b + 10, "place_value_error")]
        stem, expression, explanation = f"What is {a} plus {b}?", f"{a} + {b}", f"Add the two values: {a} + {b} = {expected}."
    elif skill == "subtraction":
        a, b = rng.randint(40, 100), rng.randint(5, 35)
        expected = a - b
        distractors = [(a + b, "added_instead_of_subtracted"), (b - a, "reversed_subtraction"), (a - b - 10, "place_value_error")]
        stem, expression, explanation = f"What is the difference between {a} and {b}, subtracting {b} from {a}?", f"{a} - {b}", f"Subtract the second value from the first: {a} - {b} = {expected}."
    elif skill == "multiplication":
        a = rng.randint(12, 48)
        requested_factor = re.search(r"\b(?:by|times)\s+(\d+)\b", topic, re.IGNORECASE)
        b = (
            int(requested_factor.group(1))
            if requested_factor
            else 9
            if re.search(r"\bnine\b", topic, re.IGNORECASE)
            else rng.randint(3, 12)
        )
        expected = a * b
        distractors = [(a + b, "added_instead_of_multiplied"), (a * (b - 1), "one_group_missing"), (a * b + a, "extra_group_added")]
        stem, expression, explanation = f"Calculate {a} multiplied by {b}.", f"{a} * {b}", f"Multiply the number of groups by the value in each group: {a} × {b} = {expected}."
    elif skill == "division":
        divisor = rng.randint(3, 12)
        expected = rng.randint(4, 20)
        dividend = divisor * expected
        a, b = dividend, divisor
        distractors = [(a * b, "multiplied_instead_of_divided"), (b, "returned_divisor"), (expected + 1, "quotient_off_by_one")]
        stem, expression, explanation = f"How many groups of {b} are in {a}?", f"{a} / {b}", f"Divide the total by the group size: {a} ÷ {b} = {expected}."
    elif skill == "hcf":
        common = rng.randint(2, 12)
        a, b = common * rng.randint(2, 8), common * rng.randint(3, 10)
        expected = math.gcd(a, b)
        distractors = [(math.lcm(a, b), "found_lcm_instead_of_hcf"), (min(a, b), "chose_smaller_operand"), (abs(a - b), "subtracted_operands")]
        stem, expression = f"What is the HCF of {a} and {b}?", None
        explanation = f"The HCF is the greatest value that divides both numbers. The HCF of {a} and {b} is {expected}."
    elif skill == "lcm":
        a, b = rng.randint(3, 12), rng.randint(4, 14)
        expected = math.lcm(a, b)
        distractors = [(math.gcd(a, b), "found_hcf_instead_of_lcm"), (a * b + 1, "multiple_off_by_one"), (max(a, b), "chose_larger_operand")]
        stem, expression = f"What is the LCM of {a} and {b}?", None
        explanation = f"The LCM is the smallest positive value that both numbers divide into. The LCM of {a} and {b} is {expected}."
    elif skill == "squares":
        a = rng.randint(6, 30)
        expected = a * a
        b = a
        distractors = [(2 * a, "doubled_instead_of_squared"), (a + 2, "added_two"), (a * (a - 1), "used_neighboring_factor")]
        stem, expression = f"What is {a} squared?", f"{a} * {a}"
        explanation = f"Squaring means multiplying the number by itself: {a} × {a} = {expected}."
    else:
        factors = [rng.choice([2, 3, 5, 7]) for _ in range(3)]
        a = math.prod(factors)
        b = 0
        expected = " × ".join(str(value) for value in sorted(factors))
        unique_factors = sorted(set(factors))
        candidates = [
            (" × ".join(str(value) for value in unique_factors), "omitted_repeated_prime_factors"),
            (" × ".join(str(value) for value in sorted(factors)[:-1]), "omitted_a_prime_factor"),
            (f"{min(factors) * max(factors)} × {sorted(factors)[1]}", "left_a_composite_factor"),
        ]
        distractors = candidates
        stem, expression = f"Which list gives the complete prime factorization of {a}?", None
        explanation = f"Break the number into prime factors until every factor is prime: {a} = {expected}."

    choices: list[str] = [str(expected)]
    labels: dict[str, str] = {}
    for value, label in distractors:
        choice = str(value)
        if choice == str(expected) or choice in choices:
            continue
        choices.append(choice)
        labels[choice] = label
    fallback = 1
    while len(choices) < 4:
        choice = str(int(expected) + fallback) if isinstance(expected, int) else f"{expected} × {fallback + 1}"
        fallback += 1
        if choice not in choices:
            choices.append(choice)
            labels[choice] = "calculation_error"
    rng.shuffle(choices)
    if skill == "prime_factorization":
        operands = (a,)
    elif skill in {"squares"}:
        operands = (a,)
    else:
        operands = (a, b)
    return stem, operands, expected, choices, expression, explanation, labels
