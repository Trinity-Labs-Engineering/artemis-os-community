import sys
from pathlib import Path
import unittest
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from populate import ordered_state_codes
from relay_tones import FREQUENCIES, analyse, effective_state, evaluate, expected_tags, route_matches, validate_manifest


class ToneCoverageTests(unittest.TestCase):
    def shifted_audio(self, code, ratio):
        t = np.arange(14336) / 48000
        audio = np.zeros((len(t), 7))
        for i, tag in enumerate(expected_tags(code)):
            if tag is not None:
                audio[:, i] = .0075 * np.sin(2 * np.pi * FREQUENCIES[tag] * ratio * t)
        return audio

    def test_common_offset_on_three_observed_l5_to_l4_routes(self):
        for code in ('15432000', '54000130', '54230100'):
            for ratio in (1., .99295, 1.007):
                with self.subTest(code=code, ratio=ratio):
                    measurement = analyse(self.shifted_audio(code, ratio), 48000)
                    self.assertAlmostEqual(measurement['frequency_scale'], ratio, places=4)
                    self.assertAlmostEqual(measurement['tone_dbfs'][3][5], -42.5, places=1)
                    self.assertEqual(evaluate(code, measurement), [])

    def test_offset_requires_agreement_and_is_bounded(self):
        code = '54230100'
        shifted = self.shifted_audio(code, .9929)
        audio = self.shifted_audio(code, 1.)
        audio[:, 3] = shifted[:, 3]
        result = analyse(audio, 48000)
        self.assertEqual(result['frequency_scale'], 1.)
        self.assertTrue(any('l4_send' in e for e in evaluate(code, result)))
        for code, ratio in [('00000000', .993), ('54230100', .98)]:
            self.assertEqual(analyse(self.shifted_audio(code, ratio), 48000)['frequency_scale'], 1.)

    def test_offset_does_not_excuse_faults(self):
        code = '54000130'
        for fault in ('silent', 'weak', 'wrong', 'mixed', 'inactive', 'clipped'):
            with self.subTest(fault=fault):
                audio = self.shifted_audio(code, .993)
                if fault == 'silent':
                    audio[:, 3] = 0
                elif fault == 'weak':
                    audio[:, 3] *= .03
                elif fault == 'wrong':
                    audio[:, 3] = audio[:, 0]
                elif fault == 'mixed':
                    audio[:, 3] += .3 * audio[:, 0]
                elif fault == 'inactive':
                    audio[:, 1] = audio[:, 0]
                else:
                    audio[100, 3] = 1.
                self.assertTrue(evaluate(code, analyse(audio, 48000)))

    def test_all_states_have_unique_observable_signatures(self):
        codes = ordered_state_codes()
        self.assertEqual(len({expected_tags(c) for c in codes}), 647)
        self.assertEqual(sum(sum(x != '0' for x in c) == 5 for c in codes), 240)
        self.assertEqual(expected_tags('12345000')[-2:], expected_tags('21345000')[-2:])
        self.assertNotEqual(expected_tags('12345000'), expected_tags('21345000'))

    def test_bypassed_rev_e_anchors_are_removed_from_readback(self):
        route = {'routeIov': 26, 'routeSlots': 12, 'routeMisc': 128, 'virtualRoute': {'v1': 0, 'v2': 0}}
        self.assertEqual(effective_state(route), '10000000')
        self.assertTrue(route_matches({'status': 'known', 'applied': route}, '10000000'))
        self.assertFalse(route_matches({'status': 'known', 'applied': {**route, 'routeMisc': 129}}, '10000000'))
        self.assertFalse(route_matches({'status': 'unknown', 'applied': route}, '10000000'))
        self.assertFalse(route_matches({'status': 'known', 'applied': route}, '20000000'))

    def test_detector_accepts_correct_and_rejects_wrong_or_mixed_tones(self):
        rate = 48000
        t = np.arange(15437) / rate  # Deliberately not an integral number of periods.
        code = '12000300'
        audio = np.zeros((len(t), 7))
        for i, tag in enumerate(expected_tags(code)):
            if tag is not None:
                audio[:, i] = .01 * np.sin(2 * np.pi * FREQUENCIES[tag] * t)
        self.assertEqual(evaluate(code, analyse(audio, rate)), [])
        audio[:, 1] = .01 * np.sin(2 * np.pi * FREQUENCIES[2] * t)
        self.assertTrue(any('l2_send' in e for e in evaluate(code, analyse(audio, rate))))
        audio[:, 1] = .01 * (np.sin(2*np.pi*FREQUENCIES[1]*t) + .5*np.sin(2*np.pi*FREQUENCIES[2]*t))
        self.assertTrue(any('separation' in e for e in evaluate(code, analyse(audio, rate))))
        audio[:] = 0
        self.assertTrue(evaluate(code, analyse(audio, rate)))

    def test_live_midi_offsets_are_checked(self):
        entries = [{'path': str(i), 'state_code': c, 'midi': {'controller': 1+(i+12)//128, 'value': (i+12)%128}}
                   for i,c in enumerate(ordered_state_codes())]
        live = [{'targetPath': e['path'], 'action': 'load_preset', **e['midi']} for e in entries]
        validate_manifest({'entries': entries}, live)
        live[0]['value'] = 0
        with self.assertRaisesRegex(ValueError, 'Stale MIDI'):
            validate_manifest({'entries': entries}, live)


if __name__ == '__main__':
    unittest.main()
