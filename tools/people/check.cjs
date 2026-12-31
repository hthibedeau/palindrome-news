// Is anyone in this photo? (Hannah, Wed Dec 30, 2026: "I dont want a lot of palindrome cards. How do we fix this")
// A crime story's photo of a badge, a building or a road is safe with or without a caption; a face is not. This looks at
// the picture itself, on GitHub's machine: whole and in five overlapping sections, for faces and for people. It does not
// identify anyone. usage: node check.cjs <node_modules dir> <raw rgb file> <width> <height>  -> {"face":0.12,"part":0.3,"person":0.2,"face2":0,...}
const fs = require('fs'), path = require('path'), NM = path.resolve(process.argv[2]);
const web = globalThis.fetch;
globalThis.fetch = async (u, o) => { const s = String(u.url || u); return s.startsWith('file://') ? new Response(fs.readFileSync(s.slice(7)), { status: 200, headers: { 'content-type': s.endsWith('.json') ? 'application/json' : 'application/octet-stream' } }) : web(u, o); };
const H = (() => { const M = require('module'), P = M._nodeModulePaths; M._nodeModulePaths = (d) => [NM].concat(P(d)); return require(path.join(NM, '@vladmandic/human/dist/human.node-wasm.js')); })();
(async () => {
  const off = { enabled: false };
  const make = async (mesh) => { const h = new H.Human({ backend: 'wasm', wasmPath: path.join(NM, '@tensorflow/tfjs-backend-wasm/dist/'), modelBasePath: 'file://' + path.join(NM, '@vladmandic/human-models/models/'), debug: false, cacheSensitivity: 0,
    filter: off, gesture: off, hand: off, segmentation: off, body: off, object: { enabled: true, modelPath: 'centernet.json', minConfidence: 0.1, maxDetected: 20 },
    face: { enabled: true, detector: { modelPath: 'blazeface.json', rotation: false, maxDetected: 10, minConfidence: 0.1 }, mesh: mesh ? { enabled: true, modelPath: 'facemesh.json' } : off, iris: off, emotion: off, description: off, antispoof: off, liveness: off } });
  await h.init(); await h.load(); return h; };
  // the first look is quick to see a face (it takes a police crest for one); the second checks that each has a face's features
  const h1 = await make(false), h2 = await make(true);
  for (let i = 3; i + 2 < process.argv.length; i += 3) {
    const w = +process.argv[i + 1], hh = +process.argv[i + 2];
    const seen = {};
    for (const [n, h] of [['', h1], ['2', h2]]) {
    const full = h.tf.tensor3d(new Uint8Array(fs.readFileSync(process.argv[i])), [hh, w, 3], 'int32');
    const look = async (t) => { const r = await h.detect(t); if (r.error) throw new Error(r.error);
      return [Math.max(0, ...r.face.map((x) => x.boxScore)), Math.max(0, ...r.object.filter((o) => o.label === 'person' && o.boxRaw[2] * o.boxRaw[3] > 0.015).map((o) => o.score))]; };
    const [face, person] = await look(full); let part = 0;
    const cw = Math.round(w * .6), ch = Math.round(hh * .6);
    for (const [x, y] of [[0, 0], [w - cw, 0], [0, hh - ch], [w - cw, hh - ch], [Math.round(w * .2), Math.round(hh * .2)]]) { const c = h.tf.slice3d(full, [y, x, 0], [ch, cw, 3]); part = Math.max(part, (await look(c))[0]); h.tf.dispose(c); }
    h.tf.dispose(full);
    Object.assign(seen, { ['face' + n]: +face.toFixed(3), ['part' + n]: +part.toFixed(3), ['person' + n]: +person.toFixed(3) }); }
    console.log(JSON.stringify({ f: path.basename(process.argv[i]), ...seen }));
  }
})().catch((e) => { console.error(String(e)); process.exit(1); });
