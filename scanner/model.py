"""Randomly initialized convolutional / bidirectional recurrent staff reader."""

import torch
from torch import nn
from torch.nn.utils.rnn import pack_padded_sequence, pad_packed_sequence

from .dataset import HEIGHT, HORIZONTAL_STRIDE, VOCAB


MODEL_FORMAT = "staff-crnn-ctc-v1"


def output_lengths(widths: torch.Tensor) -> torch.Tensor:
    # Only the first two pooling layers reduce time (horizontal resolution).
    return widths // HORIZONTAL_STRIDE


class StaffReader(nn.Module):
    def __init__(self):
        super().__init__()
        self.encoder = nn.Sequential(
            nn.Conv2d(1, 16, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2),
            nn.Conv2d(16, 32, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2),
            nn.Conv2d(32, 48, 3, padding=1), nn.ReLU(), nn.MaxPool2d((2, 1)),
        )
        # Keep vertical position, since pitch is encoded by height on the staff.
        self.recurrent = nn.LSTM(48 * (HEIGHT // 8), 96, batch_first=True,
                                 bidirectional=True)
        self.classifier = nn.Linear(192, len(VOCAB))

    def forward(self, images: torch.Tensor, widths: torch.Tensor) -> torch.Tensor:
        features = self.encoder(images).permute(0, 3, 1, 2).flatten(start_dim=2)
        # Packing prevents the backward LSTM from consuming blank batch padding.
        lengths = output_lengths(widths).cpu()
        packed = pack_padded_sequence(features, lengths, batch_first=True, enforce_sorted=False)
        states, _ = self.recurrent(packed)
        sequence, _ = pad_packed_sequence(states, batch_first=True)
        return self.classifier(sequence).log_softmax(dim=-1).transpose(0, 1).contiguous()
