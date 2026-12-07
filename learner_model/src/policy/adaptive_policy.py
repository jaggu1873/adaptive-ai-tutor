"""Interpretable mastery-based teaching intervention recommendations."""

from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class AdaptivePolicyThresholds:
    """Initial configurable thresholds; pedagogical choices, not validated cutoffs."""

    foundational_max: float = 0.40
    guided_practice_max: float = 0.70
    high_misconception_rate: float = 0.50
    high_hint_usage_rate: float = 0.50
    low_independent_attempt_rate: float = 0.50

    def __post_init__(self) -> None:
        if not 0.0 < self.foundational_max < self.guided_practice_max < 1.0:
            raise ValueError("Mastery thresholds must satisfy 0 < foundational < guided < 1.")
        for name in (
            "high_misconception_rate",
            "high_hint_usage_rate",
            "low_independent_attempt_rate",
        ):
            value = getattr(self, name)
            if not math.isfinite(value) or not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must be a finite value in [0, 1].")


@dataclass(frozen=True)
class InterventionRecommendation:
    intervention_category: str
    recommended_action: str
    recommendation_reason: str
    suggested_activity: str
    next_step: str


DEFAULT_THRESHOLDS = AdaptivePolicyThresholds()


def _validate_optional_evidence(name: str, value: float | None) -> None:
    if value is not None and (not math.isfinite(value) or not 0.0 <= value <= 1.0):
        raise ValueError(f"{name} must be None or a finite value in [0, 1].")


def recommend_intervention(
    mastery_score: float,
    *,
    misconception_rate: float | None = None,
    hint_usage_rate: float | None = None,
    independent_attempt_rate: float | None = None,
    thresholds: AdaptivePolicyThresholds = DEFAULT_THRESHOLDS,
) -> InterventionRecommendation:
    """Choose a mastery band, then refine its advice using available evidence.

    Missing evidence stays missing: optional ``None`` values do not trigger a
    rule and are never replaced with zero. The mastery band always determines
    the primary intervention category.
    """
    if not math.isfinite(mastery_score) or not 0.0 <= mastery_score <= 1.0:
        raise ValueError("mastery_score must be a finite value in [0, 1].")
    _validate_optional_evidence("misconception_rate", misconception_rate)
    _validate_optional_evidence("hint_usage_rate", hint_usage_rate)
    _validate_optional_evidence("independent_attempt_rate", independent_attempt_rate)

    # These are initial pedagogical policy choices, not scientifically
    # validated mastery cutoffs. Keep them configurable for later review.
    if mastery_score < thresholds.foundational_max:
        category = "FOUNDATIONAL_SUPPORT"
        action = "Give a simplified explanation and a worked example."
        activity = "Review a simplified explanation, then follow a worked example."
        next_step = "Try one similar problem with guided support, then reassess mastery."
        band_reason = (
            f"Mastery {mastery_score:.2f} is below {thresholds.foundational_max:.2f}."
        )
    elif mastery_score < thresholds.guided_practice_max:
        category = "GUIDED_PRACTICE"
        action = "Provide targeted practice, hints, and step-by-step examples."
        activity = "Complete targeted practice with hints and a step-by-step example."
        next_step = "Reduce hints as performance improves, then reassess mastery."
        band_reason = (
            f"Mastery {mastery_score:.2f} is from {thresholds.foundational_max:.2f} "
            f"to below {thresholds.guided_practice_max:.2f}."
        )
    else:
        category = "ADVANCED_PRACTICE"
        action = (
            "Offer transfer questions and independent problem-solving; progress when appropriate."
        )
        activity = "Solve a transfer question independently and explain the reasoning."
        next_step = "Review transfer performance and progress to the next concept when appropriate."
        band_reason = (
            f"Mastery {mastery_score:.2f} is at or above "
            f"{thresholds.guided_practice_max:.2f}."
        )

    reasons = [band_reason]
    action_additions: list[str] = []
    activity_additions: list[str] = []
    next_step_additions: list[str] = []

    if (
        misconception_rate is not None
        and misconception_rate >= thresholds.high_misconception_rate
    ):
        reasons.append(
            f"Misconception rate {misconception_rate:.2f} is high "
            f"(at least {thresholds.high_misconception_rate:.2f})."
        )
        action_additions.append("Explicitly address the detected misconception.")
        activity_additions.append(
            "Compare the mistaken idea with the correct concept and explain the difference."
        )
        next_step_additions.append("Check the misconception again after the explanation.")

    independence_signals: list[str] = []
    if hint_usage_rate is not None and hint_usage_rate >= thresholds.high_hint_usage_rate:
        independence_signals.append(
            f"Hint usage {hint_usage_rate:.2f} is high "
            f"(at least {thresholds.high_hint_usage_rate:.2f})"
        )
    if (
        independent_attempt_rate is not None
        and independent_attempt_rate < thresholds.low_independent_attempt_rate
    ):
        independence_signals.append(
            f"Independent attempts {independent_attempt_rate:.2f} are low "
            f"(below {thresholds.low_independent_attempt_rate:.2f})"
        )
    if independence_signals:
        reasons.extend(f"{signal}." for signal in independence_signals)
        action_additions.append("Encourage an independent attempt before offering a hint.")
        activity_additions.append(
            "Attempt the next question independently before requesting a hint."
        )
        next_step_additions.append("Offer a hint after the learner has made an independent attempt.")

    if action_additions:
        action = f"{action} {' '.join(action_additions)}"
        activity = f"{activity} {' '.join(activity_additions)}"
        next_step = f"{next_step} {' '.join(next_step_additions)}"

    return InterventionRecommendation(
        intervention_category=category,
        recommended_action=action,
        recommendation_reason=" ".join(reasons),
        suggested_activity=activity,
        next_step=next_step,
    )
