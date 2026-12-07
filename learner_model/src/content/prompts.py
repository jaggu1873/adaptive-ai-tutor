"""Deterministic teaching blueprints (not LLM prompts)."""

from __future__ import annotations

from dataclasses import dataclass

from src.content.schemas import InterventionCategory, RecommendationContext


@dataclass(frozen=True)
class TeachingBlueprint:
    teaching_strategy: str
    explanation_style: str
    worked_example_style: str
    practice_style: str
    hint_style: str


_BLUEPRINTS = {
    "FOUNDATIONAL_SUPPORT": TeachingBlueprint(
        teaching_strategy=(
            "Simple explanation, basic terminology, one source-grounded worked example, "
            "and beginner-level practice."
        ),
        explanation_style="Use the source statement directly and explain it in plain language.",
        worked_example_style="Model a basic answer using one quoted source statement.",
        practice_style="Ask the learner to identify and restate one basic source idea.",
        hint_style="Point to a short phrase in the retrieved source.",
    ),
    "GUIDED_PRACTICE": TeachingBlueprint(
        teaching_strategy=(
            "Structured explanation, a step-by-step source-grounded example, "
            "guided practice, and an appropriate hint."
        ),
        explanation_style="Organize the retrieved source statements into a short sequence.",
        worked_example_style="Model finding source evidence, then relating it to the question.",
        practice_style="Ask for a stepwise answer supported by a retrieved passage.",
        hint_style="Suggest the next source-based reasoning step without giving a new fact.",
    ),
    "ADVANCED_PRACTICE": TeachingBlueprint(
        teaching_strategy=(
            "Deeper source analysis, a transfer/application task, an independent challenge, "
            "and minimal hints."
        ),
        explanation_style=(
            "Separate what the source states from interpretation or application beyond it."
        ),
        worked_example_style=(
            "Model how to cite a source idea and clearly label a new application as inference."
        ),
        practice_style="Ask for an independent application with source evidence and an inference label.",
        hint_style="Remind the learner to distinguish source evidence from their own inference.",
    ),
}


def teaching_blueprint(category: InterventionCategory) -> TeachingBlueprint:
    """Return the deterministic instructional structure for one policy band."""
    return _BLUEPRINTS[category]


def recommendation_guidance(recommendation: RecommendationContext) -> str:
    """Carry Role 3's structured action/activity/next step into teaching guidance."""
    return (
        f"Role 3 predicted mastery: {recommendation.mastery_percentage:.1f}% "
        f"(score {recommendation.mastery_score:.2f}). "
        f"Policy rationale: {recommendation.recommendation_reason} "
        f"Role 3 action: {recommendation.recommended_action} "
        f"Suggested activity: {recommendation.suggested_activity} "
        f"Next step: {recommendation.next_step}"
    )
