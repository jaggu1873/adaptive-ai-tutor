# Learner Mastery Prediction API

This standalone FastAPI service loads the trained ANN, metadata, and saved
training preprocessor once during application startup. The dataset split CSVs
contain scaled values. Clients send the original normalized feature values
(each from `0` to `1`); the service applies the saved median imputer and
`StandardScaler` before inference. Missing values are rejected and are never
replaced with zero.

## Run

From the `learner_model/` directory, install dependencies and start the server:

```powershell
python -m pip install -r requirements.txt
python -m uvicorn src.api.main:app --host 127.0.0.1 --port 8000
```

Interactive API documentation is available at `http://127.0.0.1:8000/docs`.

## Health check

```powershell
curl.exe http://127.0.0.1:8000/health
```

## Predict

```powershell
curl.exe -X POST http://127.0.0.1:8000/predict `
  -H "Content-Type: application/json" `
  -d '{"student_id":"demo_student_01","concept_id":"activation_function","diagnostic_accuracy":0.7,"practice_accuracy":0.8,"avg_confidence":0.65,"confidence_calibration_error":0.2,"explain_back_score":0.75,"misconception_rate":0.1,"independent_attempt_rate":0.8,"hint_usage_rate":0.2,"independent_retry_success":0.6,"retry_observation_available":1}'
```

Supported concepts are `activation_function`, `artificial_neuron`, and
`backpropagation`. Every named feature is required. Unknown fields, missing
values, non-finite numbers, and feature values outside `[0, 1]` are rejected.
The three concept one-hot values are constructed from the saved metadata.

Example response:

```json
{
  "student_id": "demo_student_01",
  "concept_id": "activation_function",
  "mastery_score": 0.63,
  "mastery_percentage": 63.0,
  "model": "LearnerMasteryANN"
}
```

## Recommend an intervention

`POST /recommend` accepts the same request as `/predict`. The API runs the
existing ANN locally, then applies the configurable, rule-based policy in
`src/policy/adaptive_policy.py`. Initial mastery cutoffs are pedagogical
choices for demonstration and are not scientifically validated. Misconception
and independence evidence can refine the advice without changing the primary
mastery category.

```powershell
curl.exe -X POST http://127.0.0.1:8000/recommend `
  -H "Content-Type: application/json" `
  -d '{"student_id":"demo_student_01","concept_id":"activation_function","diagnostic_accuracy":0.7,"practice_accuracy":0.8,"avg_confidence":0.65,"confidence_calibration_error":0.2,"explain_back_score":0.75,"misconception_rate":0.1,"independent_attempt_rate":0.8,"hint_usage_rate":0.2,"independent_retry_success":0.6,"retry_observation_available":1}'
```

The response includes the predicted mastery score and percentage, intervention
category, recommended action, reason, suggested activity, and next step.

## Tests

From `learner_model/`:

```powershell
python -m pytest tests/test_api.py -q
```
