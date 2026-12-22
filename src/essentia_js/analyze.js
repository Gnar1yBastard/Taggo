// Key (profile edmm) and BPM (RhythmExtractor2013 multifeature) with essentia.js, run by deno.
// stdin: one JSON line per file {"raw": "<raw mono float32 44.1 kHz file>"}; stdout: one JSON line per file.
// The settings are essentia's defaults, the same as dj_worker.py uses with native essentia.
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { dirname } from "node:path";

// essentia.js is an Emscripten build that takes deno for Node: give it Node's require and __dirname
const here = fileURLToPath(import.meta.url);
globalThis.require = createRequire(import.meta.url);
globalThis.__dirname = dirname(here);
globalThis.__filename = here;

const { EssentiaWASM } = await import("./essentia-wasm.es.js");
const Essentia = (await import("./essentia.js-core.es.js")).default;
const essentia = new Essentia(EssentiaWASM);

function free(value) {
  try {
    value?.delete?.();
  } catch (_) {
    // not an essentia vector
  }
}

function analyse(raw) {
  const bytes = Deno.readFileSync(raw);
  const audio = new Float32Array(bytes.buffer, bytes.byteOffset, Math.floor(bytes.byteLength / 4));
  const vector = essentia.arrayToVector(audio);
  try {
    const key = essentia.KeyExtractor(vector, true, 4096, 4096, 12, 3500, 60, 25, 0.2, "edmm", 44100, 0.0001, 440, "cosine", "hann");
    const rhythm = essentia.RhythmExtractor2013(vector, 208, "multifeature", 40);
    for (const part of [rhythm.ticks, rhythm.estimates, rhythm.bpmIntervals]) free(part);
    return { key: key.key, scale: key.scale, strength: key.strength, bpm: rhythm.bpm };
  } finally {
    free(vector);
  }
}

const decoder = new TextDecoder();
let pending = "";
for await (const chunk of Deno.stdin.readable) {
  pending += decoder.decode(chunk, { stream: true });
  let newline;
  while ((newline = pending.indexOf("\n")) >= 0) {
    const line = pending.slice(0, newline).trim();
    pending = pending.slice(newline + 1);
    if (!line) continue;
    let reply;
    try {
      reply = analyse(JSON.parse(line).raw);
    } catch (error) {
      reply = { error: String(error?.message ?? error) };
    }
    console.log(JSON.stringify(reply));
  }
}
