import pytest

from src.policy.adaptive_policy import (
    AdaptivePolicyThresholds,
    recommend_intervention,
)


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (0.0, "FOUNDATIONAL_SUPPORT"),
        (0.39, "FOUNDATIONAL_SUPPORT"),
        (0.40, "GUIDED_PRACTICE"),
        (0.69, "GUIDED_PRACTICE"),
        (0.70, "ADVANCED_PRACTICE"),
        (1.0, "ADVANCED_PRACTICE"),
    ],
)
def test_mastery_bands_and_boundaries(score, expected):
    recommendation = recommend_intervention(score)
    assert recommendation.intervention_category == expected
    assert recommendation.recommended_action
    assert recommendation.recommendation_reason
    assert recommendation.suggested_activity
    assert recommendation.next_step


def test_high_misconception_rate_refines_action_without_changing_category():
    recommendation = recommend_intervention(0.75, misconception_rate=0.8)
    assert recommendation.intervention_category == "ADVANCED_PRACTICE"
    assert "misconception" in recommendation.recommended_action.lower()
    assert "0.80" in recommendation.recommendation_reason


def test_high_hint_usage_and_low_independence_encourage_independent_practice():
    recommendation = recommend_intervention(
        0.55,
        hint_usage_rate=0.7,
        independent_attempt_rate=0.2,
    )
    assert recommendation.intervention_category == "GUIDED_PRACTICE"
    assert "independent attempt" in recommendation.recommended_action.lower()
    assert "0.70" in recommendation.recommendation_reason
    assert "0.20" in recommendation.recommendation_reason


def test_missing_evidence_does_not_trigger_evidence_rules_or_default_to_zero():
    recommendation = recommend_intervention(
        0.55,
        misconception_rate=None,
        hint_usage_rate=None,
        independent_attempt_rate=None,
    )
    assert recommendation.intervention_category == "GUIDED_PRACTICE"
    assert "misconception rate" not in recommendation.recommendation_reason.lower()
    assert "hint usage" not in recommendation.recommendation_reason.lower()
    assert "independent attempts" not in recommendation.recommendation_reason.lower()


@pytest.mark.parametrize("score", [-0.01, 1.01, float("nan"), float("inf")])
def test_invalid_mastery_score_is_rejected(score):
    with pytest.raises(ValueError, match="mastery_score"):
        recommend_intervention(score)


def test_invalid_evidence_is_rejected():
    with pytest.raises(ValueError, match="misconception_rate"):
        recommend_intervention(0.5, misconception_rate=1.1)


def test_thresholds_are_configurable():
    thresholds = AdaptivePolicyThresholds(foundational_max=0.3, guided_practice_max=0.8)
    assert (
        recommend_intervention(0.35, thresholds=thresholds).intervention_category
        == "GUIDED_PRACTICE"
    )
