# ANN Model Development and Evaluation

## Objective

Predict concept-wise learner mastery scores in the range [0, 1].

## Model and inputs

The `LearnerMasteryANN` uses a compact **13 → 8 → 1** architecture: a ReLU
hidden layer and a Sigmoid output layer. Its inputs are 10 scaled learner
features and a 3-value one-hot encoding of the concept:

`diagnostic_accuracy`, `practice_accuracy`, `avg_confidence`,
`confidence_calibration_error`, `explain_back_score`, `misconception_rate`,
`independent_attempt_rate`, `hint_usage_rate`, `independent_retry_success`,
`retry_observation_available`.

## Training configuration and result

| Setting | Value |
|---|---:|
| Optimizer | Adam |
| Learning rate | 0.001 |
| Loss | MSELoss |
| Batch size | 32 |
| Maximum epochs | 150 |
| Early-stopping patience | 15 |
| Random seed | 42 |

Early stopping selected the checkpoint from **epoch 25**, with validation MSE
**0.048791**, and stopped training at **epoch 40**.

## Overall test results

| Model | MAE | RMSE | R² |
|---|---:|---:|---:|
| LearnerMasteryANN | 0.1710 | 0.2100 | 0.2674 |
| LinearRegression | 0.1712 | 0.2095 | 0.2713 |
| Training-target mean | 0.2036 | 0.2457 | -0.0026 |

## Concept-wise test results

### activation_function (150 rows)

| Model | MAE | RMSE | R² |
|---|---:|---:|---:|
| LearnerMasteryANN | 0.1820 | 0.2244 | 0.2075 |
| LinearRegression | 0.1847 | 0.2272 | 0.1872 |
| Training-target mean | 0.2093 | 0.2529 | -0.0069 |

### artificial_neuron (150 rows)

| Model | MAE | RMSE | R² |
|---|---:|---:|---:|
| LearnerMasteryANN | 0.1657 | 0.2029 | 0.2898 |
| LinearRegression | 0.1646 | 0.2008 | 0.3047 |
| Training-target mean | 0.1970 | 0.2409 | -0.0013 |

### backpropagation (150 rows)

| Model | MAE | RMSE | R² |
|---|---:|---:|---:|
| LearnerMasteryANN | 0.1654 | 0.2020 | 0.3086 |
| LinearRegression | 0.1642 | 0.1993 | 0.3275 |
| Training-target mean | 0.2047 | 0.2431 | -0.0010 |

## Model selection rationale

The smaller ANN is the primary project model because it satisfies the
concept-wise mastery prediction objective and performs competitively with the
linear baseline. It does **not** outperform LinearRegression overall:
LinearRegression has slightly lower RMSE and higher R², while the ANN has
slightly lower MAE.

## Limitations

The dataset is synthetic, and the reference mastery target is synthetic.
Performance has not been validated with real students. Future work should
evaluate the model on real-world learner data and assess its reliability across
students and concepts.

## Saved artifacts

- [ANN state dictionary](../models/learner_mastery_ann_state_dict.pt)
- [Model metadata](../models/learner_mastery_ann_metadata.json)
- [Training/validation loss graph](../evaluation/training_validation_loss.png)
- [Training pipeline](../src/training/train_mastery_model.py)
- [Concept evaluation script](../src/training/evaluate_concept_performance.py)
