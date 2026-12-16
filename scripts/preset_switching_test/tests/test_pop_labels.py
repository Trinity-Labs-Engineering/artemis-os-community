import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit_pop_labels import read_labels, verdict


class PopLabelAuditTests(unittest.TestCase):
    table = """
| | 1 | 2 | 3 | 4 | 5 |
| --- | --- | --- | --- | --- | --- |
| 1 | - | 0 | 0 | 0 | 1 |
| 2 | 1 | - | 1 | 1 | 1 |
| 3 | 1 | 0 | - | 0 | 1 |
| 4 | 1 | 1 | 1 | - | 1 |
| 5 | 1 | 1 | 1 | 1 | - |
"""

    def test_asymmetric_direction_and_complete_labels(self):
        labels = read_labels(self.table)
        self.assertTrue(labels[1, 2])
        self.assertFalse(labels[2, 1])
        self.assertTrue(labels[3, 2])
        self.assertFalse(labels[2, 3])
        self.assertEqual(sum(labels.values()), 15)
        with self.assertRaises(ValueError):
            read_labels(self.table.split("| 5 | 1")[0])

    def test_exact_match_requires_coverage_validity_and_every_repeat(self):
        labels = read_labels(self.table)
        rows = [dict(source=s, target=t, expected=expected,
                     pop_detected=expected, pop_analysis_valid=True)
                for (s, t), expected in labels.items()]
        self.assertTrue(verdict(rows, labels, [])['exact_match'])
        self.assertFalse(verdict([], labels, [])['exact_match'])
        self.assertFalse(verdict(rows[:-1], labels, [])['exact_match'])
        self.assertFalse(verdict(rows, labels, ['input overflow'])['exact_match'])
        invalid = [*rows, {**rows[0], 'pop_analysis_valid': False}]
        self.assertFalse(verdict(invalid, labels, [])['exact_match'])
        mismatch = [*rows, {**rows[0], 'pop_detected': not rows[0]['expected']}]
        self.assertFalse(verdict(mismatch, labels, [])['exact_match'])

    def test_preset_numbers_map_to_jam_slots_and_severe_pops_are_positive(self):
        table = """
| | 6 | 7 | 3 | 4 | 5 |
| --- | --- | --- | --- | --- | --- |
| 6 | - | 1 | 0 | 0 | 1 |
| 7 | 2 | - | 1 | 1 | 1 |
| 3 | 1 | 0 | - | 2 | 2 |
| 4 | 2 | 1 | 1 | - | 0 |
| 5 | 2 | 1 | 2 | 2 | - |
"""
        labels = read_labels(table)
        self.assertEqual(len(labels), 20)
        self.assertTrue(labels[1, 2])  # Analog 6 Post -> Analog 7 Mid
        self.assertTrue(labels[2, 1])
        self.assertFalse(labels[2, 3])
        self.assertFalse(labels[3, 1])
        self.assertEqual(sum(labels.values()), 16)
        with self.assertRaises(ValueError):
            read_labels(table.replace('| | 6 | 7 |', '| | 6 | 6 |'))


if __name__ == '__main__':
    unittest.main()
