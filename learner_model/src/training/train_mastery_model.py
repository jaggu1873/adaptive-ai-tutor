"""Reproducibly train and evaluate the learner mastery ANN."""

from __future__ import annotations

import json
import os
import random
import sys
from pathlib import Path
from typing import Any

os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import torch
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from torch.utils.data import DataLoader, TensorDataset


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.models.mastery_model import LearnerMasteryANN


DATA_DIR = PROJECT_ROOT / "data" / "processed" / "dataset_splits"
MODEL_DIR = PROJECT_ROOT / "models"
EVALUATION_DIR = PROJECT_ROOT / "evaluation"

DATASET_FILES = {
    "train": "train_dataset.csv",
    "validation": "validation_dataset.csv",
    "test": "test_dataset.csv",
}

FEATURE_COLUMNS = [
    "diagnostic_accuracy",
    "practice_accuracy",
    "avg_confidence",
    "confidence_calibration_error",
    "explain_back_score",
    "misconception_rate",
    "independent_attempt_rate",
    "hint_usage_rate",
    "independent_retry_success",
    "retry_observation_available",
]
TARGET_COLUMN = "reference_mastery"
CONCEPT_MAPPING = {
    "activation_function": 0,
    "artificial_neuron": 1,
    "backpropagation": 2,
}

SEED = 42
BATCH_SIZE = 32
LEARNING_RATE = 0.001
MAX_EPOCHS = 150
PATIENCE = 15
INPUT_SIZE = len(FEATURE_COLUMNS) + len(CONCEPT_MAPPING)


def set_random_seed(seed: int) -> None:
    """Set random generators and deterministic backend options."""
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)

    torch.use_deterministic_algorithms(True)
    if torch.backends.cudnn.is_available():
        torch.backends.cudnn.deterministic = True
        torch.backends.cudnn.benchmark = False


def load_and_validate_datasets() -> dict[str, pd.DataFrame]:
    """Load all splits and reject malformed, unexpected, or invalid data."""
    datasets: dict[str, pd.DataFrame] = {}
    expected_columns = {
        "student_id",
        "concept_id",
        TARGET_COLUMN,
        *FEATURE_COLUMNS,
    }

    for split, filename in DATASET_FILES.items():
        path = DATA_DIR / filename
        if not path.is_file():
            raise FileNotFoundError(
                f"Required {split} dataset was not found: {path}"
            )

        try:
            frame = pd.read_csv(path)
        except (pd.errors.EmptyDataError, pd.errors.ParserError) as error:
            raise ValueError(f"Could not read {split} dataset {path}: {error}") from error

        if not frame.columns.is_unique:
            raise ValueError(f"{split} dataset contains duplicate column names.")

        actual_columns = set(frame.columns)
        missing_columns = expected_columns - actual_columns
        unexpected_columns = actual_columns - expected_columns
        if missing_columns or unexpected_columns:
            details = []
            if missing_columns:
                details.append(f"missing columns: {sorted(missing_columns)}")
            if unexpected_columns:
                details.append(f"unexpected columns: {sorted(unexpected_columns)}")
            raise ValueError(f"Invalid columns in {split} dataset: {'; '.join(details)}")

        if frame.empty:
            raise ValueError(f"{split} dataset contains no rows.")
        if frame[["student_id", "concept_id"]].isna().any().any():
            raise ValueError(f"{split} dataset has missing student_id or concept_id values.")
        if frame["student_id"].astype("string").str.strip().eq("").any():
            raise ValueError(f"{split} dataset contains empty student_id values.")
        if frame["concept_id"].astype("string").str.strip().eq("").any():
            raise ValueError(f"{split} dataset contains empty concept_id values.")

        unknown_concepts = set(frame["concept_id"].unique()) - set(CONCEPT_MAPPING)
        if unknown_concepts:
            raise ValueError(
                f"{split} dataset contains unsupported concept_id values: "
                f"{sorted(unknown_concepts)}"
            )
        if frame.duplicated(subset=["student_id", "concept_id"]).any():
            raise ValueError(
                f"{split} dataset contains duplicate student-concept records."
            )

        numeric_columns = [*FEATURE_COLUMNS, TARGET_COLUMN]
        numeric_values = frame[numeric_columns].apply(
            pd.to_numeric, errors="coerce"
        )
        if numeric_values.isna().any().any():
            bad_columns = numeric_values.columns[
                numeric_values.isna().any()
            ].tolist()
            raise ValueError(
                f"{split} dataset has missing or non-numeric values in: "
                f"{bad_columns}"
            )
        if not np.isfinite(numeric_values.to_numpy(dtype=np.float64)).all():
            raise ValueError(f"{split} dataset contains infinite numeric values.")
        if not numeric_values[TARGET_COLUMN].between(0, 1).all():
            raise ValueError(
                f"{split} dataset target {TARGET_COLUMN!r} must be in [0, 1]."
            )

        validated = frame.copy()
        validated[numeric_columns] = numeric_values
        datasets[split] = validated

    return datasets


def make_model_inputs(frame: pd.DataFrame) -> np.ndarray:
    """Combine the unchanged learner features with fixed-order concept one-hot values."""
    learner_features = frame[FEATURE_COLUMNS].to_numpy(dtype=np.float32)
    concept_indices = frame["concept_id"].map(CONCEPT_MAPPING).to_numpy()
    concept_features = np.eye(len(CONCEPT_MAPPING), dtype=np.float32)[
        concept_indices
    ]
    return np.concatenate((learner_features, concept_features), axis=1)


def calculate_metrics(
    targets: np.ndarray, predictions: np.ndarray
) -> dict[str, float]:
    """Calculate the requested regression metrics."""
    return {
        "mae": float(mean_absolute_error(targets, predictions)),
        "rmse": float(np.sqrt(mean_squared_error(targets, predictions))),
        "r2": float(r2_score(targets, predictions)),
    }


def train_model(
    model: LearnerMasteryANN,
    train_inputs: np.ndarray,
    train_targets: np.ndarray,
    validation_inputs: np.ndarray,
    validation_targets: np.ndarray,
    device: torch.device,
) -> tuple[LearnerMasteryANN, list[dict[str, float]], int, float, bool]:
    """Train with validation-loss early stopping and restore the best weights."""
    generator = torch.Generator()
    generator.manual_seed(SEED)
    train_loader = DataLoader(
        TensorDataset(
            torch.from_numpy(train_inputs),
            torch.from_numpy(train_targets.reshape(-1, 1)),
        ),
        batch_size=BATCH_SIZE,
        shuffle=True,
        generator=generator,
        num_workers=0,
    )
    validation_x = torch.from_numpy(validation_inputs).to(device)
    validation_y = torch.from_numpy(validation_targets.reshape(-1, 1)).to(device)

    model.to(device)
    optimizer = torch.optim.Adam(model.parameters(), lr=LEARNING_RATE)
    loss_function = torch.nn.MSELoss()
    history: list[dict[str, float]] = []
    best_loss = float("inf")
    best_epoch = 0
    best_state: dict[str, torch.Tensor] | None = None
    epochs_without_improvement = 0
    stopped_early = False

    for epoch in range(1, MAX_EPOCHS + 1):
        model.train()
        total_train_loss = 0.0
        for batch_inputs, batch_targets in train_loader:
            batch_inputs = batch_inputs.to(device)
            batch_targets = batch_targets.to(device)

            optimizer.zero_grad(set_to_none=True)
            predictions = model(batch_inputs)
            loss = loss_function(predictions, batch_targets)
            loss.backward()
            optimizer.step()
            total_train_loss += loss.item() * len(batch_inputs)

        train_loss = total_train_loss / len(train_inputs)
        model.eval()
        with torch.no_grad():
            validation_loss = loss_function(
                model(validation_x), validation_y
            ).item()

        history.append(
            {"epoch": epoch, "train_loss": train_loss, "validation_loss": validation_loss}
        )
        improved = validation_loss < best_loss
        if improved:
            best_loss = validation_loss
            best_epoch = epoch
            best_state = {
                name: tensor.detach().cpu().clone()
                for name, tensor in model.state_dict().items()
            }
            epochs_without_improvement = 0
        else:
            epochs_without_improvement += 1

        status = " [best]" if improved else ""
        print(
            f"Epoch {epoch:03d}/{MAX_EPOCHS} - "
            f"train_loss: {train_loss:.6f} - "
            f"validation_loss: {validation_loss:.6f}{status}"
        )

        if epochs_without_improvement >= PATIENCE:
            stopped_early = True
            print(
                f"Early stopping at epoch {epoch}: validation loss did not "
                f"improve for {PATIENCE} consecutive epochs. "
                f"Best epoch: {best_epoch} (validation loss {best_loss:.6f})."
            )
            break

    if best_state is None:
        raise RuntimeError("Training completed without producing a model checkpoint.")

    model.load_state_dict(best_state)
    model.eval()
    if not stopped_early:
        print(
            f"Maximum epoch count reached ({MAX_EPOCHS}). "
            f"Restored best epoch {best_epoch} "
            f"(validation loss {best_loss:.6f})."
        )

    return model, history, best_epoch, best_loss, stopped_early


def plot_loss_history(history: list[dict[str, float]], output_path: Path) -> None:
    """Save training and validation loss curves."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    epochs = [int(item["epoch"]) for item in history]
    train_losses = [item["train_loss"] for item in history]
    validation_losses = [item["validation_loss"] for item in history]

    figure, axis = plt.subplots(figsize=(8, 5))
    axis.plot(epochs, train_losses, label="Training loss")
    axis.plot(epochs, validation_losses, label="Validation loss")
    axis.set(title="Learner Mastery ANN Loss", xlabel="Epoch", ylabel="MSE loss")
    axis.grid(True, alpha=0.3)
    axis.legend()
    figure.tight_layout()
    figure.savefig(output_path, dpi=150)
    plt.close(figure)


def print_metrics_comparison(metrics: dict[str, dict[str, float]]) -> None:
    """Print a compact, consistent test metrics table."""
    print("\nTEST SET METRICS")
    print("----------------")
    print(f"{'Model':<28} {'MAE':>10} {'RMSE':>10} {'R2':>10}")
    for model_name, scores in metrics.items():
        print(
            f"{model_name:<28} "
            f"{scores['mae']:>10.4f} "
            f"{scores['rmse']:>10.4f} "
            f"{scores['r2']:>10.4f}"
        )


def main() -> None:
    set_random_seed(SEED)
    datasets = load_and_validate_datasets()

    train_frame = datasets["train"]
    validation_frame = datasets["validation"]
    test_frame = datasets["test"]

    for split, frame in datasets.items():
        if len(frame) < 2:
            raise ValueError(
                f"{split} dataset needs at least two rows to calculate R²."
            )

    train_inputs = make_model_inputs(train_frame)
    validation_inputs = make_model_inputs(validation_frame)
    test_inputs = make_model_inputs(test_frame)
    train_targets = train_frame[TARGET_COLUMN].to_numpy(dtype=np.float32)
    validation_targets = validation_frame[TARGET_COLUMN].to_numpy(dtype=np.float32)
    test_targets = test_frame[TARGET_COLUMN].to_numpy(dtype=np.float32)

    for split, inputs in (
        ("train", train_inputs),
        ("validation", validation_inputs),
        ("test", test_inputs),
    ):
        if inputs.shape[1] != INPUT_SIZE:
            raise ValueError(
                f"{split} model input has {inputs.shape[1]} columns; "
                f"expected {INPUT_SIZE}."
            )

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"Training device: {device}")
    print(f"Training rows: {len(train_frame)}")
    print(f"Validation rows: {len(validation_frame)}")
    print(f"Test rows: {len(test_frame)} (reserved until model selection)")

    model = LearnerMasteryANN(input_size=INPUT_SIZE)
    model, history, best_epoch, best_validation_loss, stopped_early = train_model(
        model,
        train_inputs,
        train_targets,
        validation_inputs,
        validation_targets,
        device,
    )

    # Fit baselines only after ANN selection; neither baseline uses validation or test.
    training_mean = float(train_targets.mean())
    linear_regression = LinearRegression()
    linear_regression.fit(train_inputs, train_targets)

    with torch.no_grad():
        ann_predictions = (
            model(torch.from_numpy(test_inputs).to(device))
            .squeeze(1)
            .cpu()
            .numpy()
        )
    mean_predictions = np.full_like(test_targets, training_mean)
    linear_predictions = linear_regression.predict(test_inputs)
    test_metrics = {
        "LearnerMasteryANN": calculate_metrics(test_targets, ann_predictions),
        "Training-target mean": calculate_metrics(test_targets, mean_predictions),
        "LinearRegression": calculate_metrics(test_targets, linear_predictions),
    }
    print_metrics_comparison(test_metrics)

    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    model_path = MODEL_DIR / "learner_mastery_ann_state_dict.pt"
    metadata_path = MODEL_DIR / "learner_mastery_ann_metadata.json"
    plot_path = EVALUATION_DIR / "training_validation_loss.png"

    cpu_state = {
        name: tensor.detach().cpu()
        for name, tensor in model.state_dict().items()
    }
    torch.save(cpu_state, model_path)
    plot_loss_history(history, plot_path)

    metadata: dict[str, Any] = {
        "model": "LearnerMasteryANN",
        "architecture": {
            "input_size": INPUT_SIZE,
            "layers": [
                {"type": "Linear", "in_features": INPUT_SIZE, "out_features": 32},
                {"type": "ReLU"},
                {"type": "Dropout", "p": 0.15},
                {"type": "Linear", "in_features": 32, "out_features": 16},
                {"type": "ReLU"},
                {"type": "Linear", "in_features": 16, "out_features": 1},
                {"type": "Sigmoid"},
            ],
        },
        "feature_order": FEATURE_COLUMNS,
        "concept_mapping": CONCEPT_MAPPING,
        "seed": SEED,
        "training": {
            "optimizer": "Adam",
            "loss": "MSELoss",
            "learning_rate": LEARNING_RATE,
            "batch_size": BATCH_SIZE,
            "max_epochs": MAX_EPOCHS,
            "patience": PATIENCE,
            "epochs_ran": len(history),
            "best_epoch": best_epoch,
            "best_validation_loss": best_validation_loss,
            "stopped_early": stopped_early,
            "device": str(device),
            "training_target_mean": training_mean,
        },
        "test_metrics": test_metrics,
    }
    with metadata_path.open("w", encoding="utf-8") as metadata_file:
        json.dump(metadata, metadata_file, indent=2, allow_nan=False)
        metadata_file.write("\n")

    print("\nSAVED ARTIFACTS")
    print("---------------")
    print(f"Best ANN state_dict: {model_path}")
    print(f"Metadata: {metadata_path}")
    print(f"Loss plot: {plot_path}")


if __name__ == "__main__":
    main()