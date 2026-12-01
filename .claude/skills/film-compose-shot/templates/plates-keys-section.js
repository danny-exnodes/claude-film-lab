// ---- film-compose-shot: plates FILM section, sample of a keyed camera and a rack focus (`method: layers` / seedance).
// tools/compose/inline.py <film.html> --init --section .claude/skills/film-compose-shot/templates/plates-keys-section.js
// puts it in place of cinecode's example scenes. As shipped it runs on the demo plates of tools/compose/demo_plates.py
// (a free self-test): one 8 s shot whose camera moves by keys (COMPOSE.keys tracks: each key its own time and ease)
// and pulls focus from the rocks in front (L3, depth 1.3) to the beast (L4) and on to the far mountains (L1).
// Docs: .claude/skills/film-compose-shot/references/compose-api.md §3 (keys, lens, rack focus).
//
// Everything is a pure function of (t, SEED): no Math.random, Date or performance.now (inline.py refuses them).

// Cues are shared by picture and sound, so a hit on screen and its sound land on the same frame.
const CUES = { open: 0, pullBeast: 2.0, blink: 3.6, pullFar: 5.2, end: DURATION };

// Plates (the demo set). L3, the rocks, sits in front of the beast (depth 1.3) so the shot has three focus planes.
// L1 has more overscan than a still frame needs: the dolly-zoom at the end widens the lens, and a blurred cover plate
// fades out near its edge (the camera counts 2 x the blur as extra margin).
const PLATES = {
  L1: { src: '../../plates/ep00_s01_L1_demo-nui_v01.png', depth: 0.12, overscan: 1.1 },
  L2: { src: '../../plates/ep00_s01_L2_demo-day_v01.png', depth: 0.45, overscan: 1.06, cover: false },
  L3: { src: '../../plates/ep00_s01_L3_demo-da_v01.png', depth: 1.3, cover: false },
  L4: { src: '../../plates/ep00_s01_L4_demo-thu_v01.png', depth: 1.0, place: { x: 860, y: 905, h: 640, pivot: 'feet' },
        rig: { warp: { tail: { amp: 34, waves: 0.75, speed: 0.42, power: 1.5 } },
               eyes: { eye: { line: 'rgba(20,16,12,0.8)' } },
               breath: { amp: 0.008, period: 3.4, pivot: 'feet' } } },
};
const ATMOS = { mist: '#f2ecde', ember: '#ff9a3c', sun: '#ffd49a' };

async function loadPlates() {
  const r = await COMPOSE.load({ seed: SEED, plates: PLATES, mist: { color: ATMOS.mist },
                                 embers: { color: ATMOS.ember }, glow: { color: ATMOS.sun } });
  if (r.warnings.length) console.warn('compose: ' + r.warnings.join(' | '));
}

const VO = [];
const CAPTIONS = null;
const CAPTION_STYLE = { role: 'display', accentRole: 'display', size: 0.062, caps: false, ink: PALETTE.ink, hi: PALETTE.ink, accent: PALETTE.accent, punch: 0.07 };

const SCENES = [
  { chapter: 'C1', from: CUES.open, to: CUES.end, draw: s01, action: 'focus pulls from the rocks to the beast as the camera glides in, then to the far peaks',
    amb: { kind: 'air', gain: 0.06 } },
];

// The camera of s01 as key tracks (film seconds). Each key's ease shapes the segment to the next key:
//   zoom   'spline' keys: one continuous dolly that slows in the middle and flows on (never stops on a key)
//   pan    one bezier segment: a slow start, a long settle, drifting left and up a little (with parallax)
//   lens   'hold' until 5.6 s, then widens a touch while the dolly goes on: a small dolly-zoom at the end
//   focus  rocks (L3), held; pull to the beast (L4) at CUES.pullBeast, held; pull to the far peaks (L1) at CUES.pullFar
const CAM_S01 = {
  zoom: [{ t: 0, v: 1.0, ease: 'spline' }, { t: 3.5, v: 1.05, ease: 'spline' }, { t: 8, v: 1.1 }],
  pan: [{ t: 0, v: [0, 0], ease: 'bezier:[0.35,0,0.15,1]' }, { t: 8, v: [-36, -10] }],
  lens: [{ t: 0, v: 1, ease: 'hold' }, { t: 5.6, v: 1, ease: 'inOut' }, { t: 8, v: 0.97 }],
  focus: [{ t: 0, v: 'L3', ease: 'hold' }, { t: CUES.pullBeast, v: 'L3', ease: 'inOut' }, { t: CUES.pullBeast + 0.9, v: 'L4', ease: 'hold' },
          { t: CUES.pullFar, v: 'L4', ease: 'inOut' }, { t: CUES.pullFar + 1.2, v: 'L1' }],
};

// Shot s01. Camera: keyed dolly-in toward the beast's head with a slow drift, handheld breath; rack focus L3 -> L4 -> L1.
function s01(g, k, t, S) {
  const cam = COMPOSE.camera(t, { keys: CAM_S01, toward: COMPOSE.anchor('L4', 'subject'), center: 0.25, aperture: 6,
                                  shake: { amp: 1.6, freq: 0.55, roll: 0.05 } });
  COMPOSE.stage(g, S, cam, (st) => {
    st.plate('L1');
    COMPOSE.glow.sun(st, { x: 1560, y: 300, r: 120, depth: 0.12, intensity: 0.7 });
    COMPOSE.mist.band(st, { depth: 0.3, y: 640, h: 230, speed: -12, alpha: 0.55, variant: 0 });
    st.plate('L2');
    COMPOSE.mist.band(st, { depth: 0.6, y: 800, h: 280, speed: 20, alpha: 0.5, variant: 1, salt: 2 });
    st.plate('L4', { eyes: { eye: { blinks: [{ at: CUES.blink, dur: 0.34 }] } } });
    COMPOSE.embers.draw(st, { box: [560, 860, 1240, 960], count: 30, depth: 1.0 });
    st.plate('L3');
    COMPOSE.mist.band(st, { depth: 1.25, y: 1010, h: 340, speed: -30, alpha: 0.45, variant: 2, salt: 5 });
  });
}

// Picture-locked sound: a soft breath of air on each focus pull, a cloth tick on the blink.
const SFX = [
  { at: CUES.pullBeast, voice: 'whoosh', dur: 0.9, gain: 0.12, wet: 0.35 },
  { at: CUES.blink, voice: 'foley', kind: 'cloth', gain: 0.12, wet: 0.3 },
  { at: CUES.pullFar, voice: 'whoosh', dur: 1.2, gain: 0.1, wet: 0.4 },
];

const ROOM = { secs: 2.6, decay: 3.0, tone: 4200 };

const ARRANGEMENT = [
  { section: 'all', from: 0, to: CUES.end, parts: [] },
];

function score(ctx, out) {
  // Written only when the user chose music in code (STATE.md Music line); a recording goes in OWN_MUSIC instead.
}
