"""Held-note spectral novelty must reject smooth tonal level changes."""
import sys
import json
from types import SimpleNamespace
from pathlib import Path
import unittest
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from measurement import _held_note_startup_pop, analyse_pop

class HeldNotePopTests(unittest.TestCase):
    def test_tonal_controls_and_new_transient(self):
        rate=48000
        t=np.arange(rate*4)/rate
        x=.1*np.sin(2*np.pi*100*t)+.03*np.sin(2*np.pi*300*t)
        event=rate
        for envelope in (np.ones_like(t), np.exp(-t/2), 1+3*np.exp(-((t-1.2)/.1)**2),
                         1-.99*np.exp(-((t-1.2)/.05)**8)):
            audio=np.column_stack((x,x))*envelope[:,None]
            r=_held_note_startup_pop(audio,event,event+72000,rate)
            self.assertTrue(r['held_pop_valid'])
            self.assertFalse(any(r['held_pop_channels']))
        audio=np.column_stack((x,x))
        envelope=np.ones_like(t)
        down=(t>=1.02)&(t<1.04)
        up=(t>=1.08)&(t<1.10)
        envelope[down]=.5+.5*np.cos(np.pi*(t[down]-1.02)/.02)
        envelope[(t>=1.04)&(t<1.08)]=0
        envelope[up]=.5-.5*np.cos(np.pi*(t[up]-1.08)/.02)
        audio*=envelope[:,None]
        self.assertFalse(any(_held_note_startup_pop(audio,event,event+72000,rate)['held_pop_channels']))
        audio[:,1]+=.02*np.exp(-((t-1.12)/.0002)**2)
        self.assertEqual(_held_note_startup_pop(audio,event,event+72000,rate)['held_pop_channels'],[False,True])
        self.assertFalse(_held_note_startup_pop(audio,0,72000,rate)['held_pop_valid'])

    def test_listener_labelled_switches_and_gaps(self):
        folder=Path(__file__).parent/'fixtures'
        for name in ('held_bass_20261109',):
            m=json.loads((folder/f'{name}.json').read_text())
            with np.load(folder/f'{name}.npz',allow_pickle=False) as recordings:
                for e in m['events']:
                    with self.subTest(fixture=name,event=e['key']):
                        refs=[SimpleNamespace(**{k:np.asarray(v) for k,v in e[key].items()})
                              for key in ('source_reference','target_reference')]
                        r=analyse_pop(recordings[e['key']],e['event_frame'],e['end_frame'],*refs,m['sample_rate'],held_note=True)
                        self.assertEqual(r['pop_analysis_valid'], e.get('analysis_valid', True))
                        self.assertEqual(r['pop_detected'],e['listener_pop'])

if __name__=='__main__':unittest.main()
