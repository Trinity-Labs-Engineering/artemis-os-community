"""Sensitivity controls and listener-labelled hardware recordings for pop screening."""
import json
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from measurement import Preset, analyse_pop, build_reference
from run_test import stimulus_period, annotate_pop_failure, parser, format_progress


class PopDetectionTests(unittest.TestCase):
    rate = 48000

    def reference(self, audio):
        return build_reference(Preset(1, 'reference', 'virtual'), audio, 0,
                               min(len(audio), 9600), 960, minimum_rms=.0001)

    def tone(self, seconds=2):
        t = np.arange(round(self.rate * seconds)) / self.rate
        x = .07 * np.sin(2 * np.pi * 50 * t)
        return np.column_stack((x, x))

    def test_quiet_bandlimited_clicks_and_late_clicks(self):
        clean = self.tone()
        ref = self.reference(clean)
        for center in (12000, 52000):  # Second click is outside the old 500-ms window.
            for width in (2, 8, 24):
                with self.subTest(center=center, width=width):
                    audio = clean.copy()
                    audio[:, 1] += .015 * np.exp(-.5 * ((np.arange(len(audio)) - center) / width)**2)
                    result = analyse_pop(audio, 4800, len(audio), ref, ref, self.rate)
                    self.assertEqual(result['pop_channels'], [False, True])
                    self.assertLess(abs(result['pop_frame'][1] - center), 60)

    def test_loud_calibration_cannot_veto_a_click_during_quiet_audio(self):
        loud = np.tile(stimulus_period(960, .5, 'square'), 100)
        ref = self.reference(np.column_stack((loud, loud)))
        audio = self.tone() * .1
        audio[10000, 0] += .008
        result = analyse_pop(audio, 4800, len(audio), ref, ref, self.rate)
        self.assertEqual(result['pop_channels'], [True, False])

    def test_edge_at_trigger_is_included(self):
        audio = self.tone()
        ref = self.reference(audio)
        audio[4800:, 0] += .03
        result = analyse_pop(audio, 4800, len(audio), ref, ref, self.rate)
        self.assertTrue(result['pop_detected'])
        self.assertLessEqual(abs(result['pop_frame'][0] - 4800), 48)

    def test_last_sample_click_does_not_set_its_own_background(self):
        audio = self.tone()
        ref = self.reference(audio)
        audio[-1, 0] += .02
        result = analyse_pop(audio, 4800, len(audio), ref, ref, self.rate)
        self.assertTrue(result['pop_detected'])
        self.assertGreaterEqual(result['pop_frame'][0], 4800)

    def test_clean_decay_and_smooth_mute_do_not_fail(self):
        audio = self.tone()
        ref = self.reference(audio)
        t = np.arange(len(audio)) / self.rate
        for envelope in (np.exp(-t), 1 - .99 * np.exp(-((t - .7) / .05)**8)):
            result = analyse_pop(audio * envelope[:, None], 4800, len(audio), ref, ref, self.rate)
            self.assertFalse(result['pop_detected'])

    def test_invalid_audio_is_not_a_clean_verdict(self):
        audio = self.tone()
        ref = self.reference(audio)
        for bad in (audio[:1], np.full_like(audio, np.nan), np.zeros_like(audio)):
            result = analyse_pop(bad, 0, len(bad), ref, ref, self.rate)
            self.assertFalse(result['pop_analysis_valid'])
            self.assertEqual(result['pop_verdict'], 'unmeasurable')
            annotate_pop_failure(result)
            self.assertEqual(result['failure_class'], 'pop-unmeasurable')
            self.assertIn('POP: UNMEASURABLE', format_progress(1, 1, 1, 2, 1, 1, result))

    def test_stimulus_has_headroom_and_no_square_edges(self):
        for waveform in ('sine', 'bass'):
            signal = stimulus_period(960, .12, waveform)
            self.assertAlmostEqual(np.max(np.abs(signal)), .12)
            self.assertLess(np.max(np.abs(np.diff(np.r_[signal, signal[0]]))), .003)
        args = parser().parse_args(['run'])
        self.assertEqual(args.amplitude, .12)

    def test_listener_labelled_held_note(self):
        folder = Path(__file__).parent / 'fixtures'
        manifest = json.loads((folder / 'ringing_bass_20261109.json').read_text())
        with np.load(folder / 'ringing_bass_20261109.npz', allow_pickle=False) as recordings:
            for event in manifest['events']:
                with self.subTest(event=event['key'], kind=event['kind']):
                    audio = recordings[event['key']].astype(float) / 32768
                    f = event['event_frame']
                    source = build_reference(Preset(1, 'before', 'virtual'), audio, 0, 84000, 128, minimum_rms=.0001)
                    target = build_reference(Preset(2, 'after', 'virtual'), audio, 192000, 240000, 128, minimum_rms=.0001)
                    result = analyse_pop(audio, f, event['analysis_end_frame'], source, target, self.rate, held_note=True)
                    self.assertTrue(result['pop_analysis_valid'])
                    self.assertEqual(result['pop_detected'], event['pop'])


if __name__ == '__main__':
    unittest.main()
