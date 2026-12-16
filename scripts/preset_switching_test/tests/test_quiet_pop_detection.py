"""Quiet-startup sensitivity, controls and physical-output regression evidence."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from measurement import _quiet_startup_pop, analyse_pop
from audit_pop_labels import read_labels


class QuietPopDetectionTests(unittest.TestCase):
    def test_quiet_bursts_and_noise_controls(self):
        rate = 48000
        rng = np.random.default_rng(42)
        t = np.arange(rate * 2) / rate
        noise = rng.normal(0, .00001, (len(t), 2))
        self.assertFalse(any(_quiet_startup_pop(noise, 0, len(t), rate)['quiet_pop_channels']))
        # A stationary noise-level increase is not an overshooting startup burst.
        steady = noise * np.where(t[:, None] > .1, 20, 1)
        self.assertFalse(any(_quiet_startup_pop(steady, 0, len(t), rate)['quiet_pop_channels']))
        for frequency, level in ((2000, .001), (100, .02)):
            burst = np.where(t >= .1, np.exp(-np.maximum(0, t-.1)/.05), 0)
            samples = noise.copy()
            samples[:, 0] += level * burst * np.sin(2*np.pi*frequency*t)
            result = _quiet_startup_pop(samples, 0, len(t), rate)
            self.assertEqual(result['quiet_pop_channels'], [True, False])
        # Low-frequency rumble below the thump floor is not a high-band click.
        samples = noise + (.0005*np.sin(2*np.pi*40*t)*np.exp(-t/.1))[:, None]
        self.assertFalse(any(_quiet_startup_pop(samples, 0, len(t), rate)['quiet_pop_channels']))
        self.assertFalse(_quiet_startup_pop(noise[:1000], 0, 1000, rate)['quiet_pop_valid'])

    def test_quiet_mode_does_not_pass_missing_or_short_audio(self):
        ref = SimpleNamespace(rms=np.array([.001, .001]), peak=np.array([.01, .01]),
                              slew_peak=np.array([.001, .001]))
        for samples in (np.zeros((72000, 2)), np.ones((24000, 2)) * .001,
                        np.full((72000, 2), np.nan)):
            result = analyse_pop(samples, 0, len(samples), ref, ref, 48000, quiet_input=True)
            self.assertFalse(result['pop_analysis_valid'])
            self.assertEqual(result['pop_verdict'], 'unmeasurable')

    def test_listener_confirmed_quiet_table(self):
        folder = Path(__file__).parent/'fixtures'
        for name in ('quiet_bass_20261109', 'quiet_bass_repeat_20261109', 'quiet_bass_cued_clean_20261109'):
            manifest = json.loads((folder/f'{name}.json').read_text())
            labels = read_labels(manifest['labels'])
            with np.load(folder/f'{name}.npz', allow_pickle=False) as recordings:
                for e in manifest['events']:
                    with self.subTest(fixture=name, source=e['source'], target=e['target']):
                        refs = [SimpleNamespace(**{k: np.asarray(v) for k,v in e[key].items()})
                                for key in ('source_reference','target_reference')]
                        result = analyse_pop(recordings[e['key']], e['event_frame'], e['end_frame'],
                                             *refs, manifest['sample_rate'], quiet_input=True)
                        self.assertTrue(result['pop_analysis_valid'])
                        self.assertEqual(result['pop_detected'], e.get('listener_pop', labels[e['source'],e['target']]))

if __name__ == '__main__':
    unittest.main()
