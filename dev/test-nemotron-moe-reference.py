#!/usr/bin/env python3
"""Synthetic scalar tests; no real GGUF, HIP, tokenizer or model inference."""
import importlib.util
import math
from pathlib import Path
import unittest

path = Path(__file__).resolve().parents[1] / 'engine-reference/nemotron_moe.py'
spec = importlib.util.spec_from_file_location('nemotron_moe', path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class ReferenceTest(unittest.TestCase):
    def test_bias_only_changes_selection_not_weight(self):
        # Expert 0 wins thanks to bias, even though its sigmoid is smaller.
        got = m.route([0.0, math.log(3), -3], [0.4, 0, 0], 2)
        self.assertEqual([x[0] for x in got], [0, 1])
        self.assertAlmostEqual(got[0][1], 1.0)
        self.assertAlmostEqual(got[1][1], 1.5)

    def test_ungated_relu_squared(self):
        self.assertEqual(m.expert([2, -1], [[1, 0], [0, 2]], [[3, 5], [-1, 3]]), [12, -4])

    def test_shared_not_scaled(self):
        routed = [([[1]], [[2]]), ([[1]], [[3]])]
        shared = ([[1]], [[5]])
        result = m.forward([2], [0, 1], [0, 0], routed, shared, 1)
        self.assertEqual(result, [50.0])  # shared=20; routed=2.5*12

    def test_low_weights_clamped(self):
        got = m.route([-1000, -1001], [1, 0], 1)
        self.assertEqual(got[0][1], 0)

    def test_reject_invalid_and_ambiguous(self):
        for args in [([], [], 1), ([0], [], 1), ([0], [0], 0), ([float('nan')], [0], 1),
                     ([0, 0], [0, 0], 1)]:
            with self.assertRaises(ValueError): m.route(*args)
        with self.assertRaises(ValueError): m.expert([1], [[1, 2]], [[1]])
        with self.assertRaises(ValueError): m.forward([1], [1], [0], [], ([[1]], [[1]]), 1)

if __name__ == '__main__': unittest.main()
