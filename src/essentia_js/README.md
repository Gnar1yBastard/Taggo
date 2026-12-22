# essentia.js 0.1.3 (AGPL-3.0)

DJ mode analyser for systems without a native essentia build (Windows). The same essentia C++ code compiled to
WebAssembly by the Music Technology Group (UPF), run with the deno that ships with Taggo.

- `essentia-wasm.es.js`, `essentia.js-core.es.js`, `LICENSE`: unchanged files from the npm package
  `essentia.js@0.1.3` (sha512-vVEPgeVMEBLRXbM5o5H5Rgu53EPHu25vyFKYg+flWLzI/nEoegJQez9FKRv8GR/KxIBwm+fXDEFL+MkQeoHaLw==).
  Source: https://github.com/MTG/essentia.js
- `analyze.js`: ours. Reads raw mono float32 44.1 kHz files named on stdin, prints key and BPM.

On 51 tracks (2026-12-10) it gave the same Camelot key and BPM as native essentia 2.1-beta6 on macOS for every one.
