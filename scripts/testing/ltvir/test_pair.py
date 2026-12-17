import unittest

import numpy as np
from pair import smooth
from vir.bank import Bank, Mixing


class PhaseTests(unittest.TestCase):
    def test_circular_and_separate_speed_route_and_lag(self):
        data = np.zeros((8, 2, 3))
        data[0, 0, 1] = 4
        data[7, 1, 0] = 8
        bank = Bank(data, 48000, 24000, layout="stereo", rates=[1, 2])
        smooth(bank)
        expected = np.zeros_like(data)
        expected[:4, 0, 1] = [2, 1, 0, 1]
        expected[4:, 1, 0] = [2, 0, 2, 4]
        np.testing.assert_array_equal(bank.ir, expected)

    def test_basis_is_not_a_phase_axis(self):
        bank = Bank(np.ones((3, 1, 2)), 48000, 24000, mixing=Mixing([2], [2], np.ones((1, 1, 4, 3))))
        with self.assertRaisesRegex(ValueError, "Basis"):
            smooth(bank)
