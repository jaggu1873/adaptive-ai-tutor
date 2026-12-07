# Adaptive teaching content service

`POST /content/generate` accepts a student and concept ID, a non-empty question,
source text, and the structured recommendation returned by Role 3's
`POST /recommend`. It returns the selected intervention category, teaching
strategy, explanation, worked example, practice question, hint, retrieved
passages with source references, and `generation_mode: deterministic_template`.

Retrieval splits the supplied text into passages and ranks them by normalized
keyword overlap with the question and concept. It uses no embeddings, semantic
search, or vector database. The deterministic provider uses retrieved text as
its factual basis and explicitly reports insufficient context when no passage
matches. It does not paraphrase with an LLM or invent unsupported lesson facts.

The policy category maps to simple/source-led foundational support, structured
guided practice, or deeper transfer/application practice. Role 3's action,
suggested activity, and next step are carried into the teaching strategy.

No local LLM is installed in the current environment. This service makes no
network calls and adds no dependencies. A future provider can implement the
`ContentProvider` protocol in `providers.py`; the default should remain the
deterministic provider unless a real provider and its configuration are
available.

## Example request

```json
{
  "student_id": "demo_student",
  "concept_id": "artificial_neuron",
  "question": "What does the passage say about neuron inputs?",
  "source_text": "An artificial neuron receives input values. Each input is multiplied by a weight.",
  "recommendation": {
    "student_id": "demo_student",
    "concept_id": "artificial_neuron",
    "mastery_score": 0.32,
    "mastery_percentage": 32.0,
    "intervention_category": "FOUNDATIONAL_SUPPORT",
    "recommended_action": "Give a simplified explanation and a worked example.",
    "recommendation_reason": "Mastery is below the foundational threshold.",
    "suggested_activity": "Follow a worked example.",
    "next_step": "Try one similar problem with support."
  }
}
```

## Example response

```json
{
  "student_id": "demo_student",
  "concept_id": "artificial_neuron",
  "intervention_category": "FOUNDATIONAL_SUPPORT",
  "teaching_strategy": "Simple explanation, basic terminology, one source-grounded worked example, and beginner-level practice. Role 3 predicted mastery: 32.0% (score 0.32). Policy rationale: Mastery is below the foundational threshold. Role 3 action: Give a simplified explanation and a worked example. Suggested activity: Follow a worked example. Next step: Try one similar problem with support.",
  "explanation": "Use the source statement directly and explain it in plain language. Retrieved source: source_text:passage_1: “An artificial neuron receives input values. Each input is multiplied by a weight.” Question: “What does the passage say about neuron inputs?”",
  "worked_example": "Model a basic answer using one quoted source statement. Start with this source evidence: “An artificial neuron receives input values. Each input is multiplied by a weight.” Then restate only what it says in your own words (source_text:passage_1).",
  "practice_question": "According to source_text:passage_1, what is one idea stated in this passage? Restate it and point to the supporting phrase.",
  "hint": "Point to a short phrase in the retrieved source. Look at: “An artificial neuron receives input values. Each input is multiplied by a weight.”",
  "retrieved_passages": [
    {
      "source_reference": "source_text:passage_1",
      "text": "An artificial neuron receives input values. Each input is multiplied by a weight.",
      "relevance_score": 2.0
    }
  ],
  "generation_mode": "deterministic_template"
}
```

Run the API from `learner_model/` with
`python -m uvicorn src.api.main:app --host 127.0.0.1 --port 8000`, then call
`http://127.0.0.1:8000/content/generate`.
