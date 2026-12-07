import random
import math

import pytest

from src.documents.schemas import RetrievedDocumentPassage
from src.teaching.arithmetic import evaluate_arithmetic
from src.teaching.math_generator import (
    SUPPORTED_SKILLS,
    UnsupportedMathSourceError,
    detect_math_skill,
    generate_math_questions,
)


def passage(text):
    return RetrievedDocumentPassage(
        document_id="a" * 32,
        document_name="Matiks_Notes.pdf",
        page_number=2,
        chunk_id=f"{'a' * 32}:000001",
        chunk_order=1,
        text=text,
        relevance_score=0.8,
    )


@pytest.mark.parametrize(
    ("skill", "topic", "source"),
    [
        ("addition", "addition practice", "Addition combines quantities using a plus sign."),
        ("subtraction", "subtraction practice", "Subtraction finds the difference between values."),
        ("multiplication", "multiplication practice", "Multiplication finds the product of equal groups."),
        ("division", "division practice", "Division finds the quotient by sharing equally."),
        ("hcf", "HCF practice", "The HCF is the greatest common factor."),
        ("lcm", "LCM practice", "The LCM is the least common multiple."),
        ("squares", "square numbers practice", "A square is a number multiplied by itself."),
        ("prime_factorization", "prime factorization practice", "Prime factorization expresses a number as prime factors."),
    ],
)
def test_supported_math_generation_has_verified_unique_options(skill, topic, source):
    assert skill in SUPPORTED_SKILLS
    assert detect_math_skill(topic) == skill
    generated = generate_math_questions(
        topic=topic,
        passages=[passage(source)],
        count=3,
        rng=random.Random(42),
    )
    assert len(generated) == 3
    for item in generated:
        question = item.question
        assert question.answer_verified is True
        assert len(question.options) == 4
        assert len(set(question.options)) == 4
        assert str(item.expected) == question.answer
        assert question.answer in question.options
        if question.arithmetic_expression:
            assert evaluate_arithmetic(question.arithmetic_expression) == int(question.answer)
        if skill == "hcf":
            assert item.expected == math.gcd(*item.operands)
        elif skill == "lcm":
            assert item.expected == math.lcm(*item.operands)
        elif skill == "squares":
            assert item.expected == item.operands[0] ** 2
        elif skill == "prime_factorization":
            prime_factors = [int(value) for value in question.answer.split(" × ")]
            assert math.prod(prime_factors) == item.operands[0]
            assert all(all(value % divisor for divisor in range(2, math.isqrt(value) + 1)) for value in prime_factors)


def test_recognized_math_without_supporting_source_is_rejected():
    with pytest.raises(UnsupportedMathSourceError):
        generate_math_questions(
            topic="practice multiplication",
            passages=[passage("This page describes neural networks and their activation functions.")],
            count=2,
            rng=random.Random(1),
        )


def test_multiplication_fallback_supports_extracted_pdf_glyph_and_requested_factor():
    source = passage("16\ufffd15 Answer: 240. 16\ufffd(10+5)=160+80.")
    generated = generate_math_questions(
        topic="Create practice about multiplying by 15 using 16 times 15.",
        passages=[source],
        count=3,
        rng=random.Random(5),
    )

    assert generated is not None
    assert len(generated) == 3
    assert all(item.skill == "multiplication" and item.operands[1] == 15 for item in generated)
    assert all(item.question.answer_verified for item in generated)
    assert all(item.question.citations == [source.chunk_id] for item in generated)


def test_conceptual_prompt_uses_llm_path_instead_of_numeric_generator():
    assert detect_math_skill("What method does the selected passage explain?") is None


def test_math_generator_supports_up_to_ten_questions_and_appropriate_types():
    source = passage("Multiplication finds the product of equal groups. Prime factorization breaks numbers down.")
    mult = generate_math_questions(
        topic="multiplication practice",
        passages=[source],
        count=10,
        rng=random.Random(7),
    )
    assert len(mult) == 10
    assert all(item.question.question_type == "calculation" for item in mult)
    assert all(item.question.answer_verified for item in mult)

    prime = generate_math_questions(
        topic="prime factorization practice",
        passages=[source],
        count=3,
        rng=random.Random(7),
    )
    assert all(item.question.question_type == "multiple_choice" for item in prime)
