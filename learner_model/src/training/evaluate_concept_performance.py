"""Evaluate the saved mastery ANN and baselines by concept."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import torch
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.models.mastery_model import LearnerMasteryANN


DATA_DIR = PROJECT_ROOT / "data" / "processed" / "dataset_splits"
MODEL_DIR = PROJECT_ROOT / "models"
TARGET_COLUMN = "reference_mastery"
DATASET_FILES = {
    "train": "train_dataset.csv",
    "test": "test_dataset.csv",
}
METADATA_FILE = MODEL_DIR / "learner_mastery_ann_metadata.json"
STATE_DICT_FILE = MODEL_DIR / "learner_mastery_ann_state_dict.pt"


def load_metadata() -> tuple[list[str], dict[str, int], int]:
    """Load and validate feature order, concept mapping, and model input size."""
    if not METADATA_FILE.is_file():
        raise FileNotFoundError(f"Model metadata not found: {METADATA_FILE}")

    try:
        with METADATA_FILE.open("r", encoding="utf-8") as metadata_file:
            metadata: Any = json.load(metadata_file)
    except json.JSONDecodeError as error:
        raise ValueError(f"Invalid model metadata JSON: {error}") from error

    if not isinstance(metadata, dict):
        raise ValueError("Model metadata must be a JSON object.")

    feature_order = metadata.get("feature_order")
    if (
        not isinstance(feature_order, list)
        or len(feature_order) != 10
        or not all(isinstance(feature, str) for feature in feature_order)
        or len(set(feature_order)) != len(feature_order)
    ):
        raise ValueError(
            "Model metadata must contain 10 unique feature names in feature_order."
        )
    forbidden_features = {"student_id", "concept_id", TARGET_COLUMN}
    if forbidden_features.intersection(feature_order):
        raise ValueError(
            "Model feature_order must not include student_id, concept_id, "
            "or the target."
        )

    raw_mapping = metadata.get("concept_mapping")
    if not isinstance(raw_mapping, dict) or len(raw_mapping) != 3:
        raise ValueError(
            "Model metadata must contain a three-category concept_mapping."
        )
    if not all(
        isinstance(concept, str) and type(index) is int
        for concept, index in raw_mapping.items()
    ):
        raise ValueError(
            "Concept mapping must map concept names to integer one-hot indexes."
        )
    concept_mapping = dict(raw_mapping)
    if sorted(concept_mapping.values()) != list(range(len(concept_mapping))):
        raise ValueError(
            "Concept mapping indexes must be unique and contiguous from zero."
        )

    architecture = metadata.get("architecture")
    input_size = architecture.get("input_size") if isinstance(architecture, dict) else None
    expected_input_size = len(feature_order) + len(concept_mapping)
    if type(input_size) is not int or input_size != expected_input_size:
        raise ValueError(
            "Saved architecture input_size must equal the feature count plus "
            f"the concept count ({expected_input_size}); got {input_size!r}."
        )

    return feature_order, concept_mapping, input_size


def load_and_validate_datasets(
    feature_order: list[str], concept_mapping: dict[str, int]
) -> dict[str, pd.DataFrame]:
    """Read train and test splits and validate the ANN and metric inputs."""
    datasets: dict[str, pd.DataFrame] = {}
    expected_columns = {
        "student_id",
        "concept_id",
        TARGET_COLUMN,
        *feature_order,
    }

    for split, filename in DATASET_FILES.items():
        path = DATA_DIR / filename
        if not path.is_file():
            raise FileNotFoundError(f"Required {split} dataset not found: {path}")

        try:
            frame = pd.read_csv(path)
        except (pd.errors.EmptyDataError, pd.errors.ParserError) as error:
            raise ValueError(
                f"Could not read {split} dataset {path}: {error}"
            ) from error

        if not frame.columns.is_unique:
            raise ValueError(f"{split} dataset contains duplicate column names.")
        if frame.empty:
            raise ValueError(f"{split} dataset contains no rows.")

        actual_columns = set(frame.columns)
        missing_columns = expected_columns - actual_columns
        unexpected_columns = actual_columns - expected_columns
        if missing_columns or unexpected_columns:
            details = []
            if missing_columns:
                details.append(f"missing columns: {sorted(missing_columns)}")
            if unexpected_columns:
                details.append(f"unexpected columns: {sorted(unexpected_columns)}")
            raise ValueError(
                f"Invalid columns in {split} dataset: {'; '.join(details)}"
            )

        if frame[["student_id", "concept_id"]].isna().any().any():
            raise ValueError(
                f"{split} dataset has missing student_id or concept_id values."
            )
        if frame["student_id"].astype("string").str.strip().eq("").any():
            raise ValueError(f"{split} dataset contains empty student_id values.")

        unknown_concepts = set(frame["concept_id"].unique()) - set(concept_mapping)
        if unknown_concepts:
            raise ValueError(
                f"{split} dataset contains concepts absent from model metadata: "
                f"{sorted(unknown_concepts)}"
            )
        if frame.duplicated(subset=["student_id", "concept_id"]).any():
            raise ValueError(
                f"{split} dataset contains duplicate student-concept records."
            )

        numeric_columns = [*feature_order, TARGET_COLUMN]
        numeric_values = frame[numeric_columns].apply(
            pd.to_numeric, errors="coerce"
        )
        if numeric_values.isna().any().any():
            invalid_columns = numeric_values.columns[
                numeric_values.isna().any()
            ].tolist()
            raise ValueError(
                f"{split} dataset has missing or non-numeric values in: "
                f"{invalid_columns}"
            )
        if not np.isfinite(numeric_values.to_numpy(dtype=np.float64)).all():
            raise ValueError(f"{split} dataset contains infinite numeric values.")
        if not numeric_values[TARGET_COLUMN].between(0, 1).all():
            raise ValueError(
                f"{split} target {TARGET_COLUMN!r} must be in [0, 1]."
            )

        validated = frame.copy()
        validated[numeric_columns] = numeric_values
        datasets[split] = validated

    for concept in concept_mapping:
        for split, frame in datasets.items():
            if not frame["concept_id"].eq(concept).any():
                raise ValueError(
                    f"No rows for concept {concept!r} in the {split} dataset."
                )

    return datasets


def make_model_inputs(
    frame: pd.DataFrame,
    feature_order: list[str],
    concept_mapping: dict[str, int],
    input_size: int,
    split_name: str,
) -> np.ndarray:
    """Append metadata-ordered one-hot concepts to the original learner features."""
    learner_features = frame[feature_order].to_numpy(dtype=np.float32)
    concept_indexes = frame["concept_id"].map(concept_mapping).to_numpy()
    concept_features = np.eye(len(concept_mapping), dtype=np.float32)[
        concept_indexes
    ]
    model_inputs = np.concatenate((learner_features, concept_features), axis=1)
    if model_inputs.shape[1] != input_size:
        raise ValueError(
            f"{split_name} inputs have {model_inputs.shape[1]} columns, "
            f"but the saved model expects {input_size}."
        )
    if not np.isfinite(model_inputs).all():
        raise ValueError(
            f"{split_name} model inputs are not finite after float32 conversion."
        )
    return model_inputs


def calculate_metrics(
    targets: np.ndarray, predictions: np.ndarray
) -> dict[str, float]:
    """Calculate regression metrics for a set of predictions."""
    return {
        "mae": float(mean_absolute_error(targets, predictions)),
        "rmse": float(np.sqrt(mean_squared_error(targets, predictions))),
        "r2": float(r2_score(targets, predictions)),
    }


def print_metrics_table(
    title: str,
    row_count: int,
    metrics: dict[str, dict[str, float]],
) -> None:
    """Print a metrics comparison with a common layout."""
    print(f"\n{title} (rows: {row_count})")
    print("-" * (len(title) + len(str(row_count)) + 9))
    print(f"{'Model':<25} {'MAE':>10} {'RMSE':>10} {'R2':>10}")
    for model_name, scores in metrics.items():
        print(
            f"{model_name:<25} "
            f"{scores['mae']:>10.4f} "
            f"{scores['rmse']:>10.4f} "
            f"{scores['r2']:>10.4f}"
        )


def main() -> None:
    if not STATE_DICT_FILE.is_file():
        raise FileNotFoundError(f"ANN state_dict not found: {STATE_DICT_FILE}")

    feature_order, concept_mapping, input_size = load_metadata()
    datasets = load_and_validate_datasets(feature_order, concept_mapping)

    train_frame = datasets["train"]
    test_frame = datasets["test"]
    train_inputs = make_model_inputs(
        train_frame, feature_order, concept_mapping, input_size, "Training"
    )
    test_inputs = make_model_inputs(
        test_frame, feature_order, concept_mapping, input_size, "Test"
    )
    train_targets = train_frame[TARGET_COLUMN].to_numpy(dtype=np.float32)
    test_targets = test_frame[TARGET_COLUMN].to_numpy(dtype=np.float32)

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = LearnerMasteryANN(input_size=input_size)
    try:
        state_dict = torch.load(
            STATE_DICT_FILE, map_location="cpu", weights_only=True
        )
        model.load_state_dict(state_dict)
    except (RuntimeError, TypeError, OSError) as error:
        raise ValueError(
            "Could not load the saved state_dict into LearnerMasteryANN. "
            "Check that the checkpoint matches the current model architecture."
        ) from error

    first_linear = next(
        (layer for layer in model.modules() if isinstance(layer, torch.nn.Linear)),
        None,
    )
    if first_linear is None or first_linear.in_features != input_size:
        actual_input_size = (
            first_linear.in_features if first_linear is not None else "unknown"
        )
        raise ValueError(
            f"Model input dimension is {actual_input_size}; metadata specifies "
            f"{input_size}."
        )

    model.to(device)
    model.eval()
    with torch.no_grad():
        ann_predictions = (
            model(torch.from_numpy(test_inputs).to(device))
            .squeeze(1)
            .cpu()
            .numpy()
        )
    if not np.isfinite(ann_predictions).all():
        raise ValueError("ANN produced non-finite test predictions.")

    # Fit the regression baseline only with training rows.
    linear_regression = LinearRegression()
    linear_regression.fit(train_inputs, train_targets)
    linear_predictions = linear_regression.predict(test_inputs)

    training_mean = float(train_targets.mean())
    mean_predictions = np.full(test_targets.shape, training_mean, dtype=np.float32)

    predictions = {
        "LearnerMasteryANN": ann_predictions,
        "LinearRegression": linear_predictions,
        "Training-target mean": mean_predictions,
    }

    print(f"Evaluation device: {device}")
    for concept in sorted(concept_mapping, key=concept_mapping.get):
        concept_mask = test_frame["concept_id"].eq(concept).to_numpy()
        concept_targets = test_targets[concept_mask]
        if len(concept_targets) < 2:
            raise ValueError(
                f"Concept {concept!r} has fewer than two test rows; R2 is undefined."
            )
        concept_metrics = {
            model_name: calculate_metrics(
                concept_targets, model_predictions[concept_mask]
            )
            for model_name, model_predictions in predictions.items()
        }
        print_metrics_table(
            f"Concept: {concept}",
            len(concept_targets),
            concept_metrics,
        )

    overall_metrics = {
        model_name: calculate_metrics(test_targets, model_predictions)
        for model_name, model_predictions in predictions.items()
    }
    print_metrics_table("Overall test metrics", len(test_targets), overall_metrics)


if __name__ == "__main__":
    main()
