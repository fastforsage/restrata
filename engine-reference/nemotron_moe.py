"""Scalar Nemotron-H Lightning MoE reference; not an inference backend.

Reference: llama.cpp b580dc116e822c85138c7dfcfc396ec60645cb23,
  src/models/nemotron-h.cpp and src/llama-graph.cpp.
Implements the no-latent, single-group, unbiased-weight Lightning MoE subset.
Python float uses double precision: this is not a bit-exact GPU oracle.
"""
import math

_F16_MIN_NORMAL = 6.103515625e-5


def route(logits, selection_bias, top_k, scale=2.5):
    """Select on sigmoid(logits)+bias, but weight using unbiased sigmoid."""
    if not logits or len(logits) != len(selection_bias):
        raise ValueError('router lengths differ or are empty')
    if type(top_k) is not int or not 1 <= top_k <= len(logits):
        raise ValueError('invalid top_k')
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError('invalid scale')
    if any(not math.isfinite(x) for x in [*logits, *selection_bias]):
        raise ValueError('non-finite router input')
    def sigmoid(x):
        if x >= 0:
            return 1.0 / (1.0 + math.exp(-x))
        z = math.exp(x)
        return z / (1.0 + z)
    probabilities = [sigmoid(x) for x in logits]
    scores = [p + b for p, b in zip(probabilities, selection_bias)]
    # Equal-score ordering in ggml is backend-dependent; reject to avoid a
    # false claim of parity at the selection boundary.
    indices = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
    if top_k < len(indices) and scores[indices[top_k - 1]] == scores[indices[top_k]]:
        raise ValueError('ambiguous top-k boundary')
    chosen = indices[:top_k]
    denominator = max(sum(probabilities[i] for i in chosen), _F16_MIN_NORMAL)
    return [(i, probabilities[i] / denominator * scale) for i in chosen]


def expert(x, up, down):
    """Ungated down(relu(up(x))**2); matrices are row-major Python lists."""
    if not x or not up or any(len(row) != len(x) for row in up):
        raise ValueError('bad up matrix')
    if not down or any(len(row) != len(up) for row in down):
        raise ValueError('bad down matrix')
    if any(not math.isfinite(v) for v in [*x, *(v for row in up for v in row),
                                          *(v for row in down for v in row)]):
        raise ValueError('non-finite expert input')
    hidden = [max(0.0, sum(a * b for a, b in zip(row, x))) ** 2 for row in up]
    return [sum(a * b for a, b in zip(row, hidden)) for row in down]


def forward(x, logits, selection_bias, routed, shared, top_k, scale=2.5):
    """One normalized Lightning MoE input: weighted routed + unweighted shared."""
    if len(routed) != len(logits):
        raise ValueError('expert count mismatch')
    out = expert(x, *shared)
    if len(out) != len(x):
        raise ValueError('shared output dimension mismatch')
    selected = route(logits, selection_bias, top_k, scale)
    for index, weight in selected:
        value = expert(x, *routed[index])
        if len(value) != len(out):
            raise ValueError('routed output dimension mismatch')
        out = [a + weight * b for a, b in zip(out, value)]
    return out
