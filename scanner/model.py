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
        self.align_staff = True
        self.encoder = nn.Sequential(
            nn.Conv2d(1, 16, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2),
            nn.Conv2d(16, 32, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2),
            nn.Conv2d(32, 48, 3, padding=1), nn.ReLU(), nn.MaxPool2d((2, 1)),
        )
        # Keep vertical position, since pitch is encoded by height on the staff.
        self.recurrent = nn.LSTM(48 * (HEIGHT // 8), 96, batch_first=True,
                                 bidirectional=True)
        self.classifier = nn.Linear(192, len(VOCAB))
        self.dropout = nn.Dropout(.10)

    def forward(self, images: torch.Tensor, widths: torch.Tensor) -> torch.Tensor:
        # A padded convolution can put nonzero activations on the paper beyond
        # a short crop. Mask after pooling so the next layer sees its true edge,
        # just as it does when the editor scans a single image.
        features = images
        valid = widths.to(images.device)
        for layer in self.encoder:
            features = layer(features)
            if isinstance(layer, nn.MaxPool2d):
                if layer.kernel_size == 2:
                    valid = valid // 2
                columns = torch.arange(features.size(-1), device=images.device)
                features = features.masked_fill(columns[None, None, None, :] >= valid[:, None, None, None], 0)
        features = features.permute(0, 3, 1, 2).flatten(start_dim=2)
        # Packing prevents the backward LSTM from consuming blank batch padding.
        lengths = output_lengths(widths).cpu()
        packed = pack_padded_sequence(features, lengths, batch_first=True, enforce_sorted=False)
        states, _ = self.recurrent(packed)
        sequence, _ = pad_packed_sequence(states, batch_first=True)
        return self.classifier(self.dropout(sequence)).log_softmax(dim=-1).transpose(0, 1).contiguous()
