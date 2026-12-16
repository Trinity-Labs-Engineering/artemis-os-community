"""Exercise the actual per-capture DSP at two host sample rates."""
from pathlib import Path
import subprocess
import tempfile
import unittest


class CaptureToneTests(unittest.TestCase):
    def test_flat_identity_and_independent_bands(self):
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / 'test.cpp'
            source.write_text(r'''
#include "gx_capture_tone.h"
#include <cassert>
#include <map>
#include <vector>
struct Registry {
    mutable std::map<std::string, float*> controls;
    void registerFloatVar(const char* id, const char*, const char*, const char*, float* value,
                          float, float, float, float, int) const { controls[id] = value; }
};
int main() {
    for (unsigned rate : {44100u,48000u}) {
        gx_engine::CaptureTone tone, independent;
        Registry reg;
        tone.init(rate); independent.init(rate);
        tone.register_controls(reg,"ir."); independent.register_controls(reg,"amp.");
        std::vector<float> dry(rate), audio;
        for (unsigned n=0;n<rate;++n) dry[n]=std::sin(.127*n);
        audio=dry; tone.process(audio.data(),rate); assert(dry==audio);
        for (const auto& band : {"bass","middle","treble"}) {
            auto level = reg.controls.at(std::string("ir.")+band);
            *level=6;
            double response[3];
            int index=0;
            for (int hz : {40, 700, 12000}) {
                for (unsigned n=0;n<rate;++n) dry[n]=std::sin(6.283185307*hz*n/rate);
                audio=dry; tone.process(audio.data(),rate);
                double sum=0;
                for (unsigned n=rate/2;n<rate;++n) sum+=audio[n]*audio[n];
                response[index++]=std::sqrt(4*sum/rate);
                audio=dry; independent.process(audio.data(),rate); assert(dry==audio);
            }
            const int pass = std::string(band)=="bass" ? 0 : std::string(band)=="middle" ? 1 : 2;
            assert(response[pass]>1.6);
            assert(response[pass]>response[(pass+1)%3] && response[pass]>response[(pass+2)%3]);
            *level=0; tone.process(audio.data(),rate);
            audio=dry; tone.process(audio.data(),rate); assert(dry==audio);
        }
    }
}
''')
            binary = Path(work) / 'probe'
            include = Path(__file__).resolve().parents[2] / 'src/guitarix/trunk/src/headers'
            subprocess.run(['c++', '-std=c++17', '-O2', '-I', str(include), str(source), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True)
