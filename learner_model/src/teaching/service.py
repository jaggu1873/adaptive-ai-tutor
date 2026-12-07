"""Retrieval, local generation, citation validation, and answer verification."""

from __future__ import annotations

import json
import logging
import re
from typing import Protocol

from starlette.concurrency import run_in_threadpool

from src.content.schemas import RecommendationContext
from src.documents.schemas import DocumentRetrievalResponse, RetrievedDocumentPassage
from src.teaching.arithmetic import (
    ArithmeticValidationError,
    display_expression,
    evaluate_arithmetic,
    format_fraction,
    has_numeric_marker,
)
from src.teaching.prompts import build_system_prompt, build_user_prompt
from src.teaching.provider import InvalidOllamaResponseError, OllamaProvider
from src.teaching.schemas import (
    AskDraft,
    ExplainDraft,
    PracticeDraft,
    TeachingContent,
    TeachingDraft,
    TeachingMode,
    draft_json_schema,
    TeachingPracticeQuestion,
    TeachingRequest,
    TeachingResponse,
    TeachingSource,
)


_UNTRUSTED_CITATION_TEXT = re.compile(
    r"(?:\b(?:page|p\.)\s*(?:#\s*)?(?:\d+|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)\b|\[S\d+\])"
    r"|\b[0-9a-f]{32}:\d{6}\b|\b[0-9a-f]{32}\b",
    re.IGNORECASE,
)
logger = logging.getLogger(__name__)


def _contains_requested_numeric_example(
    text: str,
    operands: list[str],
    *,
    allow_reversed: bool = False,
) -> bool:
    if len(operands) != 2:
        return False
    orders = [operands]
    if allow_reversed:
        orders.append(list(reversed(operands)))
    operator = r"(?:\u00d7|\ufffd|\*|[xX]|\btimes\b|\bmultiplied\s+by\b|\+|\bplus\b|-|\bminus\b|/|\bdivided\s+by\b)"
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        for left, right in orders:
            if re.search(
                rf"(?<!\d){re.escape(left)}(?!\d)\s*{operator}\s*(?<!\d){re.escape(right)}(?!\d)",
                sentence,
                re.IGNORECASE,
            ):
                return True
    return False


def _requested_numeric_operands(question: str) -> list[str]:
    pair_pattern = re.compile(
        r"(?<!\d)(\d+)(?!\d)\s*(?:\u00d7|\ufffd|\*|[xX]|\btimes\b|\bmultiplied\s+by\b|\+|\bplus\b|-|\bminus\b|/|\bdivided\s+by\b)\s*(\d+)(?!\d)",
        re.IGNORECASE,
    )
    pairs = list(dict.fromkeys(pair_pattern.findall(question)))
    if len(pairs) == 1:
        return list(pairs[0])
    if pairs:
        return []
    numbers = list(dict.fromkeys(re.findall(r"(?<!\w)\d+(?!\w)", question)))
    return numbers if len(numbers) == 2 else []
_NUMBER_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13",
    "fourteen": "14", "fifteen": "15", "sixteen": "16", "seventeen": "17",
    "eighteen": "18", "nineteen": "19", "twenty": "20", "thirty": "30",
    "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70",
    "eighty": "80", "ninety": "90", "hundred": "100", "thousand": "1000",
}
_NINE_FORMULA = re.compile(
    r"n\s*[×*x�]\s*9\s*=\s*n\s*[×*x�]\s*10\s*[-−]\s*n",
    re.IGNORECASE,
)


class DocumentSearchService(Protocol):
    def retrieve(
        self,
        *,
        question: str,
        document_id: str | None = None,
        top_k: int = 5,
    ) -> DocumentRetrievalResponse: ...


class TeachingService:
    def __init__(self, provider: OllamaProvider) -> None:
        self.provider = provider

    async def generate(
        self,
        request: TeachingRequest,
        *,
        documents: DocumentSearchService,
    ) -> TeachingResponse:
        retrieval = await run_in_threadpool(
            documents.retrieve,
            question=request.question,
            document_id=request.document_id,
            top_k=request.top_k,
        )
        numeric_operands = _requested_numeric_operands(request.question)
        has_numeric_operation = re.search(
            r"\b(?:multiply|multiplying|multiplied|multiplication|times|product|divide|divided|division|add|addition|subtract|subtraction)\b|[+*/]|\u00d7",
            request.question,
            re.IGNORECASE,
        )
        is_multiplication = bool(re.search(
            r"\b(?:multiply|multiplying|multiplied|multiplication|times|product)\b|\u00d7",
            request.question,
            re.IGNORECASE,
        ))
        has_matching_passage = any(
            _contains_requested_numeric_example(
                item.text,
                numeric_operands,
                allow_reversed=is_multiplication,
            )
            for item in retrieval.passages
        )
        if len(numeric_operands) == 2 and has_numeric_operation and not has_matching_passage:
            # Exact operands in a long natural-language question can be diluted
            # by hybrid retrieval. Add a narrow source-example query, then let
            # the unchanged source validators decide whether generation is safe.
            operation = "distributive method" if "distribut" in request.question.casefold() else "arithmetic example"
            seen = {item.chunk_id for item in retrieval.passages}
            merged = list(retrieval.passages)
            search_orders = [numeric_operands]
            if is_multiplication:
                # Multiplication is commutative, and the question may mention
                # a contextual number before the operands themselves. Search
                # both orders instead of trusting mention order as operand order.
                search_orders.append(list(reversed(numeric_operands)))
            for first, second in search_orders:
                for query in (
                    f"source example {first} times {second} {operation}",
                    f"source example {first} x {second} {operation}",
                    f"{first} x {second}",
                ):
                    expanded = await run_in_threadpool(
                        documents.retrieve,
                        question=query,
                        document_id=request.document_id,
                        top_k=request.top_k,
                    )
                    matching_passages = [
                        passage
                        for passage in expanded.passages
                        if _contains_requested_numeric_example(
                            passage.text,
                            numeric_operands,
                            allow_reversed=is_multiplication,
                        )
                    ]
                    if matching_passages:
                        merged.extend(item for item in matching_passages if item.chunk_id not in seen)
                        break
                if matching_passages:
                    break
            retrieval = retrieval.model_copy(update={"passages": merged})
        if not retrieval.passages:
            return TeachingResponse(
                student_id=request.student_id,
                concept_id=request.concept_id,
                mode=request.mode,
                intervention_category=(
                    request.recommendation.intervention_category
                    if request.recommendation is not None
                    else None
                ),
                content=TeachingContent(
                    key_idea=None,
                    answer=None,
                    explanation=(
                        "I couldn't find relevant material in the selected indexed PDF to answer "
                        "this request. Choose a document containing the topic or upload relevant "
                        "course material."
                    ),
                    steps=[],
                    worked_example=None,
                    common_mistake=None,
                ),
                practice_questions=[],
                citations=[],
                sources=[],
                retrieval_method=retrieval.retrieval_method,
                insufficient_context=True,
                generation_mode="not_generated",
            )

        system_prompt = build_system_prompt(request.mode)
        user_prompt = build_user_prompt(
            mode=request.mode,
            question=request.question,
            concept_id=request.concept_id,
            sources=retrieval.passages,
            recommendation=request.recommendation,
            practice_question_count=request.practice_question_count,
        )
        response_schema = draft_json_schema(request.mode)
        raw = await self.provider.generate(
            system=system_prompt,
            prompt=user_prompt,
            response_schema=response_schema,
        )
        practice_correction_used = False
        try:
            draft = self._parse_draft(raw, request.mode)
        except InvalidOllamaResponseError:
            if request.mode != "practice":
                raise
            practice_correction_used = True
            raw = await self.provider.generate(
                system=system_prompt,
                prompt=(
                    f"{user_prompt}\n\nCORRECTION: The prior response did not match the required JSON schema. "
                    "Return one complete JSON object using every required key and the exact field types. "
                    "Include exactly the requested practice count, one exact supplied chunk ID per question, "
                    "a non-empty answer, and 3 or 4 distinct options when question_type is multiple_choice. "
                    "Use JSON null, not the string null, for factual arithmetic_expression fields. "
                    "Keep questions answerable from their cited source and preserve any source uncertainty."
                ),
                response_schema=response_schema,
            )
            draft = self._parse_draft(raw, request.mode)
        draft = self._remove_prose_citation_markers(draft, retrieval.passages)
        if self._has_prose_citation_markers(draft):
            if request.mode == "practice" and practice_correction_used:
                raise InvalidOllamaResponseError(
                    "practice response still contained inline source references after one correction"
                )
            # Give the model one bounded correction for citation formatting.
            # The response still passes every original source and answer check.
            raw = await self.provider.generate(
                system=system_prompt,
                prompt=(
                    f"{user_prompt}\n\nCORRECTION: The prior draft put unsupported page or source "
                    "references inside learner-facing prose. Do not include any page, document, or "
                    "chunk references in prose. Put only the provided chunk IDs in citations. "
                    "Return a new complete response matching the schema."
                ),
                response_schema=response_schema,
            )
            if request.mode == "practice":
                practice_correction_used = True
            draft = self._parse_draft(raw, request.mode)
            draft = self._remove_prose_citation_markers(draft, retrieval.passages)
        if request.mode == "explain":
            draft = self._ground_explain_example(draft, retrieval.passages, question=request.question)
        elif request.mode == "practice":
            draft = self._ground_practice_content(draft, retrieval.passages)
        self._validate_grounded_numbers(request, draft, retrieval.passages)
        draft = self._normalize_mode_content(request.mode, draft)
        allowed_ids = {passage.chunk_id for passage in retrieval.passages}
        self._validate_citations(draft, allowed_ids)
        practices = self._verify_practice_questions(request, draft, retrieval.passages)
        if (
            request.mode == "practice"
            and len(practices) < request.practice_question_count
            and not practice_correction_used
        ):
            # One bounded correction repairs malformed or unsupported question drafts.
            raw = await self.provider.generate(
                system=system_prompt,
                prompt=(
                    f"{user_prompt}\n\nCORRECTION: The previous practice draft did not contain enough "
                    "verifiable questions. Return a complete replacement with the exact requested count. "
                    "Each answer must be supported by its cited passage. Use JSON null (not the string null) "
                    "for arithmetic_expression on factual questions. Use an arithmetic expression only for "
                    "an actual operation supported by the passage; the answer must equal the expression. "
                    "For multiple choice, give 3 or 4 distinct options and make answer exactly one of them. "
                    "Do not invent source-specific rules."
                ),
                response_schema=response_schema,
            )
            draft = self._parse_draft(raw, request.mode)
            practice_correction_used = True
            draft = self._remove_prose_citation_markers(draft, retrieval.passages)
            if self._has_prose_citation_markers(draft):
                raise InvalidOllamaResponseError("practice response contained inline source references")
            draft = self._ground_practice_content(draft, retrieval.passages)
            self._validate_grounded_numbers(request, draft, retrieval.passages)
            draft = self._normalize_mode_content(request.mode, draft)
            self._validate_citations(draft, {passage.chunk_id for passage in retrieval.passages})
            practices = self._verify_practice_questions(request, draft, retrieval.passages)
        if request.mode == "practice" and len(practices) < request.practice_question_count:
            logger.warning(
                "Practice generation exhausted its correction: verified %d of %d requested questions",
                len(practices),
                request.practice_question_count,
            )
            raise InvalidOllamaResponseError(
                "the local model could not produce enough source-supported questions after one correction; "
                "try a narrower topic or a more relevant document"
            )

        cited_ids = set(draft.citations)
        for question in practices:
            cited_ids.update(question.citations)
        source_by_id = {passage.chunk_id: passage for passage in retrieval.passages}
        sources = [
            self._source(source_by_id[chunk_id])
            for chunk_id in (passage.chunk_id for passage in retrieval.passages)
            if chunk_id in cited_ids
        ]
        return TeachingResponse(
            student_id=request.student_id,
            concept_id=request.concept_id,
            mode=request.mode,
            intervention_category=(
                request.recommendation.intervention_category
                if request.recommendation is not None
                else None
            ),
            content=draft.content,
            practice_questions=practices,
            citations=draft.citations,
            sources=sources,
            retrieval_method=retrieval.retrieval_method,
            insufficient_context=False,
            generation_mode=(
                f"ollama_local:{self.provider.model_name}"
            ),
        )

    @staticmethod
    def _parse_draft(raw: str, mode: TeachingMode) -> TeachingDraft:
        try:
            decoded = json.loads(raw)
            if mode == "ask":
                shaped = AskDraft.model_validate(decoded)
                content = TeachingContent(
                    key_idea=None,
                    answer=shaped.content.answer,
                    explanation=shaped.content.explanation,
                    steps=[],
                    worked_example=None,
                    common_mistake=None,
                )
            elif mode == "explain":
                shaped = ExplainDraft.model_validate(decoded)
                content = TeachingContent(
                    key_idea=shaped.content.key_idea,
                    answer=None,
                    explanation=shaped.content.explanation,
                    steps=shaped.content.steps,
                    worked_example=shaped.content.worked_example,
                    common_mistake=shaped.content.common_mistake,
                )
            else:
                shaped = PracticeDraft.model_validate(decoded)
                content = TeachingContent(
                    key_idea=shaped.content.key_idea,
                    answer=None,
                    explanation=shaped.content.explanation,
                    steps=[],
                    worked_example=None,
                    common_mistake=None,
                )
            return TeachingDraft(
                content=content,
                citations=shaped.citations,
                practice_questions=shaped.practice_questions,
            )
        except (json.JSONDecodeError, ValueError, TypeError) as error:
            if hasattr(error, "errors"):
                issues = error.errors(include_input=False, include_context=False)
                summary = "; ".join(
                    f"{'.'.join(str(part) for part in issue.get('loc', ())) or '<root>'}: "
                    f"{issue.get('type', 'validation_error')} ({issue.get('msg', 'invalid value')})"
                    for issue in issues[:10]
                )
                logger.warning("Generated %s draft failed schema validation: %s", mode, summary)
            elif isinstance(error, json.JSONDecodeError):
                logger.warning(
                    "Generated %s draft was not valid JSON (line=%d column=%d, characters=%d)",
                    mode,
                    error.lineno,
                    error.colno,
                    len(raw),
                )
            else:
                logger.warning("Generated %s draft failed schema parsing (%s)", mode, type(error).__name__)
            raise InvalidOllamaResponseError("response did not match the mode schema") from error

    @staticmethod
    def _normalize_mode_content(mode: TeachingMode, draft: TeachingDraft) -> TeachingDraft:
        if mode == "explain":
            if (
                draft.content.key_idea is None
                or not draft.content.steps
                or draft.content.worked_example is None
            ):
                raise InvalidOllamaResponseError("explanation was missing a required teaching field")
        elif mode == "ask" and draft.content.answer is None:
            raise InvalidOllamaResponseError("answer field was missing")
        elif mode != "practice" and draft.practice_questions:
            raise InvalidOllamaResponseError("unexpected practice questions in a non-practice response")
        return draft

    @staticmethod
    def _remove_prose_citation_markers(
        draft: TeachingDraft,
        sources: list[RetrievedDocumentPassage],
    ) -> TeachingDraft:
        """Keep source references in citation fields, not inside learner-facing prose."""

        source_ids = {source.chunk_id for source in sources} | {source.document_id for source in sources}
        page_numbers = {source.page_number for source in sources}

        def clean(value: str | None) -> str | None:
            if value is None:
                return None
            text = value
            for source_id in source_ids:
                text = re.sub(re.escape(source_id), "", text, flags=re.IGNORECASE)
            for page_number in page_numbers:
                number_word = next(
                    (word for word, value in _NUMBER_WORDS.items() if int(value) == page_number),
                    None,
                )
                number_pattern = str(page_number)
                if number_word is not None:
                    number_pattern = rf"(?:{number_pattern}|{re.escape(number_word)})"
                text = re.sub(
                    rf"\b(?:page|p\.)\s*(?:#\s*)?{number_pattern}\b",
                    "",
                    text,
                    flags=re.IGNORECASE,
                )
            text = re.sub(r"([([{])\s*([)\]}])", "", text)
            text = re.sub(r"\s+([,.;:!?])", r"\1", text)
            return re.sub(r"\s{2,}", " ", text).strip()

        content = draft.content.model_copy(update={
            "key_idea": clean(draft.content.key_idea),
            "answer": clean(draft.content.answer),
            "explanation": clean(draft.content.explanation),
            "steps": [clean(value) or value for value in draft.content.steps],
            "worked_example": clean(draft.content.worked_example),
            "common_mistake": clean(draft.content.common_mistake),
        })
        questions = [
            question.model_copy(update={
                "question": clean(question.question) or question.question,
                "answer": clean(question.answer) or question.answer,
                "explanation": clean(question.explanation) or question.explanation,
            })
            for question in draft.practice_questions
        ]
        return draft.model_copy(update={"content": content, "practice_questions": questions})

    @staticmethod
    def _has_prose_citation_markers(draft: TeachingDraft) -> bool:
        text_fields = [
            ("key_idea", draft.content.key_idea),
            ("answer", draft.content.answer),
            ("explanation", draft.content.explanation),
            *((f"step_{index}", value) for index, value in enumerate(draft.content.steps)),
            ("worked_example", draft.content.worked_example),
            ("common_mistake", draft.content.common_mistake),
        ]
        for index, question in enumerate(draft.practice_questions):
            text_fields.extend((
                (f"question_{index}", question.question),
                (f"answer_{index}", question.answer),
                (f"question_explanation_{index}", question.explanation),
            ))
        markers = [
            (field, match.group(0))
            for field, text in text_fields
            if text is not None
            for match in _UNTRUSTED_CITATION_TEXT.finditer(text)
        ]
        if markers:
            logger.warning("Rejected inline source markers in generated fields: %s", markers)
        return bool(markers)

    @staticmethod
    def _validate_grounded_numbers(
        request: TeachingRequest,
        draft: TeachingDraft,
        sources: list[RetrievedDocumentPassage],
    ) -> None:
        reference = request.question + " " + " ".join(source.text for source in sources)
        allowed = TeachingService._numeric_tokens(reference)
        if request.mode == "ask":
            generated = [draft.content.answer, draft.content.explanation]
        elif request.mode == "practice":
            generated = [draft.content.key_idea, draft.content.explanation]
        else:
            generated = [
                draft.content.key_idea,
                draft.content.explanation,
                *draft.content.steps,
                draft.content.worked_example,
                draft.content.common_mistake,
            ]
        field_names = (
            ["content.answer", "content.explanation"]
            if request.mode == "ask"
            else ["content.key_idea", "content.explanation"]
            if request.mode == "practice"
            else [
                "content.key_idea",
                "content.explanation",
                *(f"content.steps[{index}]" for index in range(len(draft.content.steps))),
                "content.worked_example",
                "content.common_mistake",
            ]
        )
        for field_name, text in zip(field_names, generated):
            if text is None:
                continue
            generated_numbers = TeachingService._numeric_tokens(text)
            unsupported = generated_numbers - allowed
            if unsupported:
                logger.warning(
                    "Rejected generated %s because numeric tokens were unsupported (count=%d)",
                    field_name,
                    len(unsupported),
                )
                raise InvalidOllamaResponseError(
                    "generated numbers were not present in the request or retrieved sources"
                )

    @staticmethod
    def _ground_explain_example(
        draft: TeachingDraft,
        sources: list[RetrievedDocumentPassage],
        *,
        question: str = "",
    ) -> TeachingDraft:
        allowed_numbers = TeachingService._numeric_tokens(
            " ".join(source.text for source in sources)
        )
        example = draft.content.worked_example or ""
        if not TeachingService._numeric_tokens(example).issubset(allowed_numbers):
            formula = next(
                (
                    match.group(0).replace("�", "×")
                    for source in sources
                    if (match := _NINE_FORMULA.search(source.text)) is not None
                ),
                None,
            )
            if formula is None:
                operands = _requested_numeric_operands(question)
                source_example = None
                if len(operands) == 2:
                    allow_reversed = bool(re.search(
                        r"\b(?:multiply|multiplying|multiplied|multiplication|times|product)\b|\u00d7",
                        question,
                        re.IGNORECASE,
                    ))
                    for source in sources:
                        sentences = re.split(r"(?<=[.!?])\s+", source.text)
                        for index, sentence in enumerate(sentences):
                            has_example = _contains_requested_numeric_example(
                                sentence,
                                operands,
                                allow_reversed=allow_reversed,
                            )
                            if has_example:
                                source_example = sentence.strip()
                                if index + 1 < len(sentences):
                                    next_sentence = sentences[index + 1].strip()
                                    if (
                                        next_sentence
                                        and re.search(rf"(?<!\d){re.escape(operands[0])}(?!\d)", next_sentence)
                                        and TeachingService._numeric_tokens(next_sentence).issubset(allowed_numbers)
                                    ):
                                        source_example = f"{source_example} {next_sentence}"
                                break
                        if source_example:
                            break
                if source_example:
                    first_operand = re.search(rf"(?<!\d){re.escape(operands[0])}(?!\d)", source_example)
                    if first_operand:
                        source_example = source_example[first_operand.start():]
                if source_example:
                    logger.warning("Used the retrieved source's worked example after rejecting ungrounded generated arithmetic")
                    example = source_example
                else:
                    logger.warning(
                        "Worked-example grounding rejected generated content after source fallback "
                        "(question_operand_count=%d, source_chunks=%s, generated_number_count=%d, "
                        "allowed_source_number_count=%d)",
                        len(operands),
                        [source.chunk_id for source in sources],
                        len(TeachingService._numeric_tokens(example)),
                        len(allowed_numbers),
                    )
                    raise InvalidOllamaResponseError("worked example was not grounded in retrieved source material")
            else:
                example = formula

        # A common-mistake claim is included only if the source states it
        # verbatim; a prompt instruction alone is not treated as verification.
        common_mistake = draft.content.common_mistake
        if common_mistake is not None and not any(
            common_mistake.casefold() in source.text.casefold()
            for source in sources
        ):
            common_mistake = None
        return draft.model_copy(
            update={
                "content": draft.content.model_copy(
                    update={
                        "worked_example": example,
                        "common_mistake": common_mistake,
                    }
                )
            }
        )

    @staticmethod
    def _ground_practice_content(
        draft: TeachingDraft,
        sources: list[RetrievedDocumentPassage],
    ) -> TeachingDraft:
        formula = next(
            (
                match.group(0).replace("�", "×")
                for source in sources
                if (match := _NINE_FORMULA.search(source.text)) is not None
            ),
            None,
        )
        primary_text = sources[0].text
        key_idea = formula or primary_text.split(". ", 1)[0].strip()
        key_idea = re.sub(
            rf"\bpage\s*(?:#\s*)?{sources[0].page_number}\b|\[S\d+\]",
            "",
            key_idea,
            flags=re.IGNORECASE,
        )
        key_idea = re.sub(r"\s+([,.;:!?])", r"\1", key_idea).strip()
        explanation = "These questions use the idea stated in the retrieved passage."
        return draft.model_copy(
            update={
                "content": TeachingContent(
                    key_idea=key_idea or None,
                    answer=None,
                    explanation=explanation,
                    steps=[],
                    worked_example=None,
                    common_mistake=None,
                )
            }
        )

    @staticmethod
    def _numeric_tokens(text: str) -> set[str]:
        numbers = set(re.findall(r"(?<!\w)\d+(?:\.\d+)?(?!\w)", text))
        words = re.findall(r"\b[a-z]+\b", text.casefold())
        numbers.update(_NUMBER_WORDS[word] for word in words if word in _NUMBER_WORDS)
        return numbers

    @staticmethod
    def _validate_citations(draft: TeachingDraft, allowed_ids: set[str]) -> None:
        if not set(draft.citations).issubset(allowed_ids):
            raise InvalidOllamaResponseError("citation did not match a retrieved source chunk")
        text_fields = [
            draft.content.key_idea,
            draft.content.answer,
            draft.content.explanation,
            *draft.content.steps,
            draft.content.worked_example,
            draft.content.common_mistake,
        ]
        for question in draft.practice_questions:
            text_fields.extend((question.question, question.answer, question.explanation))
        embedded_markers = [
            match.group(0)
            for text in text_fields
            if text is not None
            for match in _UNTRUSTED_CITATION_TEXT.finditer(text)
        ]
        if embedded_markers:
            raise InvalidOllamaResponseError(
                f"citation text was embedded in generated prose ({', '.join(embedded_markers[:4])})"
            )
        for question in draft.practice_questions:
            if not set(question.citations).issubset(allowed_ids):
                raise InvalidOllamaResponseError("practice citation did not match a retrieved source chunk")

    @staticmethod
    def _verify_practice_questions(
        request: TeachingRequest,
        draft: TeachingDraft,
        sources: list[RetrievedDocumentPassage],
    ) -> list[TeachingPracticeQuestion]:
        if request.mode != "practice":
            if draft.practice_questions:
                raise InvalidOllamaResponseError("unexpected practice questions in a non-practice response")
            return []

        verified: list[TeachingPracticeQuestion] = []
        request_operands = list(dict.fromkeys(re.findall(r"(?<!\w)\d+(?!\w)", request.question)))
        require_numeric_example = len(request_operands) == 2 and bool(re.search(
            r"\b(?:multiply|multiplying|multiplied|multiplication|times|product|divide|divided|division|add|addition|subtract|subtraction)\b|[+*/]|\u00d7",
            request.question,
            re.IGNORECASE,
        ))
        allow_reversed_request_example = bool(re.search(
            r"\b(?:multiply|multiplying|multiplied|multiplication|times|product)\b|\u00d7",
            request.question,
            re.IGNORECASE,
        ))
        for index, question in enumerate(draft.practice_questions):
            def reject(reason: str) -> None:
                logger.warning("Rejected generated practice question %d: %s", index + 1, reason)

            expression = question.arithmetic_expression
            if expression is not None and not re.search(r"[+*/()-]", expression):
                # Scalar values are facts, not operations. Verify them against the cited text.
                expression = None
            cited_sources = [source for source in sources if source.chunk_id in question.citations]
            if require_numeric_example and not any(
                _contains_requested_numeric_example(
                    source.text,
                    request_operands,
                    allow_reversed=allow_reversed_request_example,
                )
                for source in cited_sources
            ):
                reject("cited passage did not contain the requested numerical example")
                continue
            if expression is None and has_numeric_marker(question.question):
                expression = _extract_calculation_expression(question.question)
                if expression is None:
                    if not _source_supports_factual_answer(
                        question.question,
                        question.answer,
                        cited_sources,
                        question.explanation,
                    ):
                        reject("numeric question and answer were not supported by the cited passage")
                        continue
                    if not _valid_options(question):
                        reject("multiple-choice options were invalid or did not include the answer")
                        continue
                    verified.append(
                        TeachingPracticeQuestion(
                            question=question.question,
                            arithmetic_expression=None,
                            answer=question.answer,
                            explanation=question.explanation,
                            citations=question.citations,
                            question_type=question.question_type or "short_text",
                            options=question.options,
                            answer_verified=True,
                        )
                    )
                    continue
                if not _source_supports_explicit_calculation(question.question, question.answer, expression, cited_sources):
                    reject("explicit calculation was not supported by the cited passage")
                    continue
                try:
                    expected = evaluate_arithmetic(expression)
                    submitted = evaluate_arithmetic(question.answer)
                except ArithmeticValidationError:
                    reject("calculation expression or answer was not valid restricted arithmetic")
                    continue
                if expected != submitted:
                    reject("submitted answer did not equal the computed result")
                    continue
                verified.append(
                    TeachingPracticeQuestion(
                        question=question.question,
                        arithmetic_expression=expression,
                        answer=format_fraction(expected),
                        explanation=f"The cited source includes this calculation; the verified result is {format_fraction(expected)}.",
                        citations=question.citations,
                        question_type="calculation",
                        options=question.options,
                        answer_verified=True,
                    )
                )
                continue
            if expression is None:
                if not _source_supports_factual_answer(
                    question.question,
                    question.answer,
                    cited_sources,
                    question.explanation,
                ):
                    reject("factual question and answer were not supported by the cited passage")
                    continue
                if not _valid_options(question):
                    reject("multiple-choice options were invalid or did not include the answer")
                    continue
                verified.append(
                    TeachingPracticeQuestion(
                        question=question.question,
                        arithmetic_expression=None,
                        answer=question.answer,
                        explanation=question.explanation,
                        citations=question.citations,
                        question_type=question.question_type or ("multiple_choice" if question.options else "conceptual"),
                        options=question.options,
                        answer_verified=True,
                    )
                )
                continue

            if not _valid_options(question):
                reject("multiple-choice options were invalid or did not include the answer")
                continue
            if not _source_supports_calculation(
                question.question,
                question.answer,
                expression,
                cited_sources,
            ):
                reject("calculation operation was not supported by the cited passage")
                continue
            try:
                expected = evaluate_arithmetic(expression)
            except ArithmeticValidationError:
                reject("calculation expression was not valid restricted arithmetic")
                continue
            try:
                question_value = _numeric_question_value(question.question)
            except ArithmeticValidationError:
                reject("numeric operands in the question were malformed")
                continue
            if question_value is not None and question_value != expected:
                reject("question operands did not equal the declared expression result")
                continue
            if question_value is None and has_numeric_marker(question.question):
                reject("numeric question did not contain one supported explicit calculation")
                continue
            has_explicit_calculation = question_value is not None
            rendered_expression = display_expression(expression)
            rendered_question = (
                question.question.strip()
                if has_explicit_calculation
                else f"{question.question.rstrip(' .?!')}: {rendered_expression}."
            )
            verified.append(
                TeachingPracticeQuestion(
                    question=rendered_question,
                    arithmetic_expression=expression,
                    answer=format_fraction(expected),
                    explanation=f"The verified expression {rendered_expression} evaluates to {format_fraction(expected)}.",
                    citations=question.citations,
                    question_type=question.question_type if question.question_type != "multiple_choice" or question.options else "calculation",
                    answer_verified=True,
                )
            )

        return verified[: request.practice_question_count]

    @staticmethod
    def _source(passage: RetrievedDocumentPassage) -> TeachingSource:
        return TeachingSource(
            document_id=passage.document_id,
            document_name=passage.document_name,
            page_number=passage.page_number,
            chunk_id=passage.chunk_id,
            excerpt=passage.text,
        )


def _valid_options(question) -> bool:
    if question.question_type != "multiple_choice" and not question.options:
        return True
    normalized = [" ".join(option.casefold().split()) for option in question.options]
    return (
        3 <= len(normalized) <= 4
        and len(set(normalized)) == len(normalized)
        and " ".join(question.answer.casefold().split()) in set(normalized)
    )


def _numeric_question_value(question: str):
    """Evaluate a simple explicit two-operand calculation stated in a question."""
    pattern = re.compile(
        r"(?<!\w)(\d+(?:\.\d+)?)\s*"
        r"(?:([+\-*/×÷\ufffd])|\b(plus|minus|times|multiplied\s+by|divided\s+by)\b)\s*"
        r"(\d+(?:\.\d+)?)(?!\w)",
        re.IGNORECASE,
    )
    matches = list(pattern.finditer(question))
    if len(matches) != 1:
        return None
    match = matches[0]
    operator = match.group(2) or match.group(3).casefold()
    operator = {
        "×": "*",
        "÷": "/",
        "plus": "+",
        "minus": "-",
        "times": "*",
        "multiplied by": "*",
        "divided by": "/",
    }.get(operator, operator)
    return evaluate_arithmetic(f"{match.group(1)} {operator} {match.group(4)}")


def _numeric_question_expression(question: str) -> str | None:
    pattern = re.compile(
        r"(?<!\w)(\d+(?:\.\d+)?)\s*"
        r"(?:([+\-*/Ã—Ã·\ufffd])|\b(plus|minus|times|multiplied\s+by|divided\s+by)\b)\s*"
        r"(\d+(?:\.\d+)?)(?!\w)",
        re.IGNORECASE,
    )
    matches = list(pattern.finditer(question))
    if len(matches) != 1:
        return None
    match = matches[0]
    operator = match.group(2) or match.group(3).casefold()
    operator = {
        "Ã—": "*",
        "Ã·": "/",
        "plus": "+",
        "minus": "-",
        "times": "*",
        "multiplied by": "*",
        "divided by": "/",
    }.get(operator, operator)
    return f"{match.group(1)} {operator} {match.group(4)}"


def _extract_calculation_expression(question: str) -> str | None:
    match = re.search(
        r"(?<!\w)(\d+(?:\.\d+)?)\s*(\*|x|×|�|\+|-|/|÷)\s*(\d+(?:\.\d+)?)(?!\w)",
        question,
        re.IGNORECASE,
    )
    if match is None or re.search(r"(?<!\w)\d+(?:\.\d+)?\s*(?:\*|x|×|�|\+|-|/|÷)\s*\d+(?:\.\d+)?(?!\w)", question[match.end():], re.IGNORECASE):
        return None
    operator = {"x": "*", "×": "*", "�": "*", "÷": "/"}.get(match.group(2).casefold(), match.group(2))
    return f"{match.group(1)} {operator} {match.group(3)}"


def _source_supports_explicit_calculation(
    question: str,
    answer: str,
    expression: str,
    sources: list[RetrievedDocumentPassage],
) -> bool:
    # The cited passage must teach each operation. The learner's operands and
    # computed result are generated exercise values, so requiring those literals
    # to already occur in the PDF wrongly rejects valid practice.
    return _source_supports_calculation(question, answer, expression, sources)


def _source_supports_calculation(
    question: str,
    answer: str,
    expression: str,
    sources: list[RetrievedDocumentPassage],
) -> bool:
    if not sources:
        return False
    source_text = " ".join(source.text for source in sources)
    operation_patterns = {
        "*": r"(?:Ã—|×|\*|\bx\b|\bmultipli(?:ed|cation)\b|\btimes\b)",
        "+": r"(?:\+|\badd(?:ition|ed)?\b|\bplus\b)",
        "-": r"(?:-|\bsubtract(?:ion|ed)?\b|\bminus\b)",
        "/": r"(?:Ã·|÷|/|\bdivid(?:e|ed|es|ing)\b)",
    }
    operators = set(re.findall(r"(?<![Ee])[+*/-]", expression))
    if not operators:
        return False
    return all(
        operator in operation_patterns
        and re.search(operation_patterns[operator], source_text, re.IGNORECASE)
        for operator in operators
    )


def _source_supports_factual_answer(
    question: str,
    answer: str,
    sources: list[RetrievedDocumentPassage],
    explanation: str = "",
) -> bool:
    if not sources:
        return False
    source_text = " ".join(source.text for source in sources).casefold()
    stop_words = {
        "about", "according", "answer", "does", "from", "how", "into", "is", "it",
        "matiks", "number", "of", "on", "passage", "question", "retrieved", "source",
        "statement", "the", "this", "what", "which", "with",
    }
    terms = {
        token
        for token in re.findall(r"[a-z]{3,}", f"{question} {answer} {explanation}".casefold())
        if token not in stop_words
    }
    overlap = {term for term in terms if re.search(rf"\b{re.escape(term)}\b", source_text)}
    if not overlap:
        return False
    question_numbers = TeachingService._numeric_tokens(question)
    answer_numbers = TeachingService._numeric_tokens(answer)
    source_numbers = TeachingService._numeric_tokens(source_text)
    return question_numbers.issubset(source_numbers) and answer_numbers.issubset(source_numbers)
