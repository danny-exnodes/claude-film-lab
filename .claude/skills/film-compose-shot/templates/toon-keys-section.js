// ---- film-compose-shot: TOON FILM section, sample of a keyed camera and a rack focus (`method: code`, a 3D look).
// tools/compose/inline.py <film.html> --init --toon --section .claude/skills/film-compose-shot/templates/toon-keys-section.js
// puts it in place of cinecode's example scenes. As shipped: the lab mascot Giọt in the style dat-nan-3d (look
// clay-3d, the pinned three.js), one 8 s shot whose camera flies through waypoints, each reached at its own time
// (move.keys, 'spline'), while the focus stays on Giọt walking in, then racks to the far hills as Giọt waves.
// Docs: .claude/skills/film-compose-shot/references/code-method.md (move.keys, focus, aperture).
//
// Every frame is TOON.render(g, W, H, scene, shot time): a pure function of (t, SEED); no Math.random, Date or
// performance.now (inline.py refuses them). three.js loads in loadToon(), before the first frame.

// Cues are shared by picture and sound, so a hit on screen and its sound land on the same frame.
const CUES = { s01: 0, wave: 4.2, rack: 5.0, end: DURATION };

const CHARS = {
  giot: { id: 'giot', name: 'Giọt', seed: 11, body: 'drop', eyes: 2, tuft: { len: 0.16, curl: 0.7 },
          palette: { body: '#2F6FB5', shade: '#1F4E86', light: '#7FB0E3', limb: '#2F6FB5', shoe: '#1B2A44' } },
};

// The style: styles/dat-nan-3d/style.yaml render block (clay-3d draws the depth of field; the 2D looks do not).
const STYLE = { look: 'clay-3d', post: [], hold: 2, pal: {}, opts: {}, env: { trees: 10, rocks: 6, clouds: 4 } };

// Shot s01 (shot seconds). camera.move.keys: every channel a COMPOSE.keys track; each key has its own time.
//   pos     four waypoints on a 'spline': the camera flows through them (no stop), low and wide to close and high
//   target  follows Giọt's walk, then settles ('out' on the last segment)
//   fov     tightens a little as the camera arrives (a bezier segment)
//   focus   'subject' (Giọt, wherever Giọt is at that frame) held while Giọt walks and turns, then a pull to a point on
//           the far hills while Giọt waves: Giọt goes soft, the place comes into focus
const SHOTS = {
  s01: { from: CUES.s01, to: CUES.end, cast: [{ character: CHARS.giot, timeline: {
           start: { at: [-2.4, 0], face: 'right' },
           clips: [{ do: 'walk', t: [0, 3.2], to: [0, 0] }, { do: 'turn', t: [3.2, 3.6], face: 'camera' },
                   { do: 'wave', t: [CUES.wave, 6.2], hand: 'R' }] } }],
         camera: { pos: [-1.2, 0.5, 4.6], target: [-1.6, 0.5, 0], fov: 36, aperture: 7, move: { keys: {
           pos: [{ t: 0, v: [-1.2, 0.5, 4.6], ease: 'spline' }, { t: 2.0, v: [-0.4, 0.62, 4.0], ease: 'spline' },
                 { t: 4.6, v: [0.35, 0.8, 3.3], ease: 'spline' }, { t: 8, v: [0.6, 1.0, 3.0] }],
           target: [{ t: 0, v: [-1.6, 0.5, 0], ease: 'linear' }, { t: 3.2, v: [0, 0.55, 0], ease: 'out' }, { t: 8, v: [0.1, 0.62, -0.6] }],
           fov: [{ t: 0, v: 36, ease: 'bezier:[0.4,0,0.2,1]' }, { t: 8, v: 30 }],
           focus: [{ t: 0, v: 'subject', ease: 'hold' }, { t: CUES.rack, v: 'subject', ease: 'inOut' }, { t: CUES.rack + 1.4, v: [1.5, 0.8, -16] }],
         } } } },
};
const sceneOf = (id) => Object.assign({ seed: SEED }, STYLE, { cast: SHOTS[id].cast, camera: SHOTS[id].camera, write: SHOTS[id].write });

function loadToon() {
  return TOON.ready(Object.keys(SHOTS).map(sceneOf));
}

const VO = [];
const CAPTIONS = null;
const CAPTION_STYLE = { role: 'display', accentRole: 'display', size: 0.062, caps: false, ink: PALETTE.ink, hi: PALETTE.ink, accent: PALETTE.accent, punch: 0.07 };

const SCENES = [
  { chapter: 'C1', from: CUES.s01, to: CUES.end, draw: s01, action: 'the camera glides in with Giọt; focus racks from Giọt to the far hills as Giọt waves',
    amb: { kind: 'air', gain: 0.05 } },
];

// Shot s01. Camera: keyed fly-in through four waypoints (spline), focus Giọt -> far hills at CUES.rack.
function s01(g, k, t, S) { TOON.render(g, S.W, S.H, sceneOf('s01'), t - SHOTS.s01.from); }

const SFX = [
  { at: CUES.wave, voice: 'foley', kind: 'cloth', gain: 0.15, wet: 0.25 },
  { at: CUES.rack, voice: 'whoosh', dur: 1.2, gain: 0.1, wet: 0.35 },
];

const ROOM = { secs: 1.6, decay: 3.0, tone: 5200 };

const ARRANGEMENT = [
  { section: 'all', from: 0, to: CUES.end, parts: [] },
];

function score(ctx, out) {
  // Written only when the user chose music in code (STATE.md Music line); a recording goes in OWN_MUSIC instead.
}
