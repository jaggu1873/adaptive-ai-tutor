"""Provider abstraction and deterministic default content provider."""

from __future__ import annotations

from typing import Protocol

from src.content.prompts import recommendation_guidance, teaching_blueprint
from src.content.schemas import (
    ContentGenerationRequest,
    ContentGenerationResponse,
    RetrievedPassage,
)


class ContentProvider(Protocol):
    """Interface for future content generators; this project ships no LLM provider."""

    def generate(
        self,
        request: ContentGenerationRequest,
        passages: list[RetrievedPassage],
    ) -> ContentGenerationResponse:
        """Generate a teaching response grounded in retrieved source passages."""


class DeterministicTemplateProvider:
    """Compose source-grounded teaching instructions without model inference."""

    generation_mode = "deterministic_template"

    def generate(
        self,
        request: ContentGenerationRequest,
        passages: list[RetrievedPassage],
    ) -> ContentGenerationResponse:
        category = request.recommendation.intervention_category
        blueprint = teaching_blueprint(category)
        strategy = (
            f"{blueprint.teaching_strategy} "
            f"{recommendation_guidance(request.recommendation)}"
        )

        if not passages:
            insufficiency = (
                "Insufficient relevant source context: keyword retrieval found no passage "
                "matching the question or concept. No lesson facts were generated."
            )
            return ContentGenerationResponse(
                student_id=request.student_id,
                concept_id=request.concept_id,
                intervention_category=category,
                teaching_strategy=strategy,
                explanation=insufficiency,
                worked_example="Not generated because no relevant source passage was retrieved.",
                practice_question="Not generated because no relevant source passage was retrieved.",
                hint="Provide source text relevant to the question before requesting a hint.",
                retrieved_passages=[],
                generation_mode=self.generation_mode,
            )

        primary = passages[0]
        quoted = f'“{primary.text}”'
        evidence = " ".join(
            f'{passage.source_reference}: “{passage.text}”'
            for passage in passages
        )
        explanation = (
            f"{blueprint.explanation_style} Retrieved source: {evidence} "
            f"Question: “{request.question}”"
        )

        if category == "FOUNDATIONAL_SUPPORT":
            worked_example = (
                f"{blueprint.worked_example_style} Start with this source evidence: {quoted} "
                f"Then restate only what it says in your own words ({primary.source_reference})."
            )
            practice_question = (
                f"According to {primary.source_reference}, what is one idea stated in this passage? "
                "Restate it and point to the supporting phrase."
            )
            hint = f"{blueprint.hint_style} Look at: {quoted}"
        elif category == "GUIDED_PRACTICE":
            worked_example = (
                f"{blueprint.worked_example_style} Step 1: identify the question's key term. "
                f"Step 2: use this evidence: {quoted} Step 3: connect your answer to "
                f"{request.question!r}, citing {primary.source_reference}."
            )
            practice_question = (
                f"{blueprint.practice_style} What evidence in {primary.source_reference} "
                f"helps answer {request.question!r}? Give your answer in steps."
            )
            hint = (
                f"{blueprint.hint_style} Begin with the passage at {primary.source_reference}; "
                "identify the phrase that best matches the question."
            )
        else:
            worked_example = (
                f"{blueprint.worked_example_style} Source evidence: {quoted} "
                "Choose a new case yourself, state how you apply that evidence, and label "
                "any conclusion not stated in the source as your inference."
            )
            practice_question = (
                f"{blueprint.practice_style} Choose a new case and apply one idea from "
                f"{primary.source_reference}. Which part of your answer is source-supported, "
                "and which part is your inference?"
            )
            hint = blueprint.hint_style

        return ContentGenerationResponse(
            student_id=request.student_id,
            concept_id=request.concept_id,
            intervention_category=category,
            teaching_strategy=strategy,
            explanation=explanation,
            worked_example=worked_example,
            practice_question=practice_question,
            hint=hint,
            retrieved_passages=passages,
            generation_mode=self.generation_mode,
        )
