# Software test runner

`test_runner.py` builds the suite catalog from the OS tree and registered modules, detects host capabilities and writes test certificates under `CERTS/`. Use `./main.sh test -L [MODULE]` to inspect suites and prerequisites, `./main.sh test MODULE` to run one module, or `./main.sh test -a` for the full catalog. A blocked requirement or failing suite produces a non-passing result. Houston's Tone3000 asset integration has its own tests. The retired standalone plugin has no registered suite.
