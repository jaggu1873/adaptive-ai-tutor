
import torch
import torch.nn as nn


class LearnerMasteryANN(nn.Module):
    """
    Predicts concept-wise learner mastery from learner and concept features.

    The default input is 10 learner features and 3 one-hot concept features.
    Returns a mastery score between 0 and 1.
    """

    def __init__(self, input_size=13):
        super().__init__()

        self.network = nn.Sequential(
            nn.Linear(input_size, 8),
            nn.ReLU(),
            nn.Linear(8, 1),
            nn.Sigmoid()
        )

    def forward(self, x):
        return self.network(x)
