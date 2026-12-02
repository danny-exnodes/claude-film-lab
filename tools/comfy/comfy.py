#!/usr/bin/env python3
"""ComfyUI as a free local video engine for AI Film Lab (owner's Windows PC, NVIDIA GPU; tools/comfy/README.md).

  python tools/comfy/comfy.py ping                         GET /system_stats: ComfyUI, python, torch, GPU, VRAM, offline
  python tools/comfy/comfy.py start [--wait 120] [--dry-run]
                     run the installed ComfyUI headless on FILM_COMFY_URL (127.0.0.1:8188), paid API nodes blocked
                     (--offline); does nothing when a server already answers there (e.g. the Desktop app is open).
                     Log: <work>/server-<YYYY-MM-DD>.log; server.json {pid, started, url, log, by} beside it.
                     Refuses (exit 2, starts and kills nothing) while another process holds the GPU lock for a
                     `comfy run`, when the port is open but /system_stats is silent (busy or hung), or when
                     server.json's server process still runs
  python tools/comfy/comfy.py install [--dry-run] [--portable] [--lock L]
                     check the install against comfy.lock.json; never downloads a model (only lists what is missing);
                     --portable downloads + extracts the pinned portable ComfyUI when none is installed
  python tools/comfy/comfy.py models [--set S] [--verify] [--lock L]
                     each model file of the lock: present / size ok / (--verify) sha256 ok when the lock pins one;
                     --set <a set of tools/geo3d/geo3d.lock.json>: its files under the geo3d weights folder (#235)
  python tools/comfy/comfy.py models --inventory [--suggest-clean]
                     read-only: every model file in ComfyUI's model folders (size, family, registry status, which lab
                     workflow uses it), the lab tools, the weights of tools/geo3d/geo3d.lock.json (#143), the model
                     registry (#226: status, decision, commercial, verified of every set, tool and candidate), free
                     space of each drive; --suggest-clean lists candidates to delete by hand (never deletes)
  python tools/comfy/comfy.py models --fetch SET [--yes]
                     download a lock set from Hugging Face: without --yes only the plan (files, sizes, total, free
                     space); --yes (main session, after the owner said yes) downloads via <file>.part (resumed with
                     Range), checks size + sha256 (lock or the HF LFS oid), renames only then, never overwrites.
                     A set of tools/geo3d/geo3d.lock.json: the plan only (no network; --yes is refused, #235)
  python tools/comfy/comfy.py workflows                    id, title, model files, inputs, constraints
  python tools/comfy/comfy.py run <workflow> (--prompt TEXT | --prompt-file F.json|.yaml) --out <clips>/<name>_v<NN>.mp4
                     [--image START.png [--last END.png]] [--ref IMG ...] [--guide SECONDS=IMG ...] [--ref-size match|max]
                     [--seconds 5] [--res 480p|768p] [--seed N] [--steps N] [--turbo] [--timeout S] [--keep-frames]
                     (--ledger L.csv | --no-ledger) [--dry-run] [--review BUILD] [--keep-models]
  python tools/comfy/comfy.py run qwen-t2i (--prompt TEXT | --prompt-file F.txt) --out <concepts>/<id>_v<NN>.png
                     [--negative TEXT (cfg > 1 only)] [--size 1664x928] [--seed N] [--steps 30] [--cfg 2.5] [--turbo]
                     (--ledger L.csv | --no-ledger) [--dry-run] [--review BUILD] [--keep-models]
  python tools/comfy/comfy.py run qwen-edit --image IN.png [--ref R.png ...] (--prompt TEXT | --prompt-file F.txt)
                     --out <dir>/<id>_v<NN>.png [--lightning 4|8] [--steps N] [--cfg C] [--denoise D] [--seed N]
                     [--size WxH [--fit pad|crop]] [--ref-mode full|vl] [--negative TEXT (cfg > 1 only)]
                     [--lora FILE[:S] ...]
  python tools/comfy/comfy.py run hunyuan3d --image <concept on white>.png --out <asset>_raw_v<NN>.glb
                     [--octree 256|512] [--steps 30] [--cfg 5] [--seed N] [--allow-bg]
                     (--ledger L.csv | --no-ledger) [--dry-run] [--review BUILD] [--keep-models]
  python tools/comfy/comfy.py run --resume <out>.job.json [--dry-run] [--review BUILD] [--timeout S]
                     send a failed job again: the recorded command, seed and graph (refused when an input, the
                     workflow file or the graph changed, or the output exists); the ledger note says resume-of=<req>
  python tools/comfy/comfy.py run moge --image <clean plate>.png --out <dir>/<name>_v<NN>.glb [--detail 0..9] [--fov DEG]
                     [--edge 0.04] [--refine 3] (--ledger L.csv | --no-ledger) [--dry-run] [--review BUILD] [--keep-models]
  python tools/comfy/comfy.py run moge-pano --image <equirect 2:1>.png --out <dir>/<name>_v<NN>.glb [--detail N] [--edge F]
  python tools/comfy/comfy.py run da3 (--image IMG --out <dir>/<name>_v<NN>.png | --video CLIP.mp4 --out <dir>/<name>_depth_v<NN>)
                     [--work-px 1008|504] (--ledger L.csv | --no-ledger) [--dry-run] [--review BUILD] [--keep-models]
  python tools/comfy/comfy.py run trellis2 --image <subject on white>.png --out <asset>_raw_v<NN>.glb [--steps 20] [--cfg 7.5]
                     [--seed N] [--voxel-res 1024|1536] [--faces 200000] [--texture-size 1024|2048|4096] [--allow-bg]
  python tools/comfy/comfy.py run pixal3d --image <front on white>.png [--views LEFT,BACK,RIGHT] --out <asset>_raw_v<NN>.glb
                     [--fov DEG] [--steps 20] [--cfg 7.5] [--seed N] [--voxel-res 1024|1536] [--faces 200000]
                     [--texture-size 1024|2048|4096] [--allow-bg] (--ledger L.csv | --no-ledger) [--dry-run]
  python tools/comfy/comfy.py run mesh-solid --mesh <asset>_raw_v<NN>.glb --out <asset>_solid_v<NN>.glb [--remesh-res 512]
                     [--fill 20] [--holes 0.03] [--drop-small 0.01] [--revoxel RES] (--ledger L.csv | --no-ledger) [--dry-run]
  python tools/comfy/comfy.py interrupt (--prompt-id ID | --ledger L.csv)     stop our own job(s), never a global stop
  python tools/comfy/comfy.py free        POST /free: ComfyUI unloads its models (after a failed --keep-models batch);
                                          starts nothing, queues nothing; takes the GPU lock without waiting
                                          (refused, exit 2, while another job holds it: it would unload its models)

Workflows (tools/comfy/workflows/<id>.json in ComfyUI API format + <id>.meta.json):
  h3-i2v   MiniMax H3 image-to-video with audio: --image START (first frame), optional --last END (first-last frame);
           no --image = text-to-video. 24 fps, canvas 768p 1344x768 (7:4, the training canvas) or 480p 864x480.
  h3-r2v   MiniMax H3 reference-to-video with audio: --ref IMG (1-9, <Picture 1..n> in the prompt) and optional
           --guide SECONDS=IMG time anchors (MiniMaxH3AddGuide).
  qwen-t2i Qwen-Image 2512 text-to-image (one PNG; concept art to choose before 3D): --size WxH (multiple of 16,
           default 1664x928; trained sizes 1328x1328, 1664x928, 928x1664, 1472x1104, 1104x1472, 1584x1056, 1056x1584),
           30 steps, cfg 2.5, euler/simple, shift 3.1, --negative allowed (refused at cfg 1: no effect); --turbo = Wuli
           Turbo LoRA, 2 steps, cfg 1, drafts only. Ledger kind image, model comfy:qwen-image. --review: the sampler steps as progress and the
           image as a step of an "image" build.
  qwen-edit Qwen-Image-Edit 2511 image edit (one PNG): --image = image 1 (the one redrawn, scaled to ~1 MP, multiple
           of 16), --ref = images 2-3 ("Picture 2/3" in the prompt); output size = the input's (--size WxH overrides;
           another aspect: center-cropped with a warning, refused beyond 2x unless --fit pad (the input is padded
           with white to that aspect before the edit, #197) or --fit crop is given). 40 steps, cfg 4; --lightning 4|8 = lightx2v LoRA (4/8 steps,
           cfg 1). --negative only when cfg > 1 (refused at cfg 1: no effect). --denoise < 1 keeps more of image 1.
           --ref-mode vl: refs only seen by the VL encoder. Ledger kind image, model comfy:qwen-edit.
           --lora FILE[:STRENGTH] (repeat, at most 3; strength -2..2, not 0, default 1): extra LoRAs chained after the
           speed LoRA; each must be a comfy.lock.json entry (folder loras, workflow qwen-edit, optional "--lora").
  hunyuan3d Hunyuan3D 2.1 image-to-3D (one untextured GLB, a sculpt blank for tools/blender/blender.py mesh-prep):
           --image = the approved concept, whole subject on plain white (else refused; --allow-bg); --octree 256
           (default, ~40 s) | 512 (with --steps 50, ~3 min). Ledger kind image, model comfy:hunyuan3d. The code is
           tools/comfy/mesh3d.py. Weights: Tencent Hunyuan 3D 2.1 Community License (not valid in the EU/UK/South Korea).
  moge     MoGe-3 ViT-L geometry from one clean-plate image: textured GLB (metres) + 16-bit depth (near = white,
           normalized per image) + normal + sky mask PNGs + FOV/focal in the sidecar (tools/comfy/geometry.py).
  moge-pano MoGe panorama: an equirect (2:1) -> GLB + depth. da3: Depth Anything 3 Mono-Large relative depth of a
           still (16-bit, near = white, + sky mask) or of every frame of a clip (--video: one range for the whole
           clip, aligned frame to frame here). Ledger kind image, cost 0.
  trellis2 TRELLIS.2 (int8) image-to-3D with a PBR texture (base colour, metallic, roughness) from a subject on plain
           white: thin parts, roofs, leaves, architecture (tools/comfy/trellis2.py; MIT). Ledger kind image.
  pixal3d  Pixal3D (int8, TencentARC, MIT): TRELLIS.2 with pixel-aligned (back-projected) image features, closer to
           the input; FOV of the input from MoGe-3 (or --fov). --views LEFT,BACK,RIGHT ('_' skips) switches to
           pixal3d-mv (front + 1-3 views 90 degrees apart, framed at one common scale here). tools/comfy/pixal3d.py.
  mesh-solid a mesh soup (a raw image-to-3D GLB) -> one closed shell: core RemeshMesh (solid) -> FillHoles, no model
           weights, geometry only (#201; tools/comfy/mesh_solid.py). Ledger kind image, model comfy:mesh-solid.
Module workflows: a meta with "module": "<stem>" runs tools/comfy/<stem>.py (run/describe); a flag of another workflow
(MODULE_FLAGS: --octree, --allow-bg, --detail, --fov, --edge, --refine, --video, --work-px, --voxel-res, --faces,
--texture-size, --views, --mesh, --remesh-res, --fill, --holes, --drop-small, --revoxel) is refused (exit 2) before
anything else.
H3 rules: length = 17k+5 frames at 24 fps (`--seconds` is snapped up); the start frame is center-cropped to the canvas
aspect and resized with Lanczos to exactly the canvas in a temp file before upload (the node would stretch it; the source file is
never touched); CFG-distilled: no negative prompt (--negative is refused); 20 steps; --turbo (Lightning LoRA, few
steps) is for drafts only, never for faces or quality runs.

Exit codes (as tools/ark.py): 0 ok · 2 refused locally, nothing uploaded or queued (no ledger row) · 1 the job was
queued and failed, was interrupted or timed out (see its ledger row), or the server is unreachable (ping/interrupt).
`run` refuses (exit 2): an unknown workflow, a node class outside the allow list (ComfyUI's paid API/partner nodes can
never run from here), a missing input file, an output (or its sidecar) that exists (versions only go up: _v<NN>),
--negative, --last without --image or on a workflow without an end frame, --ref/--guide on the wrong workflow, more
than 9 refs, a guide outside the clip, a clip longer than the model's 362 frames, model files or node classes the
server does not have (/object_info), no --ledger (--no-ledger is for ad-hoc tests in the main session; never with
FILM_AGENT set).
Ledger (tools/ark.py's writer and lock): a `pending` row before POST /prompt and a final row after it, kind video,
model comfy:<workflow>, size WxH, seconds, task_id = the prompt id, usage gpu_s=<n>, note req=<hex>; seed=<n>, status
ok | failed | interrupted. Local rows cost 0 against every cap of budget.yaml (ark.cost_units), so no --budget here.
Output: <out> (mp4 with audio, or the png of an image workflow, written atomically) + <out>.json sidecar (workflow,
sha256 of the filled graph, seed, prompt, sizes, frames, model files, ComfyUI/torch versions, GPU seconds).
GPU queue: `run` (not --dry-run) holds the lab's GPU lock (tools/gpu_run.py) from just before the ledger row to the
end of the job, waiting while a Blender render or another job holds it; FILM_GPU_WAIT=S refuses after S seconds
(exit 2, nothing sent), FILM_GPU_QUEUE=0 turns the queue off. Once the lock is taken the output checks run again
(another run with the same --out may have finished during the wait: exit 2, nothing sent, no ledger row), and the
download never replaces a file that appeared meanwhile. Right before the lock (#175): --out passes tools/pathsafe.py
check_output and tools/storage.py preflight (frames x size, + MESH_MB for a GLB; exit 2, nothing sent), and the lock is
asked with reclaim=False. When the run has to wait behind a job that is not comfy.py's and ComfyUI is idle, it sends
POST /free before the wait (#168: models left by an earlier --keep-models run would slow the holder down for the
whole wait). Before the lock is released: POST /free (unload_models,
free_memory) so the next holder (a Blender render) gets the 16 GB VRAM (--keep-models skips it, for a batch of
consecutive comfy runs); when polling lost the server, up to LOST_WAIT (10 min) waiting for our prompt to leave
ComfyUI's queue (else the ledger note says it may still run).
Timeout (#100): --timeout S, else automatic: max(2400, 3 x the GPU estimate), printed before the run (H3 768p 8 s:
estimate 1601.5 s, measured -> ~4800 s; tools: h3_estimate, H3_ANCHORS). A job estimated over 15 min says it holds the GPU for the whole run and
its estimate goes into gpu.owner (`python tools/gpu_run.py status` shows it).
Server lost (#91): before POST /prompt the job writes <out>.job.json (argv with the seed pinned, inputs' sha256, the
graph's sha256 with placeholder upload names); it is removed once the output is saved. When polling fails POLL_ERRORS
times, or the server forgets the prompt, the run classifies the loss (server-down: nothing listens; server-unresponsive:
the port is open but silent; server-restarted: server.json names another server; prompt-lost; poll-errors), prints
the server log's last lines (an OOM or Traceback line goes into the note), the events.jsonl lines of the job's window
and, on Windows, a GPU reset (tools/gpu_health.py); the ledger row is failed with reason=<category> and the resume
command, the job file stays with status failed. events.jsonl (next to server.json): one line per start, free,
interrupt, run start/end: time, command, agent, pid, the GPU holder's label (never prompts).

Env: FILM_COMFY_URL (default http://127.0.0.1:8188), FILM_COMFY_HOME (Windows default
%LOCALAPPDATA%\\Comfy-Desktop\\ComfyUI-Installs\\ComfyUI: Desktop layout ComfyUI\\.venv\\Scripts\\python.exe + ComfyUI\\main.py;
the portable layout python_embeded\\python.exe + ComfyUI\\main.py works too), FILM_COMFY_MODELS (Windows default
%LOCALAPPDATA%\\Comfy-Desktop\\ComfyUI-Shared\\models, else <ComfyUI>/models), FILM_COMFY_PYTHON (python for `start`), FILM_COMFY_WORK (start: input/output/temp/user + log, default <lab>/out/_comfy;
also server.json + events.jsonl, default the main checkout's out/_comfy), FILM_COMFY_LOG (a server log to show),
FILM_COMFY_MODEL_PATHS (extra_model_paths yaml for `start`; default: the Desktop's instance yaml), FILM_LEDGER,
FILM_AGENT, FILM_REVIEW_BUILD (= --review BUILD: publish the job's start, progress at most every 2 s, end and the clip
to the review server, tools/review/; offline-safe, never changes the run). No key is needed or read; nothing but
FILM_COMFY_URL (and the local review ingest port when --review is on) is contacted (except `install --portable`).
"""
import argparse, base64, contextlib, datetime, glob, hashlib, http.client, io, json, math, os, queue, re, secrets
import shutil, signal
import socket, struct, subprocess, sys, tempfile, threading, time, urllib.error, urllib.parse, urllib.request, uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import ark  # noqa: E402  (tools/ark.py: the one ledger writer, lock and request ids)
import gpu_run  # noqa: E402  (tools/gpu_run.py: the lab-wide GPU lock)

LOCK_FILE = os.path.join(HERE, "comfy.lock.json")
GEO3D_LOCK = os.path.join(os.path.dirname(HERE), "geo3d", "geo3d.lock.json")   # tools/geo3d's weights (#143)
REVIEW_CLIENT = os.path.join(os.path.dirname(HERE), "review", "client.py")
WORKFLOWS = os.path.join(HERE, "workflows")
DEFAULT_URL = "http://127.0.0.1:8188"
MODEL_PREFIX = "comfy:"
REFUSED, FAILED = 2, 1
POLL_SECONDS = 2          # /history polling interval (no websocket dependency)
PROGRESS_SECONDS = 30     # a progress line at least this often
POLL_ERRORS = 5           # consecutive failed polls before the job is given up (the server died)
HTTP_TIMEOUT = 30
LOST_WAIT = 600           # polling lost the server: seconds to wait for our prompt to leave the queue (GPU lock held)
LOST_POLL = 5             # seconds between /queue tries during that wait
FREE_WAIT = 10            # seconds to wait for VRAM to come back after POST /free
UPLOAD_TIMEOUT = 120
START_POLL = 2
# The H3 time estimate (h3_estimate, H3_ANCHORS) and the automatic --timeout are defined below run()'s helpers (#100).
# Every node class a graph sent by `run` may contain: exactly the classes of workflows/*.json plus the nodes `run`
# adds itself (LoadImage per reference, MiniMaxH3AddGuide per --guide). All are ComfyUI core nodes; ComfyUI's paid
# API/partner nodes (e.g. the Minimax*Node classes of comfy_api_nodes) are not in it, so they can never be queued.
ALLOWED_NODES = frozenset({
    "UNETLoader", "LoraLoaderModelOnly", "CLIPLoader", "VAELoader", "LoadImage",
    "MiniMaxH3ImageToVideo", "MiniMaxH3ReferenceToVideo", "MiniMaxH3AddGuide",
    "RandomNoise", "KSamplerSelect", "BasicScheduler", "BasicGuider", "SamplerCustomAdvanced",
    "VAEDecode", "VAEDecodeAudio", "CreateVideo", "SaveVideo",
    # qwen-t2i (Qwen-Image text-to-image)
    "ModelSamplingAuraFlow", "CLIPTextEncode", "EmptySD3LatentImage", "KSampler", "SaveImage",
    # qwen-edit (Qwen-Image-Edit 2511)
    "CFGNorm", "ImageScaleToTotalPixels", "TextEncodeQwenImageEditPlus", "FluxKontextMultiReferenceLatentMethod",
    "ReferenceLatent", "VAEEncode", "ImageScale",
    # hunyuan3d (Hunyuan3D 2.1 image-to-3D; also ModelSamplingAuraFlow, KSampler)
    "ImageOnlyCheckpointLoader", "CLIPVisionEncode", "Hunyuan3Dv2Conditioning", "EmptyLatentHunyuan3Dv2",
    "VAEDecodeHunyuan3D", "VoxelToMesh", "SaveGLB",
    # MoGe (moge, moge-pano: geometry from one image / an equirect; tools/comfy/geometry.py)
    "LoadMoGeModel", "MoGeInference", "MoGePanoramaInference", "MoGeRender", "MoGePointMapToMesh",
    "MoGeGeometryToFOV", "PreviewAny", "SaveImageAdvanced",
    # Depth-Anything-3 (da3: depth of a still or of a clip's frames; tools/comfy/geometry.py)
    "LoadDA3Model", "DA3Inference", "DA3Render", "LoadVideo", "GetVideoComponents",
    # TRELLIS.2 (trellis2: image-to-3D with PBR texture + core mesh post-process; tools/comfy/trellis2.py)
    "CLIPVisionLoader", "InvertMask", "ImageCropToMask", "Trellis2Conditioning", "CFGOverride", "RescaleCFG",
    "ModelSamplingSD3", "EmptyTrellis2LatentStructure", "VaeDecodeStructureTrellis2", "Trellis2ShapeStage",
    "Trellis2UpsampleStage", "VaeDecodeShapeTrellis", "Trellis2TextureStage", "VaeDecodeTextureTrellis",
    "DecimateMesh", "MeshSmoothNormals", "UnwrapMesh", "BakeTextureFromVoxel", "ApplyTextureToMesh",
    # Pixal3D (pixal3d, pixal3d-mv: pixel-aligned TRELLIS.2 from one image or 2-4 views; tools/comfy/pixal3d.py;
    # also MoGe's LoadMoGeModel/MoGeInference/MoGeGeometryToFOV/PreviewAny for the FOV of one image)
    "Pixal3DConditioning", "Pixal3DMultiViewConditioning",
    # mesh-solid (a mesh soup -> one closed shell, core mesh nodes, no model; tools/comfy/mesh_solid.py; also SaveGLB)
    "Load3D", "Get3DComponents", "RemeshMesh", "FillHoles", "GetMeshInfo",
})
# /object_info's python_module of a class: core nodes come from these modules. A paid API/partner node
# (comfy_api_nodes) or a custom node that registered a class under a core name is refused before anything is sent.
CORE_MODULES = ("nodes", "comfy_extras.")
REFUSED_MODULES = ("comfy_api_nodes", "custom_nodes")
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"       # RFC 6455
GPU_HOLD = contextlib.ExitStack()                     # the GPU lock of the running `run` (released by main())
MODEL_INPUTS = {"UNETLoader": "unet_name", "LoraLoaderModelOnly": "lora_name", "CLIPLoader": "clip_name",
                "VAELoader": "vae_name", "ImageOnlyCheckpointLoader": "ckpt_name",
                "LoadMoGeModel": "model_name", "LoadDA3Model": "model_name", "CLIPVisionLoader": "clip_name"}
MODEL_FOLDER_ALIASES = {"diffusion_models": ("diffusion_models", "unet"), "text_encoders": ("text_encoders", "clip")}
I2V_HEADER = "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced."
PROMPT_FIELDS = {
    "i2v": ("integrated_multimodal_description", "overall_soundscape", "non_diegetic_music"),
    "r2v": ("subject_definitions", "summary", "retention_analysis", "detailed_description", "overall_soundscape",
            "non_diegetic_music"),
}
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # localhost: never through a proxy


class ComfyError(Exception):
    def __init__(self, msg, status=None, body=None, refused=False):
        super().__init__(msg)
        self.status, self.body = status, body
        self.refused = refused          # connection refused: nothing listens on the port (the server is down)


def refuse(msg):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(REFUSED)


def warn(msg):
    print(f"WARNING: {msg}", file=sys.stderr)


# --- places ------------------------------------------------------------------------------------------------------
def base_url():
    return (os.environ.get("FILM_COMFY_URL") or DEFAULT_URL).rstrip("/")


def _localappdata():
    return os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")


def comfy_home():
    """FILM_COMFY_HOME, else the Comfy Desktop install on Windows, else None."""
    home = os.environ.get("FILM_COMFY_HOME")
    if home:
        return home
    if os.name == "nt":
        return os.path.join(_localappdata(), "Comfy-Desktop", "ComfyUI-Installs", "ComfyUI")
    return None


def layout(home):
    """{'root': ComfyUI source dir (main.py), 'python': interpreter or None, 'kind'} of an install, or None."""
    if not home or not os.path.isdir(home):
        return None
    if os.path.isfile(os.path.join(home, "ComfyUI", "main.py")):
        root = os.path.join(home, "ComfyUI")
    elif os.path.isfile(os.path.join(home, "main.py")):
        root = home
    else:
        return None
    # Comfy Desktop keeps its packages (torch...) in ComfyUI/.venv; standalone-env is only the base interpreter
    kinds = (("desktop", ("ComfyUI", ".venv", "Scripts", "python.exe")), ("desktop", ("ComfyUI", ".venv", "bin", "python3")),
             ("desktop", ("standalone-env", "python.exe")), ("desktop", ("standalone-env", "bin", "python3")),
             ("portable", ("python_embeded", "python.exe")), ("source", (".venv", "Scripts", "python.exe")),
             ("source", (".venv", "bin", "python3")))
    py, kind = None, "source"
    for k, parts in kinds:
        cand = os.path.join(home, *parts)
        if os.path.isfile(cand):
            py, kind = cand, k
            break
    py = os.environ.get("FILM_COMFY_PYTHON") or py
    return {"home": home, "root": root, "python": py, "kind": kind}


def comfy_work():
    """FILM_COMFY_WORK, else <lab>/out/_comfy: where `start` puts ComfyUI's input/output/temp/user folders and its log."""
    env = os.environ.get("FILM_COMFY_WORK")
    if env:
        return os.path.abspath(env)
    return os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "out", "_comfy")


def models_dir(lay=None):
    env = os.environ.get("FILM_COMFY_MODELS")
    if env:
        return env
    if os.name == "nt":
        shared = os.path.join(_localappdata(), "Comfy-Desktop", "ComfyUI-Shared", "models")
        if os.path.isdir(shared):
            return shared
    return os.path.join(lay["root"], "models") if lay else None


def model_paths_yaml():
    """FILM_COMFY_MODEL_PATHS, else the Comfy Desktop instance yaml (the newest when several exist), else None."""
    env = os.environ.get("FILM_COMFY_MODEL_PATHS")
    if env:
        return env
    appdata = os.environ.get("APPDATA")
    if os.name != "nt" or not appdata:
        return None
    found = sorted(glob.glob(os.path.join(appdata, "Comfy Desktop", "instance-model-paths", "*.yaml")),
                   key=os.path.getmtime)
    return found[-1] if found else None


def comfy_version(root):
    try:
        with open(os.path.join(root, "comfyui_version.py"), encoding="utf-8") as f:
            m = re.search(r"__version__\s*=\s*['\"]([^'\"]+)", f.read())
        return m.group(1) if m else "?"
    except OSError:
        return "?"


# --- HTTP ----------------------------------------------------------------------------------------------------------
def call(method, path, body=None, *, raw=None, ctype=None, timeout=HTTP_TIMEOUT, want="json"):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(base_url() + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", ctype or "application/json")
    try:
        with OPENER.open(req, timeout=timeout) as r:
            payload = r.read()
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", "replace")
        raise ComfyError(f"HTTP {e.code}: {text[:600]}", status=e.code, body=text) from None
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        why = getattr(e, "reason", None) or e
        raise ComfyError(f"network error: {type(e).__name__}: {why}",
                         refused=isinstance(why, ConnectionRefusedError)) from None
    if want == "bytes":
        return payload
    try:
        return json.loads(payload) if payload.strip() else {}
    except ValueError:
        raise ComfyError(f"not JSON from {path}: {payload[:120]!r}") from None


def system_stats():
    """/system_stats, or None when nothing answers on FILM_COMFY_URL."""
    try:
        return call("GET", "/system_stats", timeout=5)
    except ComfyError:
        return None


def stats_summary(st):
    s = st.get("system", {})
    dev = (st.get("devices") or [{}])[0]
    gb = lambda n: f"{(n or 0) / 2**30:.1f}"
    py = (s.get("python_version") or "?").split()[0]
    lines = [f"ComfyUI {s.get('comfyui_version', '?')} at {base_url()} · python {py} · torch {s.get('pytorch_version', '?')}",
             f"device {dev.get('name', '?')} · VRAM free {gb(dev.get('vram_free'))} / {gb(dev.get('vram_total'))} GB"
             f" · RAM free {gb(s.get('ram_free'))} / {gb(s.get('ram_total'))} GB"]
    return lines


def offline_flag(st):
    """True when the server runs with a flag that blocks the paid partner/API nodes."""
    argv = (st.get("system") or {}).get("argv") or []
    return any(a in ("--offline", "--disable-api-nodes", "--disable-partner-nodes") for a in argv)


# --- lock and workflows ----------------------------------------------------------------------------------------------
_NAME_RE = {
    "file": re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*"),
    "folder": re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*"),
    "set": re.compile(r"[a-z0-9][a-z0-9._-]*"),
    "repo": re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*"),
    "repo path": re.compile(r"[A-Za-z0-9._+-]+(/[A-Za-z0-9._+-]+)*"),
    "revision": re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*"),
}


def name_problem(text, kind):
    """Why a model/set/repo name is unsafe (None when fine). Names are handled in Python only, never through a shell
    pipe: a name read from `python -c print(...)` on Windows carried a trailing \\r, MSYS turned it into `_`, and the
    download landed as `<name>_.part` (issue #75). So: no control character, no surrounding blank, no `..`, no path
    separator in a file name; only the characters a model file, a folder or a Hugging Face repo id use."""
    if not isinstance(text, str) or not text:
        return "empty"
    ctl = [c for c in text if ord(c) < 32 or ord(c) == 127]
    if ctl:
        return f"control character(s) {''.join(ctl)!r} in it (a name read through a shell pipe? \\r from Windows)"
    if text != text.strip():
        return "blank at the start or end"
    if ".." in text.split("/") or ".." in text and kind in ("file", "folder"):
        return "'..' is not allowed"
    if not _NAME_RE[kind].fullmatch(text):
        return f"not a plain {kind} name ({_NAME_RE[kind].pattern})"
    return None


def load_lock(path=None):
    path = path or LOCK_FILE
    try:
        with open(path, encoding="utf-8") as f:
            lock = json.load(f)
    except (OSError, ValueError) as e:
        refuse(f"lock {path}: cannot read it ({type(e).__name__}: {e})")
    if not isinstance(lock, dict) or not isinstance(lock.get("models"), list):
        refuse(f"lock {path}: expected an object with a 'models' list")
    for n, m in enumerate(lock["models"]):
        for k in ("set", "folder", "file"):
            if not isinstance(m.get(k), str) or not m[k]:
                refuse(f"lock {path}: models[{n}].{k} must be a non-empty string")
            bad = name_problem(m[k], "file" if k == "file" else "folder" if k == "folder" else "set")
            if bad:
                refuse(f"lock {path}: models[{n}].{k} {m[k]!r}: {bad}")
        hf = m.get("hf")
        if hf is not None:
            if not isinstance(hf, dict) or not all(isinstance(hf.get(k), str) and hf[k] for k in ("repo", "path")):
                refuse(f"lock {path}: models[{n}].hf must be {{repo, path[, revision]}} (strings)")
            for k, kind in (("repo", "repo"), ("path", "repo path"), ("revision", "revision")):
                bad = name_problem(hf.get(k, "main"), kind)
                if bad:
                    refuse(f"lock {path}: models[{n}].hf.{k} {hf.get(k)!r}: {bad}")
            if hf["path"].rsplit("/", 1)[-1] != m["file"]:
                refuse(f"lock {path}: models[{n}].hf.path {hf['path']!r} must end in the file name {m['file']!r}")
        if m.get("size") is not None and (not isinstance(m["size"], int) or m["size"] < 0):
            refuse(f"lock {path}: models[{n}].size must be bytes (int) or null")
        if m.get("sha256") is not None and not re.fullmatch(r"[0-9a-f]{64}", str(m["sha256"])):
            refuse(f"lock {path}: models[{n}].sha256 must be 64 lowercase hex digits or null")
    for n, c in enumerate(lock.get("custom_nodes") or []):
        for k in ("name", "repo", "commit"):
            if not isinstance(c.get(k), str) or not c[k]:
                refuse(f"lock {path}: custom_nodes[{n}].{k} must be a non-empty string")
    tool_problems(lock, path)
    sets = lock.get("sets") or {}
    if not isinstance(sets, dict) or not all(isinstance(v, dict) for v in sets.values()):
        refuse(f"lock {path}: 'sets' must map a set name to {{license, requires, note}}")
    known = {m["set"] for m in lock["models"]}
    for name, info in sets.items():
        if name not in known:
            refuse(f"lock {path}: sets.{name}: no model of the lock is in that set")
        for req in info.get("requires") or []:
            if req not in known:
                refuse(f"lock {path}: sets.{name}.requires: unknown set {req!r}")
        bad = registry_problem(info)
        if bad:
            refuse(f"lock {path}: sets.{name}: {bad}")
    for n, t in enumerate(lock.get("tools") or []):
        bad = registry_problem(t)
        if bad:
            refuse(f"lock {path}: tools[{n}] ({t.get('name')}): {bad}")
    candidate_problems(lock, path, known)
    return lock


# --- the model registry (#226, #134): verification status of every set / tool, and the candidates not installed --------
# Additive fields of a `sets` entry, a `tools` entry and a `candidates` entry of comfy.lock.json, and of a `sets`
# entry of tools/geo3d/geo3d.lock.json. All optional (an entry without them is "not classified"):
#   status           how far the lab has verified it (REG_STATUS) or null = not classified yet
#   decision         the lab's call (REG_DECISION)
#   commercial       may the output be used commercially (REG_COMMERCIAL): "yes" only after the licence was read
#   verified         YYYY-MM-DD: the day the lab ran/measured it or read its licence; null = a claim nobody here checked
#   license_code / license_weights   one line each (they often differ), null = not read
#   sources          https URLs (leads: the official repo, the model card)
#   evidence         where the lab's own evidence is (a report path, an issue, docs/MODELS.md)
#   reason           why (required when status is "blocked" or decision is "rejected"/"removed")
# `candidates`: models the lab looked at and did NOT install ({name, title, role, installed: false, ...}): no folder,
# file or hf source, so `models --fetch` can never download one; installing one = registering a lock set first.
REG_STATUS = ("verified_local", "official_only", "community_only", "research_only", "blocked")
REG_DECISION = ("default", "fallback", "keep", "planned", "watch", "rejected", "removed")
REG_COMMERCIAL = ("yes", "no", "conditional", "unknown")
REG_FIELDS = ("status", "decision", "commercial", "verified", "license_code", "license_weights", "sources", "evidence",
              "reason")
CANDIDATE_FORBIDDEN = ("folder", "file", "hf", "url", "size", "sha256")


def registry_problem(info):
    """Why the registry fields of one lock entry are malformed (one line), else None."""
    for key, allowed in (("status", REG_STATUS), ("decision", REG_DECISION), ("commercial", REG_COMMERCIAL)):
        v = info.get(key)
        if v is not None and v not in allowed:
            return f"{key} {v!r}: one of {' | '.join(allowed)} (or null)"
    v = info.get("verified")
    if v is not None:
        try:
            if not (isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v)):
                raise ValueError
            datetime.date.fromisoformat(v)
        except ValueError:
            return f"verified {v!r}: a date YYYY-MM-DD or null"
    src = info.get("sources")
    if src is not None and not (isinstance(src, list)
                                and all(isinstance(u, str) and re.fullmatch(r"https://[^\s]+", u) for u in src)):
        return "sources must be a list of https URLs"
    for key in ("license_code", "license_weights", "evidence", "reason"):
        v = info.get(key)
        if v is not None and not (isinstance(v, str) and v.strip()):
            return f"{key} must be a non-empty string or null"
    if not info.get("reason"):
        if info.get("status") == "blocked":
            return "status blocked needs a reason"
        if info.get("decision") in ("rejected", "removed"):
            return f"decision {info['decision']} needs a reason"
    return None


def candidate_problems(lock, path, set_names=()):
    """Refuse a malformed `candidates` list (models looked at, not installed)."""
    cands = lock.get("candidates")
    if cands is None:
        return
    if not isinstance(cands, list):
        refuse(f"lock {path}: 'candidates' must be a list")
    seen = set(set_names) | {t.get("name") for t in lock.get("tools") or [] if isinstance(t, dict)}
    for n, c in enumerate(cands):
        if not isinstance(c, dict):
            refuse(f"lock {path}: candidates[{n}] must be an object")
        bad = name_problem(c.get("name"), "set")
        if bad:
            refuse(f"lock {path}: candidates[{n}].name {c.get('name')!r}: {bad}")
        if c["name"] in seen:
            refuse(f"lock {path}: candidates[{n}].name {c['name']!r} is already a set, a tool or a candidate")
        seen.add(c["name"])
        if c.get("installed") is not False:
            refuse(f"lock {path}: candidates[{n}] ({c['name']}): installed must be false (an installed model is a "
                   "lock set, not a candidate)")
        has = [k for k in CANDIDATE_FORBIDDEN if k in c]
        if has:
            refuse(f"lock {path}: candidates[{n}] ({c['name']}): {', '.join(has)} belong to a lock set (a candidate "
                   "has nothing to download)")
        bad = registry_problem(c)
        if bad:
            refuse(f"lock {path}: candidates[{n}] ({c['name']}): {bad}")


def load_geo3d_lock(path=None):
    """tools/geo3d/geo3d.lock.json (weights of the 3D models outside ComfyUI, #143) for the inventory: the lock, or
    None when the file is missing or malformed (a warning: the inventory of ComfyUI's own models still prints).
    Entries: {set, dir, folder, file, size, ...}; the file is <geo3d root>/<dir>/<folder>/<file>."""
    path = path or GEO3D_LOCK
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            lock = json.load(f)
        if not isinstance(lock, dict) or not isinstance(lock.get("models"), list) \
                or not isinstance(lock.get("sets"), dict):
            raise ValueError("expected sets {} and models []")
        for n, m in enumerate(lock["models"]):
            for k in ("set", "dir", "folder", "file"):
                if not isinstance(m, dict) or not isinstance(m.get(k), str) or not m[k]:
                    raise ValueError(f"models[{n}].{k} must be a non-empty string")
            if ".." in (m["dir"] + "/" + m["folder"] + "/" + m["file"]).replace("\\", "/").split("/"):
                raise ValueError(f"models[{n}]: '..' is not allowed")
            if m["set"] not in lock["sets"]:
                raise ValueError(f"models[{n}].set {m['set']!r} is not in sets")
        for name, info in lock["sets"].items():
            bad = registry_problem(info) if isinstance(info, dict) else "must be an object"
            if bad:
                raise ValueError(f"sets.{name}: {bad}")
    except (OSError, ValueError) as e:
        warn(f"geo3d lock {path}: not read ({e})")
        return None
    return lock


def geo3d_root():
    """The geo3d weights folder as tools/geo3d/geo3d.py models_root() finds it: FILM_GEO3D_MODELS, else <shared Comfy
    models>/geo3d, else (while that does not exist) the old store %LOCALAPPDATA%/film-lab-models."""
    v = (os.environ.get("FILM_GEO3D_MODELS") or "").strip()
    if v:
        return os.path.abspath(v)
    mdir = models_dir(layout(comfy_home()))
    new = os.path.join(mdir, "geo3d") if mdir else None
    la = (os.environ.get("LOCALAPPDATA") or "").strip()
    old = os.path.join(la, "film-lab-models") if la else None
    if new and os.path.isdir(new):
        return new
    return old if old and os.path.isdir(old) else new


def geo3d_path(root, m):
    return os.path.join(root, m["dir"], *([] if m["folder"] == "." else m["folder"].split("/")), m["file"])


def geo3d_rows(glock, root):
    """[(entry, path, state, ok)] of every geo3d lock file under root (read-only)."""
    rows = []
    for m in glock["models"]:
        p = geo3d_path(root, m) if root else None
        if not p or not os.path.isfile(p):
            rows.append((m, p, "not in the folder yet (optional)" if m.get("optional") else "missing",
                         bool(m.get("optional"))))
            continue
        size = os.path.getsize(p)
        ok = m.get("size") is None or size == m["size"]
        rows.append((m, p, "ok" if ok else f"size {size} != {m['size']}", ok))
    return rows


def registry_rows(lock, glock=None):
    """[(kind, name, info)] of everything the registry knows: the sets of comfy.lock.json (a set without a `sets`
    entry too), its tools, the geo3d sets, the candidates."""
    sets = lock.get("sets") or {}
    out = [("set", n, sets.get(n) or {}) for n in sorted({m["set"] for m in lock["models"]})]
    out += [("tool", t["name"], t) for t in lock.get("tools") or []]
    out += [("geo3d", n, info) for n, info in sorted(((glock or {}).get("sets") or {}).items())]
    out += [("candidate", c["name"], c) for c in lock.get("candidates") or []]
    return out


def registry_line(kind, name, info):
    text = (f"  {kind:9} {name:22} {info.get('status') or '-':14} {info.get('decision') or '-':9} "
            f"{info.get('commercial') or '-':11} {info.get('verified') or '-':10}")
    return text + (f"  {info['reason']}" if info.get("reason") else "")


def lab_tools_dir():
    """Where the lab's CLI tools (not models: AutoRemesher, Instant Meshes, QuadWild, fTetWild) live: FILM_LAB_TOOLS,
    else `lab-tools` beside the shared models folder (%LOCALAPPDATA%\\Comfy-Desktop\\ComfyUI-Shared\\lab-tools)."""
    env = os.environ.get("FILM_LAB_TOOLS")
    if env:
        return env
    mdir = models_dir(layout(comfy_home()))
    return os.path.join(os.path.dirname(os.path.abspath(mdir)), "lab-tools") if mdir else None


def tool_dir_name(t):
    """<name>-<version> (the tool's folder under lab_tools_dir()), None while no version is chosen."""
    return f"{t['name']}-{t['version']}" if t.get("version") else None


def tool_problems(lock, path):
    """Refuse a malformed `tools` list of the lock (schema only: the lab never downloads a tool from here).
    Each entry: name (set-like), version (null = planned) / home, url (https or null), size (int|null),
    sha256 (hex|null), exe (path inside the tool folder, or null), license (string|null; required with a url), note."""
    tools = lock.get("tools")
    if tools is None:
        return
    if not isinstance(tools, list):
        refuse(f"lock {path}: 'tools' must be a list")
    seen = set()
    for n, t in enumerate(tools):
        if not isinstance(t, dict):
            refuse(f"lock {path}: tools[{n}] must be an object")
        bad = name_problem(t.get("name"), "set")
        if bad:
            refuse(f"lock {path}: tools[{n}].name {t.get('name')!r}: {bad}")
        if t["name"] in seen:
            refuse(f"lock {path}: tools[{n}].name {t['name']!r} twice")
        seen.add(t["name"])
        if t.get("version") is not None:
            bad = name_problem(t["version"], "revision") if isinstance(t["version"], str) else "not a string"
            if bad:
                refuse(f"lock {path}: tools[{n}].version {t['version']!r}: {bad}")
        for k in ("url", "home"):
            v = t.get(k)
            if v is not None and not (isinstance(v, str) and re.fullmatch(r"https://[^\s]+", v)):
                refuse(f"lock {path}: tools[{n}].{k} must be an https URL or null")
        if t.get("size") is not None and (not isinstance(t["size"], int) or t["size"] < 0):
            refuse(f"lock {path}: tools[{n}].size must be bytes (int) or null")
        if t.get("sha256") is not None and not re.fullmatch(r"[0-9a-f]{64}", str(t["sha256"])):
            refuse(f"lock {path}: tools[{n}].sha256 must be 64 lowercase hex digits or null")
        if t.get("exe") is not None:
            bad = name_problem(t["exe"], "repo path") if isinstance(t["exe"], str) else "not a string"
            if bad or ".." in str(t["exe"]).split("/"):
                refuse(f"lock {path}: tools[{n}].exe {t['exe']!r}: a path inside the tool folder ({bad or '..'})")
        if t.get("license") is not None and not (isinstance(t["license"], str) and t["license"].strip()):
            refuse(f"lock {path}: tools[{n}].license must be a non-empty string or null")
        if t.get("url") and not (t.get("version") and t.get("license") and t.get("size") is not None
                                 and t.get("sha256")):
            refuse(f"lock {path}: tools[{n}] has a url: version, license, size and sha256 must be pinned too")


def tool_rows(lock):
    """[(entry, folder or None, state)] of the lock's tools under lab_tools_dir() (read-only)."""
    base = lab_tools_dir()
    out = []
    for t in lock.get("tools") or []:
        d = tool_dir_name(t)
        if not d:
            out.append((t, None, "planned (no version chosen, not downloaded)"))
            continue
        p = os.path.join(base, d) if base else None
        if not p or not os.path.isdir(p):
            out.append((t, p, "missing"))
        elif t.get("exe") and not os.path.isfile(os.path.join(p, *t["exe"].split("/"))):
            out.append((t, p, f"folder present, {t['exe']} missing"))
        else:
            out.append((t, p, "present"))
    return out


def workflow_ids():
    try:
        names = sorted(os.listdir(WORKFLOWS))
    except OSError:
        return []
    return [n[:-len(".meta.json")] for n in names
            if n.endswith(".meta.json") and os.path.isfile(os.path.join(WORKFLOWS, n[:-len(".meta.json")] + ".json"))]


def graph_classes(graph):
    return {n.get("class_type") for n in graph.values() if isinstance(n, dict)}


def disallowed(graph):
    return sorted(str(c) for c in graph_classes(graph) - ALLOWED_NODES)


def load_workflow(wid):
    """(graph, meta, sha256 of the template file) of a shipped workflow; refusal for anything unknown or unsafe."""
    ids = workflow_ids()
    if wid not in ids:
        refuse(f"unknown workflow {wid!r} (known: {', '.join(ids) or 'none'})")
    gpath = os.path.join(WORKFLOWS, wid + ".json")
    try:
        with open(gpath, "rb") as f:
            raw = f.read()
        graph = json.loads(raw)
        with open(os.path.join(WORKFLOWS, wid + ".meta.json"), encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError) as e:
        refuse(f"workflow {wid}: cannot read it ({type(e).__name__}: {e})")
    if not isinstance(graph, dict) or "nodes" in graph or not all(
            isinstance(n, dict) and "class_type" in n and isinstance(n.get("inputs"), dict) for n in graph.values()):
        refuse(f"workflow {wid}: not a ComfyUI API-format graph ({{id: {{class_type, inputs}}}}; export it with "
               "'Export (API)', the UI format with nodes/links is rejected)")
    bad = disallowed(graph)
    if bad:
        refuse(f"workflow {wid}: node class(es) outside the allow list: {', '.join(bad)} (paid API nodes and "
               "unpinned custom nodes never run from here)")
    return graph, meta, hashlib.sha256(raw).hexdigest()


# --- graph filling ----------------------------------------------------------------------------------------------------
def set_param(graph, meta, name, value):
    for node, inp in meta["params"].get(name, []):
        graph[node]["inputs"][inp] = value


def drop_optional(graph, meta, feature):
    """Remove an optional feature from the graph (its nodes, the inputs that pointed at them, rewired links)."""
    opt = meta.get("optional", {}).get(feature)
    if not opt:
        return
    for node in opt.get("remove", []):
        graph.pop(node, None)
    for node, inp in opt.get("drop", []):
        graph[node]["inputs"].pop(inp, None)
    for node, inp, src, slot in opt.get("rewire", []):
        graph[node]["inputs"][inp] = [src, slot]


def dangling(graph):
    """['node.input -> missing'] for every link to a node that is not in the graph."""
    out = []
    for nid, n in graph.items():
        for k, v in n["inputs"].items():
            if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and v[0] not in graph:
                out.append(f"{nid}.{k} -> {v[0]}")
    return out


def build_graph(template, meta, v):
    """The API graph for one request: template + values `v` (dict), optional parts removed, refs and guides added."""
    g = json.loads(json.dumps(template))
    images = meta.get("images", {})
    for name in meta["params"]:
        if name in v and name not in images:
            set_param(g, meta, name, v[name])
    for name in images:
        if v.get(name):
            set_param(g, meta, name, v[name])
        else:
            drop_optional(g, meta, name)
    if not v.get("turbo"):
        drop_optional(g, meta, "turbo")
    for feature in v.get("drop") or []:          # e.g. qwen-edit's ref_mode: the wiring that mode does not use
        drop_optional(g, meta, feature)
    refs = meta.get("refs")
    if refs:
        nid = refs["ids_from"]
        for i, name in enumerate(v.get("refs") or []):
            g[str(nid + i)] = {"class_type": "LoadImage", "inputs": {"image": name}}
            for node in refs.get("nodes") or [refs["node"]]:
                g[node]["inputs"][f"{refs['prefix']}{refs['first'] + i}"] = [str(nid + i), 0]
    xl = meta.get("extra_loras")
    if xl and v.get("loras"):                    # qwen-edit --lora: LoraLoaderModelOnly chain before the sampler
        prev = [xl["after"] if xl["after"] in g else xl["after_no_speed"], 0]
        for i, (name, strength) in enumerate(v["loras"]):
            nid = str(xl["ids_from"] + i)
            g[nid] = {"class_type": "LoraLoaderModelOnly",
                      "inputs": {"model": prev, "lora_name": name, "strength_model": float(strength)}}
            prev = [nid, 0]
        g[xl["consumer"][0]]["inputs"][xl["consumer"][1]] = prev
    gd = meta.get("guides")
    if gd and v.get("guides"):
        prev, nid = list(gd["positive"]), gd["ids_from"]
        for i, (frame, name) in enumerate(v["guides"]):
            load_id, guide_id = str(nid + 2 * i), str(nid + 2 * i + 1)
            g[load_id] = {"class_type": "LoadImage", "inputs": {"image": name}}
            g[guide_id] = {"class_type": "MiniMaxH3AddGuide", "inputs": {
                "positive": prev, "latent": list(gd["latent"]), "vae": list(gd["vae"]),
                "audio_vae": list(gd["audio_vae"]), "image": [load_id, 0], "frame_idx": frame}}
            prev = [guide_id, 0]
        g[gd["consumer"][0]]["inputs"][gd["consumer"][1]] = prev
    return g


def graph_sha(graph):
    return hashlib.sha256(json.dumps(graph, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                          .encode("utf-8")).hexdigest()


def snap_frames(seconds, meta):
    """Frame count for `seconds`: round(seconds*fps) snapped UP to the model's grid (H3: 17k+5, at least 5)."""
    step, rem = meta["frames"]["grid"]
    n = max(meta["frames"]["min"], round(seconds * meta["fps"]))
    return n + (rem - n % step) % step


def canvas(meta, res):
    w, h = meta["res"][res]
    return w, h


def crop_box(sw, sh, w, h):
    """(left, top, right, bottom) of the largest centered box of the source with the aspect w:h."""
    if sw * h > sh * w:          # source wider: crop the sides
        cw = round(sh * w / h)
        left = (sw - cw) // 2
        return left, 0, left + cw, sh
    ch = round(sw * h / w)
    top = (sh - ch) // 2
    return 0, top, sw, top + ch


def image_size(path):
    """(width, height) of a PNG, JPEG or WEBP file, with the stdlib (dry-run needs no Pillow); None if unknown."""
    try:
        with open(path, "rb") as f:
            head = f.read(64)
            if head[:8] == b"\x89PNG\r\n\x1a\n":
                return struct.unpack(">II", head[16:24])
            if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                kind = head[12:16]
                if kind == b"VP8 ":
                    w, h = struct.unpack("<HH", head[26:30])
                    return w & 0x3FFF, h & 0x3FFF
                if kind == b"VP8L":
                    b = head[21:25]
                    return 1 + (((b[1] & 0x3F) << 8) | b[0]), 1 + (((b[3] & 0xF) << 10) | (b[2] << 2) | ((b[1] & 0xC0) >> 6))
                if kind == b"VP8X":
                    return 1 + int.from_bytes(head[24:27], "little"), 1 + int.from_bytes(head[27:30], "little")
                return None
            if head[:2] == b"\xff\xd8":
                f.seek(2)
                while True:
                    m = f.read(2)
                    if len(m) < 2 or m[0] != 0xFF:
                        return None
                    if m[1] in (0xD8, 0x01) or 0xD0 <= m[1] <= 0xD7:
                        continue
                    seg = f.read(2)
                    if len(seg) < 2:
                        return None
                    n = struct.unpack(">H", seg)[0]
                    if 0xC0 <= m[1] <= 0xCF and m[1] not in (0xC4, 0xC8, 0xCC):
                        d = f.read(5)
                        h, w = struct.unpack(">HH", d[1:5])
                        return w, h
                    f.seek(n - 2, 1)
    except (OSError, struct.error, IndexError):
        return None
    return None


def prepare_frame(src, w, h, dst):
    """Center-crop src to w:h, resize with Lanczos to exactly w x h, save PNG to dst (src is never touched)."""
    from PIL import Image, ImageOps
    with Image.open(src) as im0:
        im = ImageOps.exif_transpose(im0)
        if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
            im = im.convert("RGBA")
            flat = Image.new("RGB", im.size, (255, 255, 255))
            flat.paste(im, mask=im.getchannel("A"))
            im = flat
        elif im.mode != "RGB":
            im = im.convert("RGB")
        im = im.crop(crop_box(im.width, im.height, w, h)).resize((w, h), Image.LANCZOS)
        im.save(dst, "PNG")


def sha256_file(path, chunk=1 << 22):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(chunk), b""):
            h.update(b)
    return h.hexdigest()


# --- prompt -------------------------------------------------------------------------------------------------------
def read_prompt_file(path, fmt):
    """Assemble the prompt from a JSON/YAML file with the workflow's fields (README: prompt format)."""
    fields = PROMPT_FIELDS[fmt]
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        refuse(f"--prompt-file {path}: cannot read it ({type(e).__name__})")
    if path.lower().endswith((".yaml", ".yml")):
        try:
            import yaml
        except ImportError:
            refuse("--prompt-file .yaml needs PyYAML (pip install pyyaml) or use a .json file")
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as e:
            refuse(f"--prompt-file {path}: invalid YAML ({' '.join(str(e).split())[:160]})")
    else:
        try:
            data = json.loads(text)
        except ValueError as e:
            refuse(f"--prompt-file {path}: invalid JSON ({e})")
    if not isinstance(data, dict):
        refuse(f"--prompt-file {path}: expected a mapping with {', '.join(fields)}")
    unknown = [k for k in data if k not in fields]
    missing = [k for k in fields if not (isinstance(data.get(k), str) and data[k].strip())]
    if unknown or missing:
        refuse(f"--prompt-file {path}: " + "; ".join(
            x for x in (f"unknown field(s) {', '.join(map(str, unknown))}" if unknown else "",
                        f"missing or empty field(s) {', '.join(missing)}" if missing else "") if x)
               + f" (fields of {fmt}: {', '.join(fields)})")
    return "\n\n".join(f"{k}:\n{data[k].strip()}" for k in fields)


def assemble_prompt(a, meta, has_image):
    fmt = meta["prompt_format"]
    if a.prompt_file:
        body = read_prompt_file(a.prompt_file, fmt)
    else:
        body = a.prompt.strip()
        if not body:
            refuse("--prompt is empty")
    if fmt == "i2v" and has_image and not body.startswith("For the target video,"):
        body = I2V_HEADER + "\n\n" + body
    return body


# --- ledger -------------------------------------------------------------------------------------------------------
def ledger_args(a):
    a.ledger = a.ledger or os.environ.get("FILM_LEDGER") or None
    a.budget = None
    agent = os.environ.get("FILM_AGENT")
    if a.no_ledger and agent:
        refuse(f"--no-ledger is for ad-hoc tests in the main session; FILM_AGENT={agent} is set, so it is refused "
               "(nothing sent). Pass --ledger out/<project>/ep<NN>/ledger.csv")
    if a.no_ledger and a.ledger:
        refuse("--no-ledger and --ledger together: pick one")
    if not a.ledger and not a.no_ledger:
        refuse("run needs --ledger (or FILM_LEDGER): every local clip is logged like a paid one (cost 0); "
               "--no-ledger only for ad-hoc tests in the main session")
    if a.ledger:
        ark.check_ledger_header(a.ledger)


# --- run ----------------------------------------------------------------------------------------------------------
def parse_guide(text):
    m = re.fullmatch(r"\s*([0-9]+(?:\.[0-9]+)?)\s*[=:@](.+)", text)
    if not m:
        refuse(f"--guide {text!r}: use SECONDS=IMAGE, e.g. --guide 2.5=key2.png")
    return float(m.group(1)), m.group(2)


def edit_flags(a):
    """The qwen-edit-only flags given on the command line."""
    return [f for f, v in (("--lightning", a.lightning), ("--denoise", a.denoise is not None),
                           ("--ref-mode", a.ref_mode), ("--fit", getattr(a, "fit", None))) if v]


def check_inputs(a, meta, wid):
    """Every local refusal of `run` that needs no server; returns the plan dict."""
    if a.size or a.cfg is not None:
        refuse(f"{wid}: --size/--cfg are for the image workflows (a clip's canvas is --res 480p|768p)")
    edit = edit_flags(a)
    if edit:
        refuse(f"{wid}: {', '.join(edit)} belong to qwen-edit (the clip's speed LoRA is --turbo)")
    if a.negative is not None and meta.get("negative") is False:
        refuse(f"{wid}: --negative is refused: the model is CFG-distilled (BasicGuider, cfg 1) and ignores a "
               "negative prompt; describe what you want in the prompt instead")
    if (a.prompt is None) == (a.prompt_file is None):
        refuse("give exactly one of --prompt TEXT or --prompt-file F.json|.yaml")
    images = meta.get("images", {})
    if a.image and "image" not in images:
        refuse(f"{wid} takes no --image (references: --ref IMG; a frame anchor: --guide 0=IMG)")
    if a.last and "last" not in images:
        refuse(f"{wid} has no end-frame input: --last is refused (use h3-i2v --image START --last END)")
    if a.last and not a.image:
        refuse("--last needs --image (first-last-frame); for one end frame alone use h3-r2v --guide")
    if (a.ref or a.ref_size) and not meta.get("refs"):
        refuse(f"{wid} takes no --ref/--ref-size (use h3-r2v)")
    if a.guide and not meta.get("guides"):
        refuse(f"{wid} takes no --guide (use h3-r2v)")
    if a.turbo and not meta.get("turbo"):
        refuse(f"{wid} has no turbo LoRA")
    refs = a.ref or []
    if meta.get("refs"):
        r = meta["refs"]
        if not r["min"] <= len(refs) <= r["max"]:
            refuse(f"{wid} needs {r['min']}..{r['max']} --ref images (<Picture 1..n> in the prompt), got {len(refs)}")
    guides = [parse_guide(t) for t in (a.guide or [])]
    if meta.get("guides") and len(guides) > meta["guides"]["max"]:
        refuse(f"at most {meta['guides']['max']} --guide anchors")
    files = [p for p in [a.image, a.last] + refs + [g[1] for g in guides] if p]
    for p in files:
        if not (os.path.isfile(p) and os.access(p, os.R_OK)):
            refuse(f"no such file: {p}")
        if image_size(p) is None:
            refuse(f"not a PNG/JPEG/WEBP image (or unreadable): {p}")
    if not a.out.lower().endswith(".mp4"):
        refuse(f"--out {a.out}: the workflows save mp4 (H.264 + audio): name it <clips>/<name>_v<NN>.mp4")
    ark.guard_output(a.out)
    if os.path.exists(a.out + ".json"):
        refuse(f"sidecar exists: {a.out}.json (versions only go up)")
    # clips/<clip stem>/raw/000001.png: the raw-frame folder that check_episode accepts and matte_seq.py keys from
    frames_dir = os.path.join(os.path.splitext(a.out)[0], "raw")
    if a.keep_frames:
        if not shutil.which("ffmpeg"):
            refuse("--keep-frames needs ffmpeg on PATH")
        if os.path.isdir(frames_dir) and os.listdir(frames_dir):
            refuse(f"{frames_dir} exists and is not empty (versions only go up)")
    res = a.res or meta["defaults"]["res"]
    if res not in meta["res"]:
        refuse(f"--res {res}: {wid} knows {', '.join(meta['res'])}")
    w, h = canvas(meta, res)
    seconds = meta["defaults"]["seconds"] if a.seconds is None else a.seconds
    if not seconds > 0:
        refuse("--seconds must be > 0")
    frames = snap_frames(seconds, meta)
    if frames > meta["frames"]["max"]:
        refuse(f"--seconds {seconds:g}: {frames} frames > the model's {meta['frames']['max']} "
               f"({(meta['frames']['max']) / meta['fps']:.2f} s); make several clips (continue from the last frame)")
    lo = meta["frames"].get("trained", [0])[0]
    if frames < lo:
        warn(f"{frames} frames ({frames / meta['fps']:.2f} s) is below the model's trained range "
             f"({lo}..{meta['frames']['max']} frames)")
    guide_frames = []
    for sec, path in guides:
        idx = round(sec * meta["fps"])
        if not 0 <= idx <= frames - 1:
            refuse(f"--guide {sec:g}={path}: frame {idx} is outside the clip's {frames} frames "
                   f"(0..{(frames - 1) / meta['fps']:.2f} s)")
        guide_frames.append((idx, path))
    steps = a.steps if a.steps is not None else (meta["turbo"]["steps"] if a.turbo else meta["defaults"]["steps"])
    if steps < 1:
        refuse("--steps must be >= 1")
    if a.turbo:
        warn(f"--turbo: Lightning LoRA at {steps} steps. Drafts only, never for faces or quality runs"
             + (" (and this is the 768p quality canvas)" if res == "768p" else ""))
    seed = a.seed if a.seed is not None else secrets.randbelow(2**32)
    if not 0 <= seed <= 0xFFFFFFFFFFFFFFFF:
        refuse("--seed must be 0..2^64-1")
    return {"res": res, "width": w, "height": h, "seconds": seconds, "frames": frames, "fps": meta["fps"],
            "steps": steps, "seed": seed, "refs": refs, "guides": guide_frames, "frames_dir": frames_dir,
            "clip_seconds": round(frames / meta["fps"], 3), "turbo": bool(a.turbo),
            "ref_size": a.ref_size or "match"}


def model_entries(graph, lock):
    """[(node id, class, input, lock entry or None, file)] of every model file the graph loads."""
    by_file = {m["file"]: m for m in lock["models"]}
    out = []
    for nid in sorted(graph, key=lambda x: (len(x), x)):
        n = graph[nid]
        inp = MODEL_INPUTS.get(n["class_type"])
        if inp and isinstance(n["inputs"].get(inp), str):
            f = n["inputs"][inp]
            out.append((nid, n["class_type"], inp, by_file.get(f), f))
    return out


def find_model(mdir, folder, file):
    for sub in MODEL_FOLDER_ALIASES.get(folder, (folder,)):
        p = os.path.join(mdir, sub, file)
        if os.path.isfile(p):
            return p
    return None


def combo_choices(spec):
    """The options of an /object_info input spec ([list, {...}] or ['COMBO', {'options': [...]}])."""
    if isinstance(spec, list) and spec:
        if isinstance(spec[0], list):
            return spec[0]
        if spec[0] == "COMBO" and len(spec) > 1 and isinstance(spec[1], dict):
            return spec[1].get("options") or []
    return None


def module_problem(cls, info):
    """The refusal for a class the server serves from a paid-API or custom-node module (None when it is a core node,
    or when the server does not report python_module). Another module: a warning, the class name is on the allow
    list (core nodes may move between core modules)."""
    mod = info.get("python_module") if isinstance(info, dict) else None
    if not isinstance(mod, str) or not mod:
        return None
    parts = mod.replace("\\", ".").replace("/", ".").split(".")
    if any(r in parts for r in REFUSED_MODULES):
        return (f"node {cls} comes from {mod} on this server, not from ComfyUI's core: paid API/partner nodes and "
                "custom nodes never run from here (allow list = core nodes)")
    if not any(mod == c or (c.endswith(".") and mod.startswith(c)) for c in CORE_MODULES):
        warn(f"node {cls} comes from module {mod} (not nodes / comfy_extras.*): check that it is a core node")
    return None


def server_problems(graph, models):
    """Node classes and model files the running server does not have (from /object_info/<class>)."""
    problems, info = [], {}
    for cls in sorted(graph_classes(graph)):
        got = call("GET", "/object_info/" + urllib.parse.quote(cls))
        if cls not in got:
            problems.append(f"node {cls} is not installed in this ComfyUI (update ComfyUI: H3 nodes are core "
                            "from v0.43)")
        else:
            info[cls] = got[cls]
            bad = module_problem(cls, got[cls])
            if bad:
                problems.append(bad)
    for nid, cls, inp, entry, f in models:
        if cls not in info:
            continue
        ins = info[cls].get("input", {})
        spec = (ins.get("required") or {}).get(inp) or (ins.get("optional") or {}).get(inp)
        choices = combo_choices(spec)
        if choices is not None and f not in choices:
            where = entry["folder"] if entry else "models"
            problems.append(f"model {f} ({cls}.{inp}) is not in ComfyUI's {where}/ list")
    return problems


def multipart(fields, file_field, filename, data, mime):
    b = "----filmlab" + uuid.uuid4().hex
    out = io.BytesIO()
    for k, v in fields.items():
        out.write(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    out.write(f'--{b}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
              f"Content-Type: {mime}\r\n\r\n".encode())
    out.write(data)
    out.write(f"\r\n--{b}--\r\n".encode())
    return out.getvalue(), f"multipart/form-data; boundary={b}"


def upload(path, name):
    with open(path, "rb") as f:
        data = f.read()
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(
        os.path.splitext(name)[1].lower(), "application/octet-stream")
    body, ctype = multipart({"type": "input", "overwrite": "false"}, "image", name, data, mime)
    r = call("POST", "/upload/image", raw=body, ctype=ctype, timeout=UPLOAD_TIMEOUT)
    got = r.get("name") or name
    return f"{r['subfolder']}/{got}" if r.get("subfolder") else got


def queue_state(pid):
    try:
        q = call("GET", "/queue")
    except ComfyError:
        return "?"
    if any(len(x) > 1 and x[1] == pid for x in q.get("queue_running") or []):
        return "running"
    pend = [x for x in q.get("queue_pending") or [] if len(x) > 1]
    for n, x in enumerate(sorted(pend, key=lambda x: x[0])):
        if x[1] == pid:
            return f"queued ({n} ahead)"
    return "waiting"


def stop_prompt(pid):
    """Interrupt our prompt if it runs, drop it from the queue if it waits. Never a global interrupt."""
    msgs = []
    try:
        call("POST", "/interrupt", {"prompt_id": pid}, timeout=10)
        msgs.append("interrupt sent")
    except ComfyError as e:
        msgs.append(f"interrupt failed ({e})")
    try:
        call("POST", "/queue", {"delete": [pid]}, timeout=10)
    except ComfyError:
        pass
    return "; ".join(msgs)


def exec_messages(entry):
    return {ev: data for ev, data in ((m[0], m[1]) for m in (entry.get("status") or {}).get("messages") or []
                                      if isinstance(m, (list, tuple)) and len(m) == 2)}


def gpu_seconds(entry, wall):
    msgs = exec_messages(entry)
    try:
        t0 = msgs["execution_start"]["timestamp"]
        t1 = (msgs.get("execution_success") or msgs.get("execution_error") or msgs.get("execution_interrupted"))["timestamp"]
        return round((t1 - t0) / 1000.0, 1)
    except (KeyError, TypeError):
        return round(wall, 1)


def find_output(entry, node, ext=".mp4"):
    outs = entry.get("outputs") or {}
    order = [node] + [k for k in outs if k != node]
    for nid in order:
        for v in (outs.get(nid) or {}).values():
            if isinstance(v, list):
                for item in v:
                    if isinstance(item, dict) and str(item.get("filename", "")).lower().endswith(ext):
                        return item
    return None


def download_view(item, out):
    q = urllib.parse.urlencode({"filename": item["filename"], "subfolder": item.get("subfolder") or "",
                                "type": item.get("type") or "output"})
    data = call("GET", "/view?" + q, want="bytes", timeout=300)
    if not data:
        raise ComfyError("empty file from /view")
    part = f"{out}.{os.getpid()}.part"
    with open(part, "wb") as f:
        f.write(data)
    try:
        place_new(part, out)
    except FileExistsError:
        with contextlib.suppress(OSError):
            os.remove(part)
        raise ComfyError(f"{out} appeared while this job ran (another run with the same --out?): not replaced")


def place_new(src, dst):
    """Move src to dst, never replacing a file at dst (FileExistsError): a hard link refuses an existing dst on every
    OS; a filesystem without hard links falls back to a check + rename. An empty dst counts as free (as
    ark.guard_output)."""
    with contextlib.suppress(OSError):
        if os.path.isfile(dst) and os.path.getsize(dst) == 0:
            os.remove(dst)
    try:
        os.link(src, dst)
    except FileExistsError:
        raise
    except OSError:
        if os.path.exists(dst):
            raise FileExistsError(dst) from None
        os.rename(src, dst)
        return
    os.remove(src)


def outputs_taken(a, frames_dir=None):
    """The outputs of `run` that exist now: the file (size > 0), its sidecar, a non-empty --keep-frames folder."""
    taken = [p for p in (a.out, a.out + ".json") if os.path.isfile(p) and (p != a.out or os.path.getsize(p) > 0)]
    if frames_dir and os.path.isdir(frames_dir) and os.listdir(frames_dir):
        taken.append(frames_dir)
    return taken


def recheck_outputs(a, frames_dir=None):
    """The output checks again, once the GPU lock is held: another run with the same --out may have finished while
    this one waited (hours). Exit 2, nothing sent, no ledger row."""
    taken = outputs_taken(a, frames_dir)
    if taken:
        refuse(f"{', '.join(taken)} appeared while this run waited for the GPU (another run with the same --out; "
               "versions only go up: use the next _v<NN>); nothing sent, no ledger row")


def wait_gone(pid, limit=None):
    """Polling lost the server: before the GPU lock is released, wait (at most LOST_WAIT s) until our prompt has left
    ComfyUI's queue, so the next holder does not share the GPU with it. -> a note for the ledger and stderr."""
    limit = LOST_WAIT if limit is None else limit
    print(f"comfy: waiting up to {limit / 60:g} min for prompt {pid} to leave ComfyUI's queue before the GPU is "
          "released", file=sys.stderr, flush=True)
    t0 = time.monotonic()
    while True:
        try:
            q = call("GET", "/queue", timeout=10)
            ids = {x[1] for k in ("queue_running", "queue_pending") for x in q.get(k) or []
                   if isinstance(x, (list, tuple)) and len(x) > 1}
            if pid not in ids:
                return "the prompt is no longer queued or running"
        except ComfyError as e:
            if e.refused:
                return "the server is down (connection refused): the prompt no longer runs"
        if time.monotonic() - t0 >= limit:
            return (f"the prompt MAY STILL RUN on the GPU (no answer that it left the queue in {limit:g} s): "
                    f"python tools/comfy/comfy.py interrupt --prompt-id {pid}")
        time.sleep(LOST_POLL)


def vram_free():
    try:
        return int(((call("GET", "/system_stats", timeout=5).get("devices") or [{}])[0]).get("vram_free"))
    except (ComfyError, TypeError, ValueError, AttributeError):
        return None


def free_models():
    """POST /free {unload_models, free_memory} while the GPU lock is still held (a GPU_HOLD callback), so the next
    holder (a Blender render) is not left 16 GB of VRAM minus ComfyUI's cached models. Waits up to FREE_WAIT s for
    the VRAM to come back (ComfyUI unloads in its worker thread). Best effort: never raises (--keep-models skips it)."""
    try:
        before = vram_free()
        call("POST", "/free", {"unload_models": True, "free_memory": True}, timeout=10)
        t0 = time.monotonic()
        while before is not None and time.monotonic() - t0 < FREE_WAIT:
            now = vram_free()
            if now is None or now > before:
                break
            time.sleep(0.5)
        print("comfy: models unloaded (POST /free) before the GPU lock is released", flush=True)
    except Exception as e:          # noqa: BLE001  (best effort, inside the lock's cleanup)
        warn(f"could not ask ComfyUI to unload its models ({e}); its VRAM may stay in use until its next job "
             "(python tools/comfy/comfy.py ping shows VRAM free)")


def review_hook(a, kind="clip"):
    """A tools/review JobHook for --review BUILD / $FILM_REVIEW_BUILD (not on --dry-run), else None. Never raises.
    kind: the review build kind ("clip" for the video workflows, "image" for an image workflow)."""
    bid = (getattr(a, "review", None) or os.environ.get("FILM_REVIEW_BUILD") or "").strip()
    if not bid or getattr(a, "dry_run", False):
        return None
    try:
        import importlib.util
        sp = importlib.util.spec_from_file_location("film_review_client", REVIEW_CLIENT)
        mod = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(mod)
        tags = dict(getattr(mod, "path_tags", lambda *_: {})(getattr(a, "out", None), getattr(a, "ledger", None)),
                    engine="comfy-qwen" if kind == "image" else "comfy-h3")
        return mod.job_hook(bid, "comfy", kind, tags=tags, label=getattr(a, "workflow", None))
    except Exception as e:
        warn(f"review publishing off ({type(e).__name__}: {e})")
        return None


def write_json_atomic(path, obj):
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def _lab_tool(name):
    """tools/<name>.py by path (pathsafe, storage), or None when this checkout lacks it or it cannot load."""
    if name not in _LAB_TOOLS:
        mod, path = None, os.path.join(os.path.dirname(HERE), name + ".py")
        if os.path.isfile(path):
            try:
                import importlib.util
                sp = importlib.util.spec_from_file_location("film_comfy_" + name, path)
                mod = importlib.util.module_from_spec(sp)
                sp.loader.exec_module(mod)
            except Exception as e:          # noqa: BLE001  (a guard that cannot load must not stop every run)
                warn(f"tools/{name}.py did not load ({type(e).__name__}: {e}): its check is skipped")
                mod = None
        _LAB_TOOLS[name] = mod
    return _LAB_TOOLS[name]


_LAB_TOOLS = {}
OUT_SIZE = (1920, 1080)     # out_gate(): the frame size assumed when a workflow does not give one
MESH_MB = 150.0             # out_gate(): MB reserved for a GLB and its sidecar files (image-to-3D, geometry)


def out_gate(a, frames=1, size=None, *, mp4=False, extra_mb=0.0):
    """#175, right before the GPU lock (hours may pass in the queue; nothing was sent yet): --out must pass
    tools/pathsafe.py check_output (no relative path from a folder outside the lab, no drive-relative path, nothing
    on the system drive outside the lab roots) and tools/storage.py preflight (frames x size as PNG, + the mp4, +
    extra_mb for a mesh; the disk keeps its margin, system drive 40 GB; a long output never goes to the system
    drive). Refusal: exit 2, nothing sent, no ledger row. -> the preflight record (None without tools/storage.py)."""
    out = getattr(a, "out", None)
    if not isinstance(out, str) or not out:
        return None
    ps = _lab_tool("pathsafe")
    if ps is not None:
        why = ps.check_output(out, what="--out")
        if why:
            refuse(f"{why}; nothing sent, no ledger row")
    st = _lab_tool("storage")
    if st is None:
        return None
    frames = max(1, int(frames or 1))
    wh = tuple(int(x) for x in (size or OUT_SIZE))
    try:
        try:
            if extra_mb and frames == 1:        # a mesh (GLB + sidecars): no frame sequence, just its reserve (#235)
                r = st.preflight(out, 1, None, mp4=False, png=False, extra_bytes=int(float(extra_mb) * 1024 * 1024))
            else:
                r = st.preflight(out, frames, wh, mp4=bool(mp4) and frames > 1,
                                 extra_bytes=int(float(extra_mb) * 1024 * 1024))
        except TypeError:                       # an older tools/storage.py without extra_bytes / png
            r = st.preflight(out, frames, wh, mp4=bool(mp4) and frames > 1,
                             exr_mb=(float(extra_mb) / frames) or None)
    except Exception as e:                  # noqa: BLE001  (an estimate: a broken one warns, the run goes on)
        warn(f"storage preflight failed ({type(e).__name__}: {e}): not checked")
        return None
    if not r["ok"]:
        refuse(f"{r['why']}; nothing sent, no ledger row")
    print(f"storage: {r['line']}", flush=True)
    return r


def free_before_queue(owner):
    """gpu_lock's on_wait callback (#168): this run has to wait for the GPU. When the holder is not one of comfy.py's
    own jobs (a Blender render, a bench) and ComfyUI has nothing running or pending, the models an earlier
    `run --keep-models` left in VRAM (~8 GB) only slow the holder down for as long as we wait: POST /free now, before
    the wait. Skipped while a comfy job holds the GPU (/free would unload the models under it) or ComfyUI has a job
    or does not answer. Best effort: never raises. -> True when /free was sent."""
    try:
        label = (owner or {}).get("label") or ""
        if owner and gpu_run.COMFY_LABEL.search(label):
            return False
        if gpu_run.comfy_idle(base_url()) is not True:
            return False
        call("POST", "/free", {"unload_models": True, "free_memory": True}, timeout=10)
        journal("free", reason="before-queue")
        who = gpu_run.describe(owner) if owner else "jobs ahead in the queue"
        print(f"comfy: ComfyUI is idle and the GPU is held by {who}: models unloaded (POST /free) before waiting in "
              "the GPU queue", file=sys.stderr, flush=True)
        return True
    except Exception as e:                  # noqa: BLE001  (advisory: the wait goes on either way)
        warn(f"could not unload ComfyUI's models before waiting for the GPU ({type(e).__name__}: {e})")
        return False


def hold_gpu(wid, eta=None):
    """Take the lab's GPU lock (tools/gpu_run.py) until main() returns: waits in the GPU queue while a Blender render
    or another job holds it. Refusal (exit 2, nothing sent, no ledger row) when it stays busy for FILM_GPU_WAIT
    seconds. eta: the job's GPU estimate (s; default: the one auto_timeout() was given), shown by `gpu_run.py
    status`; a long job (over LONG_JOB) says that it holds the GPU for the whole run, model loading included.
    Before the wait: free_before_queue() (#168). reclaim=False (#175): a comfy job needs ComfyUI's models, gpu_lock
    must never POST /free for it (so far only implied by the label)."""
    agent = (os.environ.get("FILM_AGENT") or "").strip()
    label = f"{agent + ': ' if agent else ''}comfy run {wid}"
    eta = eta if eta is not None else JOB_ETA.get("est")
    if eta and eta > LONG_JOB:
        print(f"long job (~{eta / 60:.0f} min): the GPU is held for the whole run (docs: local-video.md, long jobs)",
              flush=True)
    try:
        GPU_HOLD.enter_context(gpu_run.gpu_lock(label, gpu_run.default_wait(), eta=eta, on_wait=free_before_queue,
                                                reclaim=False))
    except gpu_run.GpuBusy as e:
        refuse(f"{e} (FILM_GPU_WAIT); nothing sent")


# --- estimate, timeout, job file, server-down detection, queue_and_wait (#91, #100) ----------------------------------
# H3 GPU seconds at 20 steps on the owner's RTX 5070 Ti (setup + decode included), every anchor measured
# (docs/knowledge/benchmarks-v1.md): 768p 124 frames 713 s (2026-11-25), 768p 192 frames 1601.5 s (h3-i2v first-last
# frame, 2026-11-29; #231: the 2700 s placeholder is gone); 480p 124 frames 235 s (the owner's Desktop logs), 480p 192
# frames 420 s (h3-r2v with guides, 2026-11-27). Between anchors the time is interpolated log-log, outside them
# extrapolated with the 768p slope (~1.85), and it scales linearly with the steps (the turbo LoRA's few steps included).
H3_ANCHORS = {"768p": [(124, 713.0), (192, 1601.5)], "480p": [(124, 235.0), (192, 420.0)]}
H3_STEPS = 20
TIMEOUT_FLOOR = 2400.0      # seconds: the smallest automatic --timeout (the old fixed default)
TIMEOUT_FACTOR = 3.0        # automatic --timeout = max(TIMEOUT_FLOOR, TIMEOUT_FACTOR x estimate)
LONG_JOB = 900.0            # an estimate above this (s) is a long job: said so, and its estimate goes into gpu.owner
JOB_ETA = {}                # {"est": seconds} of the job being prepared (set by auto_timeout, read by hold_gpu)
LOST_PROMPT = 30.0          # seconds our prompt may be neither queued, running nor in /history before it is lost
LOG_TAIL = 30               # server log lines printed when the server is lost
LOG_FAULT = re.compile(r"out of memory|outofmemory|cuda error|memoryerror|traceback|killed|segmentation fault|"
                       r"access violation|exception", re.I)


def h3_estimate(res, frames, steps):
    """GPU seconds of an H3 clip: res '768p'|'480p', frames, sampler steps (from H3_ANCHORS)."""
    pts = H3_ANCHORS.get(res) or H3_ANCHORS["768p"]
    (f0, s0), (f1, s1) = H3_ANCHORS["768p"][0], H3_ANCHORS["768p"][-1]
    slope = math.log(s1 / s0) / math.log(f1 / f0)
    frames = max(1, int(frames))
    if len(pts) > 1 and pts[0][0] <= frames <= pts[-1][0]:
        for (fa, sa), (fb, sb) in zip(pts, pts[1:]):
            if fa <= frames <= fb:
                k = math.log(sb / sa) / math.log(fb / fa)
                base = sa * (frames / fa) ** k
                break
    else:
        fa, sa = pts[0] if frames < pts[0][0] else pts[-1]
        base = sa * (frames / fa) ** slope
    return round(base * max(1, int(steps)) / H3_STEPS, 1)


def auto_timeout(a, est):
    """Seconds before `run` interrupts its prompt: an explicit --timeout wins, else max(TIMEOUT_FLOOR, TIMEOUT_FACTOR x
    est). Sets a.timeout (read by the poll loop) and prints the automatic value."""
    JOB_ETA["est"] = float(est or 0) or None      # hold_gpu() puts it into gpu.owner (status shows it)
    if getattr(a, "timeout_explicit", False):
        return a.timeout
    a.timeout = max(TIMEOUT_FLOOR, TIMEOUT_FACTOR * float(est or 0))
    print(f"timeout: auto {a.timeout:.0f} s (max({TIMEOUT_FLOOR:.0f}, {TIMEOUT_FACTOR:g} x estimate); --timeout S "
          "overrides)")
    return a.timeout


def pid_alive(pid):
    """True when a process with this pid runs. Windows: OpenProcess (os.kill would TERMINATE it), else kill 0."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.OpenProcess.restype = ctypes.c_void_p
            k.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            k.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
            k.CloseHandle.argtypes = [ctypes.c_void_p]
            h = k.OpenProcess(0x1000, False, pid)                    # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return ctypes.get_last_error() == 5                  # ERROR_ACCESS_DENIED: it exists
            try:
                code = ctypes.c_uint32()
                return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259    # STILL_ACTIVE
            finally:
                k.CloseHandle(h)
        except (OSError, AttributeError, ValueError):
            return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except (OSError, ValueError):
        return False


def state_dir():
    """Where server.json and events.jsonl live: FILM_COMFY_WORK, else the MAIN checkout's out/_comfy (one ComfyUI
    server is shared by every worktree, like the GPU lock)."""
    env = os.environ.get("FILM_COMFY_WORK")
    if env:
        return os.path.abspath(env)
    return os.path.join(gpu_run.main_checkout(), "out", "_comfy")


def server_json_path():
    return os.path.join(state_dir(), "server.json")


def read_server():
    """server.json written by `start` ({"pid", "started", "url", "log", "by"}), or None."""
    try:
        with open(server_json_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def journal(cmd, **kw):
    """One line in <state>/events.jsonl: what touched the shared server (start, free, interrupt, run start/end), who
    (FILM_AGENT, pid) and who held the GPU. Job labels only, never prompts or paths. Never raises."""
    try:
        owner = gpu_run.read_owner() or {}
        rec = {"t": ark.utc_now(), "cmd": cmd, "agent": (os.environ.get("FILM_AGENT") or "main")[:60],
               "pid": os.getpid(), "gpu_holder": gpu_run.clean_label(owner.get("label")) if owner else None}
        rec.update({k: v for k, v in kw.items() if v is not None})
        path = os.path.join(state_dir(), "events.jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:                       # noqa: BLE001  (a journal line must never break a job)
        pass


def events_between(t0, t1=None, limit=20):
    """The events.jsonl lines whose time is in [t0, t1] (epoch seconds), newest last."""
    out = []
    try:
        with open(os.path.join(state_dir(), "events.jsonl"), encoding="utf-8") as f:
            for line in f.readlines()[-500:]:
                try:
                    d = json.loads(line)
                    t = datetime.datetime.fromisoformat(str(d.get("t")).replace("Z", "+00:00")).timestamp()
                except (ValueError, TypeError):
                    continue
                if t >= t0 - 1 and (t1 is None or t <= t1 + 1):
                    out.append(d)
    except OSError:
        pass
    return out[-limit:]


def server_log():
    """The ComfyUI log to show: server.json "log", else the newest <work>/server-*.log, else <work>/server.log, else
    FILM_COMFY_LOG, else the newest <FILM_COMFY_HOME>/logs/*.log (Comfy Desktop's own server). None when none exists."""
    srv = read_server() or {}
    cands = [srv.get("log")]
    for d in dict.fromkeys([comfy_work(), state_dir()]):
        dated = sorted(glob.glob(os.path.join(d, "server-*.log")), key=lambda p: (os.path.getmtime(p), p))
        cands += dated[-1:] + [os.path.join(d, "server.log")]
    cands.append(os.environ.get("FILM_COMFY_LOG"))
    home = comfy_home()
    if home:
        logs = sorted(glob.glob(os.path.join(home, "logs", "*.log")), key=os.path.getmtime)
        cands += logs[-1:]
    return next((p for p in cands if p and os.path.isfile(p)), None)


def port_open(timeout=2.0):
    """True when something accepts a TCP connection on FILM_COMFY_URL's host:port."""
    u = urllib.parse.urlparse(base_url())
    try:
        with socket.create_connection((u.hostname or "127.0.0.1", u.port or 80), timeout=timeout):
            return True
    except OSError:
        return False


def gpu_health_events(since):
    """Windows GPU resets/bugchecks since `since` (epoch s) from tools/gpu_health.py, or [] (not Windows, missing)."""
    path = os.path.join(os.path.dirname(HERE), "gpu_health.py")
    if not os.path.isfile(path):
        return []
    try:
        import importlib.util
        sp = importlib.util.spec_from_file_location("film_gpu_health", path)
        mod = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(mod)
        return mod.events_since(since) or []
    except Exception:                       # noqa: BLE001  (diagnostics only)
        return []


def lost_server(pid, err, t0, job=None, srv0=None):
    """Polling lost the server (#91): classify, show the evidence. -> (category, note). category: server-down
    (nothing listens), server-unresponsive (the port is open, /system_stats does not answer), server-restarted
    (server.json names another server than at the job's start), prompt-lost (the server answers but forgot our
    prompt), poll-errors (the server answers, /history keeps failing). Prints the server log's tail and the
    events.jsonl lines of the job's window; a GPU reset (Windows event) refines the category."""
    wall0 = time.time() - (time.monotonic() - t0)
    up = system_stats() is not None
    srv = read_server()
    changed = bool(srv and srv0 is not None and (srv.get("pid"), srv.get("started")) != (srv0.get("pid"),
                                                                                         srv0.get("started")))
    if srv and srv0 is None and _iso_after(srv.get("started"), wall0):
        changed = True                      # no server.json at the start, one written during the job
    if not up:
        cat = "server-unresponsive" if port_open() else "server-down"
    elif changed:
        cat = "server-restarted"
    else:
        cat = "prompt-lost" if err is None else "poll-errors"
    bits = []
    for ev in gpu_health_events(wall0):
        what = ev.get("kind") or "GPU event"
        code = ev.get("code")
        at = str(ev.get("time") or "")[11:16]
        bits.append(f"GPU {what}{' ' + str(code) if code else ''}{' at ' + at if at else ''}")
    if bits:
        cat_note = f"{cat} ({'; '.join(bits[:3])})"
    else:
        cat_note = cat
    log = server_log()
    fault = None
    if log:
        tail = _tail(log, LOG_TAIL)
        fault = next((l.strip() for l in reversed(tail.splitlines()) if LOG_FAULT.search(l)), None)
        print(f"comfy: last {LOG_TAIL} lines of {log}:\n{tail}", file=sys.stderr)
    else:
        print("comfy: no ComfyUI server log found (server.json, out/_comfy/server-*.log, FILM_COMFY_LOG)",
              file=sys.stderr)
    evs = [e for e in events_between(wall0) if e.get("pid") != os.getpid()]
    if evs:
        print("comfy: other events on the shared server during this job (events.jsonl):", file=sys.stderr)
        for e in evs:
            print("  " + " · ".join(f"{k}={e[k]}" for k in ("t", "cmd", "agent", "pid", "gpu_holder") if e.get(k)),
                  file=sys.stderr)
    note = f"reason={cat_note}"
    if err is not None:
        note += f"; polling stopped: {err}"
    if fault:
        note += f"; log: {' '.join(fault.split())[:160]}"
    if evs:
        note += "; events: " + ", ".join(f"{e.get('cmd')} by {e.get('agent')}" for e in evs[-3:])
    return cat, note


def _iso_after(text, t):
    try:
        return datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp() > t
    except (TypeError, ValueError):
        return False


def job_path(a):
    return a.out + ".job.json"


def run_argv(a, seed):
    """The `run` arguments to record for --resume: as typed, --dry-run left out, --seed pinned to the seed used."""
    out, skip = [], False
    raw = list(getattr(a, "run_argv", None) or [])
    for i, tok in enumerate(raw):
        if skip:
            skip = False
            continue
        if tok in ("--seed",):
            skip = True
            continue
        if tok.startswith("--seed=") or tok == "--dry-run":
            continue
        out.append(tok)
    return out + (["--seed", str(seed)] if seed is not None else [])      # moge, da3, mesh-solid have no seed


def workflow_sha(wid):
    p = os.path.join(WORKFLOWS, f"{wid}.json")
    return sha256_file(p) if os.path.isfile(p) else None


def write_job(a, job, *, rid, pid):
    """<out>.job.json (status running) before POST /prompt: what --resume needs to send the same graph again."""
    rec = {"tool": "tools/comfy/comfy.py", "workflow": a.workflow, "argv": run_argv(a, job.get("seed")),
           "cwd": os.getcwd(), "out": os.path.abspath(a.out), "seed": job.get("seed"), "req": rid, "prompt_id": pid,
           "plan_sha256": job.get("plan_sha256"), "workflow_file_sha256": workflow_sha(a.workflow),
           "inputs": {k: v for k, v in (job.get("inputs") or {}).items()}, "ledger": a.ledger,
           "created": ark.utc_now(), "status": "running", "run_pid": os.getpid()}
    if getattr(a, "resume_of", None):
        rec["resume_of"] = a.resume_of
    try:
        write_json_atomic(job_path(a), rec)
    except OSError as e:
        warn(f"could not write {job_path(a)} ({e}): --resume will not be possible for this job")


def job_status(a, status, reason="", gpu_s=None):
    """Mark the job file failed/interrupted (kept for --resume)."""
    path = job_path(a)
    try:
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
        rec.update(status=status, reason=reason, ended=ark.utc_now())
        if gpu_s is not None:
            rec["gpu_s"] = gpu_s
        write_json_atomic(path, rec)
    except (OSError, ValueError):
        pass


def job_done(a):
    """The job's outputs are saved: its <out>.job.json goes."""
    with contextlib.suppress(OSError):
        os.remove(job_path(a))


def resume_tag(a):
    """'resume-of=<req>' for the ledger note of a --resume run, else ''."""
    return f"resume-of={a.resume_of}" if getattr(a, "resume_of", None) else ""


def resume_check(a, plan_sha):
    """--resume: the graph this run would send (placeholder upload names) must be the recorded one (exit 2)."""
    job = getattr(a, "resume_job", None)
    if job and job.get("plan_sha256") and plan_sha != job["plan_sha256"]:
        refuse(f"--resume: the graph differs from the recorded job (plan sha {plan_sha[:12]} != "
               f"{job['plan_sha256'][:12]}: the code or a default changed); run it as a new job instead")


def load_resume(path):
    """--resume FILE (the job file, or the output path next to it) -> the job dict; refusals exit 2."""
    jp = path if path.endswith(".job.json") else path + ".job.json"
    try:
        with open(jp, encoding="utf-8") as f:
            job = json.load(f)
    except (OSError, ValueError) as e:
        refuse(f"--resume {path}: no readable job file {jp} ({e})")
    if not isinstance(job, dict) or not isinstance(job.get("argv"), list) or not job.get("workflow"):
        refuse(f"--resume {jp}: not a comfy.py job file")
    if job.get("status") == "running" and pid_alive(job.get("run_pid")) and job.get("run_pid") != os.getpid():
        refuse(f"--resume {jp}: its run (pid {job.get('run_pid')}) is still running")
    if job.get("workflow_file_sha256") and workflow_sha(job["workflow"]) != job["workflow_file_sha256"]:
        refuse(f"--resume {jp}: tools/comfy/workflows/{job['workflow']}.json changed since the job; run it as a new "
               "job instead")
    for p, sha in (job.get("inputs") or {}).items():
        if not os.path.isfile(p):
            refuse(f"--resume {jp}: input {p} is gone")
        if sha and sha256_file(p) != sha:
            refuse(f"--resume {jp}: input {p} changed since the job (sha256 differs); run it as a new job instead")
    out = job.get("out")
    if out and (os.path.isfile(out) and os.path.getsize(out) > 0 or os.path.isfile(out + ".json")):
        refuse(f"--resume {jp}: {out} exists now (versions only go up)")
    return jp, job


def resume_argv(argv):
    """`run --resume F [--dry-run] [--review B] [--timeout S]` -> (the recorded run argv + those flags, job)."""
    rest = list(argv[1:])
    i = rest.index("--resume") if "--resume" in rest else next(
        (n for n, t in enumerate(rest) if t.startswith("--resume=")), None)
    if rest[i].startswith("--resume="):
        path, extra = rest[i].split("=", 1)[1], rest[:i] + rest[i + 1:]
    else:
        if i + 1 >= len(rest):
            refuse("--resume needs the job file (<out>.job.json) or the output path")
        path, extra = rest[i + 1], rest[:i] + rest[i + 2:]
    allowed, n = [], 0
    while n < len(extra):
        tok = extra[n]
        key = tok.split("=", 1)[0]
        if tok == "--dry-run":
            allowed.append(tok)
        elif key in ("--review", "--timeout"):
            if "=" in tok:
                allowed.append(tok)
            elif n + 1 < len(extra):
                allowed += [tok, extra[n + 1]]
                n += 1
            else:
                refuse(f"{tok} needs a value")
        else:
            refuse(f"--resume replays the recorded job: only --dry-run, --review and --timeout may be added, not {tok}")
        n += 1
    jp, job = load_resume(path)
    if job.get("cwd") and os.path.isdir(job["cwd"]) and os.path.normcase(os.getcwd()) != os.path.normcase(job["cwd"]):
        print(f"comfy: --resume runs in the job's folder {job['cwd']} (relative paths of the recorded command)")
        os.chdir(job["cwd"])
    print(f"comfy: resuming {jp} (req {str(job.get('req', '?'))[:12]}, seed {job.get('seed')}, "
          f"status {job.get('status')}{', ' + job['reason'] if job.get('reason') else ''})")
    return ["run"] + list(job["argv"]) + allowed, job


def _prompt_refusal(e):
    detail = e.body or str(e)
    try:
        j = json.loads(e.body or "")
        errs = [f"{n}: " + "; ".join(x.get("message", "") + " " + str(x.get("details", ""))
                                     for x in v.get("errors", [])) for n, v in (j.get("node_errors") or {}).items()]
        detail = (j.get("error") or {}).get("message", "") + (" | " + " | ".join(errs) if errs else "")
    except (ValueError, AttributeError):
        pass
    return detail


def queue_and_wait(a, graph, *, pid, client_id, rid, final, est, hook=None, steps=None, t0=None, job=None):
    """POST /prompt, then poll /history until the prompt ends (server-down / unresponsive / restarted detection,
    timeout, log tail, events.jsonl). -> (entry, wall_seconds) when the prompt finished with status success and no
    execution_error / execution_interrupted; else None AFTER it called final(status, note, usage, cat=...) itself
    (the caller returns FAILED). job = {"seed", "inputs": {path: sha256}, "plan_sha256"}: <a.out>.job.json is written
    (status running) before POST and kept with status/reason on failure. steps: a started StepListener (sampler
    progress) or None (progress by time and queue state). Polls every POLL_SECONDS; a.timeout is the limit."""
    t0 = time.monotonic() if t0 is None else t0
    wid = getattr(a, "workflow", None)
    resume_cmd = f"python tools/comfy/comfy.py run --resume {job_path(a)}"

    def fail(status, note, usage="", cat=None, reason=None):
        if job is not None:
            note = f"{note}; resume: {resume_cmd}"
        final(status, note, usage, cat=cat)
        if job is not None:                 # after final(): the caller's final may mark the job with its category
            m = re.search(r"gpu_s=([\d.]+)", usage or "")
            job_status(a, status, reason or cat or status, float(m.group(1)) if m else None)
        journal("run-end", prompt_id=pid, workflow=wid, status=status, reason=reason or cat)
        return None

    if job is not None:
        rj = getattr(a, "resume_job", None)
        if rj and rj.get("plan_sha256") and job.get("plan_sha256") != rj["plan_sha256"]:
            final("failed", "resume refused: the graph differs from the recorded job", cat="resume refused")
            return None
        write_job(a, job, rid=rid, pid=pid)
    srv0 = read_server()
    journal("run-start", prompt_id=pid, workflow=wid, req=rid[:12])

    def publish_steps(el):
        if steps is None:
            return
        for v, m in steps.drain():
            print(f"step {v}/{m} elapsed {int(el)}s", flush=True)
            if hook and m:
                hook.update(min(0.99, v / m), f"step {v}/{m} · {int(el)} s", force=True, step=v, steps=m,
                            eta=round(el / v * (m - v), 1) if v else None)

    try:
        call("POST", "/prompt", {"prompt": graph, "client_id": client_id, "prompt_id": pid})
    except ComfyError as e:
        if e.status is None:                # nothing answered: the server is gone, not a refusal of the graph
            cat, note = lost_server(pid, e, t0, job, srv0)
            print(f"ComfyUI did not take the prompt ({e}): {cat}", file=sys.stderr)
            if job is not None:
                print(f"resume: {resume_cmd}", file=sys.stderr)
            return fail("failed", note, cat="server down", reason=cat)
        detail = _prompt_refusal(e)
        print(f"ComfyUI refused the prompt: {detail}", file=sys.stderr)
        return fail("failed", "prompt refused by ComfyUI: " + " ".join(detail.split())[:300], cat="prompt refused",
                    reason="prompt refused")
    print(f"queued prompt {pid} (req {rid[:12]})"
          + (" · no websocket: progress by time" if steps is not None and not steps.ok else ""), flush=True)
    entry, last_state, last_print, errors, missing_since, last_q = None, None, 0.0, 0, None, -1e9
    while True:
        el = time.monotonic() - t0
        try:
            hist = call("GET", f"/history/{pid}")
            errors = 0
        except ComfyError as e:
            errors += 1
            if errors > POLL_ERRORS:
                gone = wait_gone(pid)           # the GPU lock stays held while the prompt may still run
                cat, note = lost_server(pid, e, t0, job, srv0)
                usage = f"gpu_s={round(el, 1)}"
                print(f"lost the server while polling ({e}): {cat}; {gone}", file=sys.stderr)
                if job is not None:
                    print(f"resume: {resume_cmd}", file=sys.stderr)
                return fail("failed", f"{note}; {gone}", usage,
                            cat="server lost" if cat == "poll-errors" else "server down", reason=cat)
            hist = {}
        entry = hist.get(pid)
        st = (entry or {}).get("status") or {}
        if entry and (st.get("completed") or st.get("status_str") in ("success", "error")):
            break
        if el > a.timeout:
            note = stop_prompt(pid)
            print(f"timeout after {a.timeout:g}s: prompt {pid} stopped ({note})", file=sys.stderr)
            return fail("interrupted", f"timeout after {a.timeout:g}s ({note})", f"gpu_s={round(el, 1)}",
                        cat="timeout", reason="timeout")
        publish_steps(el)
        stepping = steps is not None and steps.ok and steps.last is not None
        s = None
        if not stepping or el - last_q >= LOST_PROMPT / 2:
            s = queue_state(pid)
            last_q = el
        if s is not None and not stepping:
            if hook and not (steps is not None and steps.last):
                hook.update(min(0.99, el / est) if est else 0.0, f"{s} · {int(el)} s / ~{int(est)} s")
            if s != last_state or el - last_print >= PROGRESS_SECONDS:
                print(f"step {s} elapsed {int(el)}s", flush=True)
                last_state, last_print = s, el
        if s == "waiting" and not entry:        # neither queued, running nor in the history: the server forgot it
            missing_since = el if missing_since is None else missing_since
            if el - missing_since >= LOST_PROMPT:
                cat, note = lost_server(pid, None, t0, job, srv0)
                print(f"prompt {pid} is no longer known to ComfyUI: {cat}", file=sys.stderr)
                if job is not None:
                    print(f"resume: {resume_cmd}", file=sys.stderr)
                return fail("failed", note, f"gpu_s={round(el, 1)}", cat="server down", reason=cat)
        elif s is not None:
            missing_since = None
        time.sleep(POLL_SECONDS)
    wall = time.monotonic() - t0
    if steps is not None:
        steps.wait_last()
        publish_steps(wall)
    gpu = gpu_seconds(entry, wall)
    usage = f"gpu_s={gpu:g}"
    msgs = exec_messages(entry)
    if st.get("status_str") != "success" or "execution_error" in msgs or "execution_interrupted" in msgs:
        if "execution_interrupted" in msgs:
            print(f"prompt {pid} was interrupted", file=sys.stderr)
            return fail("interrupted", "interrupted on the server", usage, cat="interrupted on the server",
                        reason="interrupted on the server")
        err = msgs.get("execution_error") or {}
        why = f"{err.get('node_type', '?')} (node {err.get('node_id', '?')}): {err.get('exception_message', st)}"
        print(f"ComfyUI execution error: {why}", file=sys.stderr)
        return fail("failed", "execution error: " + " ".join(str(why).split())[:300], usage, cat="execution error",
                    reason="execution error")
    journal("run-end", prompt_id=pid, workflow=wid, status="done")
    return entry, wall


class StepListener(threading.Thread):
    """ComfyUI's websocket (/ws?clientId=...) read in a thread with the standard library: the sampler's `progress`
    messages of our prompt land in .steps as (value, max). Optional: when the socket cannot be opened, .ok is False
    and the caller falls back to the time estimate. Text frames only (binary preview frames are skipped)."""

    def __init__(self, client_id, node=None):
        super().__init__(daemon=True)
        self.client_id, self.node, self.prompt_id = client_id, node, None
        self.steps = queue.Queue()
        self.last = None                    # the newest (value, max) seen
        self.sock, self.buf, self.ok, self._stop = None, b"", False, False

    def connect(self, timeout=5.0):
        u = urllib.parse.urlparse(base_url())
        if u.scheme != "http" or not u.hostname:
            return False
        try:
            s = socket.create_connection((u.hostname, u.port or 80), timeout=timeout)
        except OSError:
            return False
        try:
            key = base64.b64encode(os.urandom(16)).decode()
            s.sendall((f"GET /ws?clientId={urllib.parse.quote(self.client_id)} HTTP/1.1\r\n"
                       f"Host: {u.hostname}:{u.port or 80}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                       f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = s.recv(4096)
                if not chunk:
                    raise OSError("closed during the handshake")
                head += chunk
                if len(head) > 65536:
                    raise OSError("handshake too long")
            head, _, rest = head.partition(b"\r\n\r\n")
            want = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest())
            if b" 101" not in head.split(b"\r\n")[0] or want not in head:
                raise OSError("not a websocket upgrade")
            s.settimeout(0.5)
            self.sock, self.buf, self.ok = s, rest, True
            return True
        except OSError:
            s.close()
            return False

    def _recv(self, n):
        while len(self.buf) < n:
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                if self._stop:
                    raise EOFError
                continue
            if not chunk:
                raise EOFError
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send(self, op, payload=b""):
        mask = os.urandom(4)
        head = bytes([0x80 | op, 0x80 | len(payload)])          # control frames: payload < 126 bytes
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def run(self):
        text, msg = False, b""
        try:
            while not self._stop:
                b0, b1 = self._recv(2)
                op, n = b0 & 0x0F, b1 & 0x7F
                if n == 126:
                    n = struct.unpack(">H", self._recv(2))[0]
                elif n == 127:
                    n = struct.unpack(">Q", self._recv(8))[0]
                mask = self._recv(4) if b1 & 0x80 else None
                data = self._recv(n)
                if mask:
                    data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
                if op == 0x8:
                    break
                if op == 0x9:
                    self._send(0xA, data[:125])
                    continue
                if op in (0x1, 0x2):
                    text, msg = op == 0x1, b""
                if text and op in (0x0, 0x1):
                    msg += data
                    if b0 & 0x80:
                        self._message(msg)
                        msg = b""
        except (EOFError, OSError, ValueError, AttributeError, struct.error):
            pass
        finally:
            self.close()

    def _message(self, raw):
        try:
            m = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return
        if not isinstance(m, dict) or m.get("type") != "progress":
            return
        d = m.get("data") or {}
        if self.prompt_id and d.get("prompt_id") not in (None, self.prompt_id):
            return
        if self.node is not None and d.get("node") not in (None, self.node):
            return
        try:
            step = (int(d["value"]), int(d["max"]))
        except (KeyError, TypeError, ValueError):
            return
        self.last = step
        self.steps.put(step)

    def drain(self):
        out = []
        while True:
            try:
                out.append(self.steps.get_nowait())
            except queue.Empty:
                return out

    def wait_last(self, timeout=1.0):
        """Wait (a little) until the sampler's last step was read: the socket may trail the /history poll."""
        t0 = time.monotonic()
        while self.is_alive() and time.monotonic() - t0 < timeout and not (self.last and self.last[0] >= self.last[1]):
            time.sleep(0.02)

    def close(self):
        self._stop = True
        s, self.sock = self.sock, None
        if s:
            with contextlib.suppress(OSError):
                s.close()


class _Helpers:
    """This module's globals as live attributes (tests patch them): the `c` handed to tools/comfy/mesh3d.py."""

    def __getattr__(self, name):
        try:
            return globals()[name]
        except KeyError:
            raise AttributeError(name) from None


def mesh3d():
    """tools/comfy/mesh3d.py: `run` and `workflows` of the image-to-3D workflows (meta kind "mesh"), loaded on use."""
    import importlib.util
    sp = importlib.util.spec_from_file_location("film_comfy_mesh3d", os.path.join(HERE, "mesh3d.py"))
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


# Run flags that belong to some workflows only: argparse dest -> the workflow ids that take it. Any other workflow
# refuses the flag at the top of run() (foreign_flags), so a module never sees a flag that is not its own.
MODULE_FLAGS = {
    "octree": ("hunyuan3d",),
    "allow_bg": ("hunyuan3d", "trellis2", "pixal3d", "pixal3d-mv"),
    "detail": ("moge", "moge-pano"),
    "fov": ("moge", "pixal3d", "pixal3d-mv"),
    "refine": ("moge", "moge-pano"),
    "edge": ("moge", "moge-pano"),
    "video": ("da3",),
    "work_px": ("da3",),
    "voxel_res": ("trellis2", "pixal3d", "pixal3d-mv"),
    "faces": ("trellis2", "pixal3d", "pixal3d-mv"),
    "texture_size": ("trellis2", "pixal3d", "pixal3d-mv"),
    "views": ("pixal3d", "pixal3d-mv"),
    "mesh": ("mesh-solid",),
    "remesh_res": ("mesh-solid",),
    "fill": ("mesh-solid",),
    "holes": ("mesh-solid",),
    "drop_small": ("mesh-solid",),
    "revoxel": ("mesh-solid",),
}


def foreign_flags(a, wid):
    """['--flag (workflows)', ...] of the MODULE_FLAGS set on the command line that workflow `wid` does not take."""
    out = []
    for dest, wids in MODULE_FLAGS.items():
        v = getattr(a, dest, None)
        if v is not None and v is not False and wid not in wids:
            out.append(f"--{dest.replace('_', '-')} ({', '.join(wids)})")
    return out


def comfy_module(stem):
    """tools/comfy/<stem>.py of a meta "module" (run/describe), loaded on use; refused when it is not there."""
    import importlib.util
    path = os.path.join(HERE, f"{stem}.py")
    if not re.fullmatch(r"[a-z][a-z0-9_]*", str(stem)) or not os.path.isfile(path):
        refuse(f"workflow module {stem!r}: no tools/comfy/{stem}.py")
    sp = importlib.util.spec_from_file_location(f"film_comfy_{stem}", path)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


def run(a):
    wid = a.workflow
    if getattr(a, "lora", None) and wid != "qwen-edit":
        refuse(f"{wid}: --lora is qwen-edit only (extra LoRAs of the image edit)")
    template, meta, wf_sha = load_workflow(wid)
    bad = foreign_flags(a, wid)
    if bad:
        refuse(f"{wid}: {', '.join(bad)}: flag(s) of other workflows, not of {wid}")
    if meta.get("module"):
        return comfy_module(meta["module"]).run(_Helpers(), a, wid, template, meta, wf_sha)
    if meta.get("kind") == "mesh":
        return mesh3d().run(_Helpers(), a, wid, template, meta, wf_sha)
    if meta.get("kind") == "image":
        return run_image(a, wid, template, meta, wf_sha)
    plan = check_inputs(a, meta, wid)
    ledger_args(a)
    has_image = bool(a.image)
    prompt = assemble_prompt(a, meta, has_image)
    lock = load_lock()
    w, h = plan["width"], plan["height"]
    values = {"prompt": prompt, "width": w, "height": h, "frames": plan["frames"], "seed": plan["seed"],
              "steps": plan["steps"], "fps": float(plan["fps"]), "prefix": f"film-lab/{wid}",
              "ref_size": plan["ref_size"], "turbo": plan["turbo"],
              "image": "<start>" if a.image else None, "last": "<end>" if a.last else None,
              "refs": [f"<ref{i + 1}>" for i in range(len(plan["refs"]))],
              "guides": [(idx, f"<guide{i + 1}>") for i, (idx, _) in enumerate(plan["guides"])]}
    graph = build_graph(template, meta, values)
    bad = disallowed(graph) or dangling(graph)
    if bad:
        refuse(f"{wid}: filled graph is not runnable: {', '.join(bad)}")
    plan_sha = graph_sha(graph)             # placeholder upload names: the same for every run of the same command
    resume_check(a, plan_sha)
    models = model_entries(graph, lock)
    model = MODEL_PREFIX + wid
    print(f"workflow {wid} ({model}) · {len(graph)} nodes · {w}x{h} ({plan['res']}) · {plan['frames']} frames "
          f"= {plan['clip_seconds']:g} s at {plan['fps']} fps · steps {plan['steps']}"
          f"{' (turbo LoRA)' if plan['turbo'] else ''} · seed {plan['seed']}")
    for label, path in (("start", a.image), ("end", a.last)):
        if path:
            sw, sh = image_size(path)
            box = crop_box(sw, sh, w, h)
            print(f"{label} frame {path}: {sw}x{sh} -> center crop {box[2] - box[0]}x{box[3] - box[1]} -> {w}x{h} lanczos")
    for i, p in enumerate(plan["refs"], 1):
        print(f"<Picture {i}> {p} (ref_image_size {plan['ref_size']})")
    for idx, p in plan["guides"]:
        print(f"guide frame {idx} ({idx / plan['fps']:.2f} s): {p} -> {w}x{h} lanczos")
    print("models: " + ", ".join(f for *_, f in models))
    est = h3_estimate(plan["res"], plan["frames"], plan["steps"])
    print(f"estimate ~{est / 60:.1f} min of GPU (estimate; measure)")
    auto_timeout(a, est)
    mdir = models_dir(layout(comfy_home()))
    if a.dry_run:
        if mdir and os.path.isdir(mdir):
            for _, _, _, entry, f in models:
                if not find_model(mdir, entry["folder"] if entry else "", f):
                    warn(f"model file not found under {mdir}: {f}")
        print("prompt:\n  " + prompt.replace("\n", "\n  "))
        print("dry-run: nothing uploaded or queued, no ledger row")
        return 0
    stats = system_stats()
    if stats is None:
        refuse(f"ComfyUI is not reachable at {base_url()}: start it with `python tools/comfy/comfy.py start` "
               "(nothing sent)")
    if not offline_flag(stats):
        warn("this ComfyUI was not started with --offline: paid partner nodes are loaded (run never queues them: "
             "allow list)")
    try:
        problems = server_problems(graph, models)
    except ComfyError as e:
        refuse(f"/object_info failed ({e}); nothing sent")
    if problems:
        refuse("the server cannot run this graph, nothing sent:\n  " + "\n  ".join(problems))
    out_gate(a, plan["frames"], (w, h), mp4=True)
    hold_gpu(wid)
    recheck_outputs(a, plan["frames_dir"] if a.keep_frames else None)
    rid = ark.new_req()
    tmpdir = tempfile.mkdtemp(prefix="film-comfy-")
    try:
        uploads, inputs, todo = {}, {}, []
        for key, path, prep in ([("image", a.image, True), ("last", a.last, True)]
                                + [(f"ref{i + 1}", p, False) for i, p in enumerate(plan["refs"])]
                                + [(f"guide{i + 1}", p, True) for i, (_, p) in enumerate(plan["guides"])]):
            if not path:
                continue
            if prep:            # every frame is prepared before the first upload: a refusal here sends nothing
                src = os.path.join(tmpdir, f"{key}.png")
                try:
                    prepare_frame(path, w, h, src)
                except ImportError:
                    refuse("Pillow is needed to crop/resize frames: pip install Pillow (nothing sent)")
                except Exception as e:      # an image Pillow cannot read
                    refuse(f"cannot prepare {path} ({type(e).__name__}: {e}); nothing sent")
                name = f"film-lab_{rid[:12]}_{key}.png"
            else:
                src, name = path, f"film-lab_{rid[:12]}_{key}{os.path.splitext(path)[1].lower()}"
            todo.append((key, path, src, name))
        try:
            for key, path, src, name in todo:
                uploads[key] = upload(src, name)
                inputs[key] = {"path": path, "sha256": sha256_file(path), "size": list(image_size(path)),
                               "uploaded": uploads[key], "uploaded_sha256": sha256_file(src)}
        except ComfyError as e:
            refuse(f"upload failed ({e}); nothing queued, no ledger row")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    values.update(image=uploads.get("image"), last=uploads.get("last"),
                  refs=[uploads[f"ref{i + 1}"] for i in range(len(plan["refs"]))],
                  guides=[(idx, uploads[f"guide{i + 1}"]) for i, (idx, _) in enumerate(plan["guides"])])
    graph = build_graph(template, meta, values)
    gsha = graph_sha(graph)
    pid = str(uuid.uuid4())
    req = {"kind": "video", "model": model, "size": f"{w}x{h}", "seconds": f"{plan['clip_seconds']:g}", "count": 1,
           "out": a.out, "task_id": pid}
    seed_note = "; ".join(x for x in (f"seed={plan['seed']}", resume_tag(a)) if x)
    job = {"seed": plan["seed"], "inputs": {v["path"]: v["sha256"] for v in inputs.values()}, "plan_sha256": plan_sha}
    ark.make_out_dir(a.out)
    hook = None
    ark.reserve(a, req, rid, tag=seed_note)
    t0 = time.monotonic()
    state = {"logged": False}
    if not a.keep_models:
        GPU_HOLD.callback(free_models)      # runs before the lock is released (ExitStack: last in, first out)

    def final(status, note="", usage="", cat=None):
        """The ledger row (full detail). The review server is public: it gets a fixed category only (`cat`), never
        the note (paths, exception text, prompt text, node_errors stay in the ledger and on stderr)."""
        if not state["logged"]:
            ark.log_row(a, req, rid, status, "; ".join(x for x in (seed_note, note) if x), usage=usage)
            state["logged"] = True
            if status != "ok":
                job_status(a, status, cat or status)
            if hook and status != "ok":
                hook.failed(f"{status}: {cat}" if cat else status)

    try:                                    # everything after the pending row: an interrupt writes the final row
        hook = review_hook(a)
        if hook:
            hook.key = f"comfy-{pid}"      # the review monitor links ComfyUI's running prompt to this build by it
            hook.start(f"{wid} · {plan['frames']} frames {w}x{h} · ~{est / 60:.0f} min GPU (estimate)")
        got = queue_and_wait(a, graph, pid=pid, client_id="film-lab-" + rid[:12], rid=rid, final=final, est=est,
                             hook=hook, t0=t0, job=job)
        if got is None:
            return FAILED
        entry, wall = got
        gpu = gpu_seconds(entry, wall)
        usage = f"gpu_s={gpu:g}"
        item = find_output(entry, meta["output"]["node"])
        if not item:
            final("failed", "no mp4 in the prompt's history outputs", usage, cat="no output")
            print("the prompt finished but its history lists no mp4 output", file=sys.stderr)
            return FAILED
        try:
            download_view(item, a.out)
        except (ComfyError, OSError) as e:
            final("failed", f"download failed: {e}; the clip is in ComfyUI's output folder: "
                            f"{item.get('subfolder', '')}/{item['filename']}", usage, cat="download failed")
            print(f"DOWNLOAD FAILED ({e}); the clip is in ComfyUI's output folder as "
                  f"{item.get('subfolder', '')}/{item['filename']}", file=sys.stderr)
            return FAILED
        sidecar = {
            "tool": "tools/comfy/comfy.py", "workflow": wid, "model": model, "workflow_file_sha256": wf_sha,
            "graph_sha256": gsha, "prompt_id": pid, "req": rid, "seed": plan["seed"], "prompt": prompt,
            "width": w, "height": h, "res": plan["res"], "frames": plan["frames"], "fps": plan["fps"],
            "seconds_asked": plan["seconds"], "seconds": plan["clip_seconds"], "steps": plan["steps"],
            "turbo": plan["turbo"], "ref_image_size": plan["ref_size"] if meta.get("refs") else None,
            "guides": [{"frame": idx, "seconds": round(idx / plan["fps"], 3), "image": p}
                       for idx, p in plan["guides"]],
            "inputs": inputs,
            "models": [{"file": f, "folder": e["folder"] if e else None, "size": e.get("size") if e else None,
                        "sha256": e.get("sha256") if e else None} for _, _, _, e, f in models],
            "comfyui": {"version": stats.get("system", {}).get("comfyui_version"),
                        "pytorch": stats.get("system", {}).get("pytorch_version"),
                        "python": (stats.get("system", {}).get("python_version") or "").split(" ")[0],
                        "device": ((stats.get("devices") or [{}])[0]).get("name"), "offline": offline_flag(stats),
                        "url": base_url()},
            "gpu_seconds": gpu, "wall_seconds": round(wall, 1), "output": item, "created": ark.utc_now(),
            "graph": graph,
        }
        write_json_atomic(a.out + ".json", sidecar)
        job_done(a)
        final("ok", "", usage)
        if hook:
            hook.finish([{"label": os.path.splitext(os.path.basename(a.out))[0], "video": a.out,
                          "frames": plan["frames"], "fps": plan["fps"], "duration": plan["clip_seconds"],
                          "engine": model}], gpu_s=gpu, message=f"{gpu:g} GPU s")
        print(f"saved {a.out} ({plan['clip_seconds']:g} s, {gpu:g} GPU s) + {os.path.basename(a.out)}.json")
        if a.keep_frames:
            os.makedirs(plan["frames_dir"], exist_ok=True)
            cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", a.out,
                   os.path.join(plan["frames_dir"], "%06d.png")]
            if subprocess.run(cmd).returncode != 0:
                warn(f"ffmpeg could not write the frames to {plan['frames_dir']} (the clip is saved)")
            else:
                print(f"frames in {plan['frames_dir']}")
        return 0
    except BaseException as e:
        if not state["logged"]:
            if isinstance(e, ark.Interrupted):
                final("interrupted", f"{e} ({stop_prompt(pid)})", f"gpu_s={round(time.monotonic() - t0, 1)}",
                      cat="stopped")
            else:
                final("failed", ark.err_note(e), cat=f"error ({type(e).__name__})")
        raise


# --- run: image workflows (qwen-t2i) ----------------------------------------------------------------------------------
def parse_size(text, meta, wid):
    m = re.fullmatch(r"\s*(\d+)\s*[xX]\s*(\d+)\s*", str(text))
    if not m:
        refuse(f"--size {text!r}: use WxH, e.g. --size 1664x928")
    w, h = int(m.group(1)), int(m.group(2))
    mult, lo, hi = meta["size_multiple"], meta["size"]["min"], meta["size"]["max"]
    if w % mult or h % mult:
        refuse(f"--size {w}x{h}: {wid} needs multiples of {mult} "
               f"(e.g. {max(mult, round(w / mult) * mult)}x{max(mult, round(h / mult) * mult)})")
    if not (lo <= w <= hi and lo <= h <= hi):
        refuse(f"--size {w}x{h}: each side must be {lo}..{hi}")
    trained = meta["size"].get("trained") or []
    if trained and [w, h] not in trained:
        warn(f"{w}x{h} is not one of {wid}'s trained sizes ({', '.join(f'{x}x{y}' for x, y in trained)})")
    return w, h


def read_text_prompt(a):
    """--prompt TEXT, or the whole of --prompt-file (UTF-8 text) for an image workflow."""
    text = a.prompt
    if a.prompt_file:
        try:
            with open(a.prompt_file, encoding="utf-8") as f:
                text = f.read()
        except (OSError, UnicodeDecodeError) as e:
            refuse(f"--prompt-file {a.prompt_file}: cannot read it ({type(e).__name__})")
    text = (text or "").strip()
    if not text:
        refuse("the prompt is empty")
    return text


def check_image_inputs(a, meta, wid):
    """Every local refusal of `run` for an image workflow; returns the plan dict."""
    video = [flag for flag, v in (("--image", a.image), ("--last", a.last), ("--ref", a.ref), ("--guide", a.guide),
                                  ("--ref-size", a.ref_size), ("--seconds", a.seconds), ("--res", a.res),
                                  ("--keep-frames", a.keep_frames)) if v]
    if video:
        refuse(f"{wid} makes one image from text: {', '.join(video)} belong to the video workflows "
               "(the image size is --size WxH; to edit an image: qwen-edit --image)")
    edit = edit_flags(a)
    if edit:
        refuse(f"{wid}: {', '.join(edit)} belong to qwen-edit (qwen-t2i's speed LoRA is --turbo)")
    if (a.prompt is None) == (a.prompt_file is None):
        refuse("give exactly one of --prompt TEXT or --prompt-file F.txt")
    ext = meta["output"].get("ext", ".png")
    if not a.out.lower().endswith(ext):
        refuse(f"--out {a.out}: {wid} saves {ext[1:].upper()}: name it <concepts>/<id>_v<NN>{ext}")
    ark.guard_output(a.out)
    if os.path.exists(a.out + ".json"):
        refuse(f"sidecar exists: {a.out}.json (versions only go up)")
    w, h = parse_size(a.size or "%dx%d" % tuple(meta["size"]["default"]), meta, wid)
    turbo = meta.get("turbo") if a.turbo else None
    if a.turbo and not turbo:
        refuse(f"{wid} has no turbo LoRA")
    steps = a.steps if a.steps is not None else (turbo["steps"] if turbo else meta["defaults"]["steps"])
    if steps < 1:
        refuse("--steps must be >= 1")
    cfg = a.cfg if a.cfg is not None else (turbo["cfg"] if turbo else meta["defaults"]["cfg"])
    if not 0 < cfg <= 30:
        refuse("--cfg must be > 0 and <= 30")
    if a.negative is not None and cfg == 1.0:
        refuse(f"--negative is refused at cfg 1{' (--turbo)' if turbo else ''}: with cfg 1 the sampler never uses the "
               "negative prompt, it would change nothing. Say what to avoid in --prompt, or run without --turbo "
               "(cfg 2.5) to use a negative")
    if turbo:
        warn(f"--turbo: {turbo['note']} ({steps} steps, cfg {cfg:g})")
    seed = a.seed if a.seed is not None else secrets.randbelow(2**32)
    if not 0 <= seed <= 0xFFFFFFFFFFFFFFFF:
        refuse("--seed must be 0..2^64-1")
    negative = a.negative if a.negative is not None else meta["defaults"].get("negative", "")
    e = meta.get("estimate") or {}
    est = steps * e.get("seconds_per_step", 4.0) * (w * h) / e.get("pixels", w * h) + e.get("setup_seconds", 15.0)
    return {"width": w, "height": h, "steps": steps, "cfg": float(cfg), "seed": seed, "turbo": bool(turbo),
            "negative": negative, "estimate": est}


def working_size(w, h, megapixels, step=16):
    """The size ImageScaleToTotalPixels gives image 1: aspect kept, ~megapixels MP, sides a multiple of `step`."""
    s = (megapixels * 1024 * 1024 / float(w * h)) ** 0.5
    return max(step, round(w * s / step) * step), max(step, round(h * s / step) * step)


def check_edit_inputs(a, meta, wid):
    """Every local refusal of `run` for an image-edit workflow (qwen-edit); returns the plan dict."""
    other = [flag for flag, v in (("--last", a.last), ("--guide", a.guide), ("--ref-size", a.ref_size),
                                  ("--seconds", a.seconds), ("--res", a.res), ("--keep-frames", a.keep_frames),
                                  ("--turbo", a.turbo)) if v]
    if other:
        refuse(f"{wid} edits one image: {', '.join(other)} do not apply (speed LoRA: --lightning 4|8; output "
               "size: --size WxH)")
    if (a.prompt is None) == (a.prompt_file is None):
        refuse("give exactly one of --prompt TEXT or --prompt-file F.txt")
    if not a.image:
        refuse(f"{wid} needs --image IN.png (image 1, the one edited); --ref adds references (Picture 2, 3)")
    refs = a.ref or []
    r = meta["refs"]
    if not r["min"] <= len(refs) <= r["max"]:
        refuse(f"{wid} takes {r['min']}..{r['max']} --ref images (Qwen-Image-Edit reads at most 3 images: --image + "
               f"{r['max']} refs), got {len(refs)}")
    for p in [a.image] + refs:
        if not (os.path.isfile(p) and os.access(p, os.R_OK)):
            refuse(f"no such file: {p}")
        if image_size(p) is None:
            refuse(f"not a PNG/JPEG/WEBP image (or unreadable): {p}")
    ext = meta["output"].get("ext", ".png")
    if not a.out.lower().endswith(ext):
        refuse(f"--out {a.out}: {wid} saves {ext[1:].upper()}: name it <dir>/<id>_v<NN>{ext}")
    ark.guard_output(a.out)
    if os.path.exists(a.out + ".json"):
        refuse(f"sidecar exists: {a.out}.json (versions only go up)")
    in_w, in_h = image_size(a.image)
    w, h = parse_size(a.size, meta, wid) if a.size else (in_w, in_h)
    fit = getattr(a, "fit", None)
    if fit and not a.size:
        refuse("--fit pad|crop says how --size WxH meets an input of another aspect: give --size too")
    crop, pad = "disabled", None
    ratio = max((w / h) / (in_w / in_h), (in_w / in_h) / (w / h))
    if ratio > 1.01:
        if fit == "pad":                    # #197: image 1 goes up padded with white to the aspect of --size
            pad = pad_size(in_w, in_h, w, h)
        elif fit != "crop" and ratio > FIT_REFUSE:
            refuse(f"--size {w}x{h} is {ratio:.1f}x away from the aspect of the input ({in_w}x{in_h}): a centre crop "
                   f"would cut most of the picture away (#197). --fit pad pads the input with white to "
                   f"{w}x{h}'s aspect before the edit (nothing is lost); --fit crop keeps the centre crop")
        else:
            crop = "center"
            warn(f"--size {w}x{h} has another aspect than the input ({in_w}x{in_h}): the edited image is "
                 "center-cropped to it, then scaled (Lanczos); --fit pad pads the input with white instead")
    d = meta["defaults"]
    light = meta["lightning"].get(a.lightning) if a.lightning else None
    if a.lightning and not light:
        refuse(f"--lightning {a.lightning}: {wid} has {' | '.join(meta['lightning'])}")
    steps = a.steps if a.steps is not None else (light["steps"] if light else d["steps"])
    if steps < 1:
        refuse("--steps must be >= 1")
    cfg = float(a.cfg if a.cfg is not None else (light["cfg"] if light else d["cfg"]))
    if not 0 < cfg <= 30:
        refuse("--cfg must be > 0 and <= 30")
    if a.negative is not None and cfg == 1.0:
        refuse(f"--negative is refused at cfg 1{' (--lightning ' + a.lightning + ')' if light else ''}: with cfg 1 "
               "the sampler never uses the negative prompt, it would change nothing. Say what to avoid in --prompt "
               "(\"keep everything else exactly\"), or run without --lightning (cfg 4) to use a negative")
    if light and cfg != 1.0:
        warn(f"--lightning {a.lightning} is distilled for cfg 1 (cfg {cfg:g} given)")
    denoise = d["denoise"] if a.denoise is None else a.denoise
    if not 0 < denoise <= 1:
        refuse("--denoise must be > 0 and <= 1 (1.0 redraws image 1; 0.6-0.85 keeps its shapes)")
    seed = a.seed if a.seed is not None else secrets.randbelow(2**32)
    if not 0 <= seed <= 0xFFFFFFFFFFFFFFFF:
        refuse("--seed must be 0..2^64-1")
    ref_mode = a.ref_mode or d["ref_mode"]
    loras = extra_loras(a, meta, wid)
    mp = float(d["megapixels"])
    e = meta.get("estimate") or {}
    est = (e.get("setup_seconds", 8.0) + steps * e.get("seconds_per_step", 3.0) * (2 if cfg != 1.0 else 1) * mp
           + len(refs) * e.get("seconds_per_ref", 8.0))
    return {"width": w, "height": h, "in_width": in_w, "in_height": in_h, "crop": crop, "steps": steps, "cfg": cfg,
            "seed": seed, "turbo": bool(light), "lightning": a.lightning if light else None,
            "lora": light["lora"] if light else None, "negative": a.negative if a.negative is not None
            else d.get("negative", ""), "denoise": float(denoise), "refs": refs, "ref_mode": ref_mode,
            "megapixels": mp, "work": working_size(*(pad or (in_w, in_h)), mp), "estimate": est, "loras": loras,
            "pad": pad, "fit": "pad" if pad else "crop" if crop == "center" else None}


FIT_REFUSE = 2.0            # qwen-edit: --size this many times wider/taller than the input needs an explicit --fit


def pad_size(in_w, in_h, w, h):
    """The size of the white canvas that gives an in_w x in_h image the aspect of w x h without scaling it."""
    if w / h > in_w / in_h:
        return max(in_w, int(round(in_h * w / h))), in_h
    return in_w, max(in_h, int(round(in_w * h / w)))


def pad_image(src, dst, size, color=(255, 255, 255)):
    """src centred on a `size` canvas of `color` (transparency flattened onto it), saved as PNG. -> offset (x, y)."""
    from PIL import Image, ImageOps
    with Image.open(src) as im0:
        im = ImageOps.exif_transpose(im0)
        can = Image.new("RGB", size, color)
        off = ((size[0] - im.size[0]) // 2, (size[1] - im.size[1]) // 2)
        if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
            im = im.convert("RGBA")
            can.paste(im, off, im.getchannel("A"))
        else:
            can.paste(im.convert("RGB"), off)
        can.save(dst, "PNG")
    return off


def lora_arg(text):
    """'FILE[:STRENGTH]' -> (file, strength); the file is a bare model file name (no folder)."""
    name, sep, val = str(text).strip().rpartition(":")
    if not sep or not re.fullmatch(r"[-+]?[0-9]*\.?[0-9]+", val):
        name, val = str(text).strip(), "1"
    bad = name_problem(name, "file")
    if bad:
        refuse(f"--lora {text!r}: {bad} (give the file name in ComfyUI's loras/ folder, optionally :STRENGTH)")
    strength = float(val)
    if not -2.0 <= strength <= 2.0 or strength == 0:
        refuse(f"--lora {text!r}: strength must be -2..2 and not 0 (default 1)")
    return name, strength


def extra_loras(a, meta, wid):
    """--lora FILE[:S] of qwen-edit -> [{file, strength, size, sha256}] checked against the lock (set qwen-edit-loras):
    an unknown LoRA is refused (2) before anything is sent."""
    raw = getattr(a, "lora", None) or []
    if not raw:
        return []
    xl = meta.get("extra_loras")
    if not xl:
        refuse(f"{wid}: --lora is not supported by this workflow")
    if len(raw) > xl["max"]:
        refuse(f"--lora: at most {xl['max']} extra LoRAs (got {len(raw)})")
    lock = load_lock()
    out = []
    for text in raw:
        name, strength = lora_arg(text)
        if any(x["file"] == name for x in out):
            refuse(f"--lora {name}: given twice")
        e = next((m for m in lock["models"] if m["file"] == name and m["folder"] == "loras"
                  and wid in (m.get("workflows") or []) and m.get("optional") == "--lora"), None)
        if not e:
            refuse(f"--lora {name}: not a LoRA of the lock for {wid}: add it to comfy.lock.json (set "
                   "qwen-edit-loras: folder loras, workflows [qwen-edit], optional \"--lora\", size, sha256, licence)")
        out.append({"file": name, "strength": strength, "size": e.get("size"), "sha256": e.get("sha256")})
    return out


def run_image(a, wid, template, meta, wf_sha):
    """`run` for an image workflow: one PNG, a ledger row kind image (cost 0), progress per sampler step.
    qwen-t2i makes it from text; qwen-edit (meta "edit") redraws --image with up to 2 --ref images."""
    edit = bool(meta.get("edit"))
    plan = check_edit_inputs(a, meta, wid) if edit else check_image_inputs(a, meta, wid)
    ledger_args(a)
    prompt = read_text_prompt(a)
    lock = load_lock()
    w, h, est = plan["width"], plan["height"], plan["estimate"]
    values = {"prompt": prompt, "negative": plan["negative"], "width": w, "height": h, "seed": plan["seed"],
              "steps": plan["steps"], "cfg": plan["cfg"], "prefix": f"film-lab/{wid}", "turbo": plan["turbo"]}
    if edit:
        values.update(out_width=w, out_height=h, crop=plan["crop"], denoise=plan["denoise"],
                      megapixels=plan["megapixels"], image="<image1>",
                      refs=[f"<image{i + 2}>" for i in range(len(plan["refs"]))],
                      drop=meta["ref_modes"][plan["ref_mode"]]["drop"])
        if plan["lora"]:
            values["lora"] = plan["lora"]
        if plan["loras"]:
            values["loras"] = [(x["file"], x["strength"]) for x in plan["loras"]]
    graph = build_graph(template, meta, values)
    bad = disallowed(graph) or dangling(graph)
    if bad:
        refuse(f"{wid}: filled graph is not runnable: {', '.join(bad)}")
    plan_sha = graph_sha(graph)             # placeholder upload names: the same for every run of the same command
    resume_check(a, plan_sha)
    models = model_entries(graph, lock)
    model = meta.get("ledger_model") or MODEL_PREFIX + wid
    speed = (f" (lightning {plan['lightning']} LoRA)" if edit else " (turbo LoRA)") if plan["turbo"] else ""
    print(f"workflow {wid} ({model}) · {len(graph)} nodes · {w}x{h} · steps {plan['steps']} · cfg {plan['cfg']:g}"
          f"{speed}" + (f" · denoise {plan['denoise']:g}" if edit else "") + f" · seed {plan['seed']}")
    if edit:
        ww, wh = plan["work"]
        if plan["pad"]:
            print(f"image 1 {a.image}: {plan['in_width']}x{plan['in_height']} -> padded with white to "
                  f"{plan['pad'][0]}x{plan['pad'][1]} (--fit pad, the aspect of {w}x{h})")
        print(f"image 1 {a.image}: {plan['in_width']}x{plan['in_height']} -> ~{ww}x{wh} working "
              f"({plan['megapixels']:g} MP, multiple of 16) -> {w}x{h} output"
              + (" (center crop)" if plan["crop"] == "center" else "") + " lanczos")
        for i, p in enumerate(plan["refs"], 2):
            print(f"Picture {i}: {p} (ref-mode {plan['ref_mode']})")
        for x in plan["loras"]:
            print(f"extra LoRA {x['file']} strength {x['strength']:g}")
    print("models: " + ", ".join(f for *_, f in models))
    print(f"estimate ~{est:.0f} s of GPU (estimate; a session's first run also loads the models)")
    auto_timeout(a, est)
    mdir = models_dir(layout(comfy_home()))
    if a.dry_run:
        if mdir and os.path.isdir(mdir):
            for _, _, _, entry, f in models:
                if not find_model(mdir, entry["folder"] if entry else "", f):
                    warn(f"model file not found under {mdir}: {f}")
        print("prompt:\n  " + prompt.replace("\n", "\n  "))
        if plan["negative"]:
            print("negative:\n  " + plan["negative"].replace("\n", "\n  "))
        print("dry-run: nothing uploaded or queued, no ledger row")
        return 0
    stats = system_stats()
    if stats is None:
        refuse(f"ComfyUI is not reachable at {base_url()}: start it with `python tools/comfy/comfy.py start` "
               "(nothing sent)")
    if not offline_flag(stats):
        warn("this ComfyUI was not started with --offline: paid partner nodes are loaded (run never queues them: "
             "allow list)")
    try:
        problems = server_problems(graph, models)
    except ComfyError as e:
        refuse(f"/object_info failed ({e}); nothing sent")
    if problems:
        refuse("the server cannot run this graph, nothing sent:\n  " + "\n  ".join(problems))
    out_gate(a, 1, (plan["width"], plan["height"]))
    hold_gpu(wid)
    recheck_outputs(a)
    rid = ark.new_req()
    inputs = {}
    if edit:                    # images go up as they are (the graph scales image 1; the encoder scales the refs)
        try:
            names = []
            for key, path in [("image1", a.image)] + [(f"image{i + 2}", p) for i, p in enumerate(plan["refs"])]:
                if key == "image1" and plan["pad"]:         # --fit pad (#197): a padded temp copy goes up
                    with tempfile.TemporaryDirectory(prefix="film-comfy-") as td:
                        padded = os.path.join(td, "image1.png")
                        off = pad_image(path, padded, tuple(plan["pad"]))
                        name = upload(padded, f"film-lab_{rid[:12]}_{key}.png")
                        extra = {"padded": list(plan["pad"]), "pad_offset": list(off),
                                 "uploaded_sha256": sha256_file(padded)}
                else:
                    name = upload(path, f"film-lab_{rid[:12]}_{key}{os.path.splitext(path)[1].lower()}")
                    extra = {}
                names.append(name)
                inputs[key] = {"path": path, "sha256": sha256_file(path), "size": list(image_size(path)),
                               "uploaded": name, **extra}
        except (ComfyError, OSError, ValueError) as e:
            refuse(f"upload failed ({e}); nothing queued, no ledger row")
        values.update(image=names[0], refs=names[1:])
        graph = build_graph(template, meta, values)
    gsha = graph_sha(graph)
    pid = str(uuid.uuid4())
    client_id = "film-lab-" + rid[:12]
    req = {"kind": "image", "model": model, "size": f"{w}x{h}", "count": 1, "out": a.out, "task_id": pid}
    seed_note = "; ".join(x for x in (f"seed={plan['seed']}", resume_tag(a)) if x)
    if edit and plan["loras"]:
        seed_note += "; " + "; ".join(f"lora={x['file']}:{x['strength']:g}" for x in plan["loras"])
    job = {"seed": plan["seed"], "inputs": {v["path"]: v["sha256"] for v in inputs.values()}, "plan_sha256": plan_sha}
    ark.make_out_dir(a.out)
    hook = None
    steps = StepListener(client_id, meta.get("progress_node"))
    steps.prompt_id = pid
    ark.reserve(a, req, rid, tag=seed_note)
    t0 = time.monotonic()
    state = {"logged": False}
    if not a.keep_models:
        GPU_HOLD.callback(free_models)      # runs before the lock is released (ExitStack: last in, first out)

    def final(status, note="", usage="", cat=None):
        """Ledger row in full; the public review page gets a fixed category only (as run())."""
        if not state["logged"]:
            ark.log_row(a, req, rid, status, "; ".join(x for x in (seed_note, note) if x), usage=usage)
            state["logged"] = True
            if status != "ok":
                job_status(a, status, cat or status)
            if hook and status != "ok":
                hook.failed(f"{status}: {cat}" if cat else status)

    try:                                    # everything after the pending row: an interrupt writes the final row
        hook = review_hook(a, "image")
        if hook:
            hook.key = f"comfy-{pid}"      # the review monitor links ComfyUI's running prompt to this build by it
            hook.start(f"{wid} · {w}x{h} · {plan['steps']} steps · ~{est:.0f} s GPU (estimate)")
        if steps.connect():
            steps.start()
        got = queue_and_wait(a, graph, pid=pid, client_id=client_id, rid=rid, final=final, est=est, hook=hook,
                             steps=steps, t0=t0, job=job)
        if got is None:
            return FAILED
        entry, wall = got
        gpu = gpu_seconds(entry, wall)
        usage = f"gpu_s={gpu:g}"
        ext = meta["output"].get("ext", ".png")
        item = find_output(entry, meta["output"]["node"], ext)
        if not item:
            final("failed", f"no {ext} in the prompt's history outputs", usage, cat="no output")
            print(f"the prompt finished but its history lists no {ext} output", file=sys.stderr)
            return FAILED
        try:
            download_view(item, a.out)
        except (ComfyError, OSError) as e:
            final("failed", f"download failed: {e}; the image is in ComfyUI's output folder: "
                            f"{item.get('subfolder', '')}/{item['filename']}", usage, cat="download failed")
            print(f"DOWNLOAD FAILED ({e}); the image is in ComfyUI's output folder as "
                  f"{item.get('subfolder', '')}/{item['filename']}", file=sys.stderr)
            return FAILED
        sidecar = {
            "tool": "tools/comfy/comfy.py", "workflow": wid, "model": model, "workflow_file_sha256": wf_sha,
            "graph_sha256": gsha, "prompt_id": pid, "req": rid, "seed": plan["seed"], "prompt": prompt,
            "negative": plan["negative"], "width": w, "height": h, "steps": plan["steps"], "cfg": plan["cfg"],
            "turbo": plan["turbo"], "size": list(image_size(a.out) or (w, h)),
            "models": [{"file": f, "folder": e["folder"] if e else None, "size": e.get("size") if e else None,
                        "sha256": e.get("sha256") if e else None} for _, _, _, e, f in models],
            "comfyui": {"version": stats.get("system", {}).get("comfyui_version"),
                        "pytorch": stats.get("system", {}).get("pytorch_version"),
                        "python": (stats.get("system", {}).get("python_version") or "").split(" ")[0],
                        "device": ((stats.get("devices") or [{}])[0]).get("name"), "offline": offline_flag(stats),
                        "url": base_url()},
            "gpu_seconds": gpu, "wall_seconds": round(wall, 1), "output": item, "created": ark.utc_now(),
            "graph": graph,
        }
        if edit:
            sidecar.update(lightning=plan["lightning"], denoise=plan["denoise"], ref_mode=plan["ref_mode"],
                           megapixels=plan["megapixels"], working_size=list(plan["work"]), crop=plan["crop"],
                           fit=plan["fit"],
                           input_size=[plan["in_width"], plan["in_height"]], inputs=inputs,
                           loras=[{"file": x["file"], "strength": x["strength"], "sha256": x["sha256"]}
                                  for x in plan["loras"]])
        write_json_atomic(a.out + ".json", sidecar)
        job_done(a)
        final("ok", "", usage)
        if hook:
            # The gallery of the review build (#64): the prompt is shown there on purpose (the owner picks concepts
            # by it); the client scrubs paths out of it. Nothing else of the run leaves the ledger/sidecar.
            speed = (f" lightning{plan['lightning']}" if edit else " turbo") if plan["turbo"] else ""
            hook.image(a.out, os.path.splitext(os.path.basename(a.out))[0], prompt=prompt, seed=plan["seed"],
                       model=model + speed, sampler_steps=plan["steps"], seconds=gpu, width=w, height=h)
            hook.finish([], gpu_s=gpu, message=f"{gpu:g} GPU s")
        print(f"saved {a.out} ({w}x{h}, {gpu:g} GPU s) + {os.path.basename(a.out)}.json")
        return 0
    except BaseException as e:
        if not state["logged"]:
            if isinstance(e, ark.Interrupted):
                final("interrupted", f"{e} ({stop_prompt(pid)})", f"gpu_s={round(time.monotonic() - t0, 1)}",
                      cat="stopped")
            else:
                final("failed", ark.err_note(e), cat=f"error ({type(e).__name__})")
        raise
    finally:
        steps.close()


# --- other commands ---------------------------------------------------------------------------------------------------
def ping(a):
    st = system_stats()
    if st is None:
        print(f"ComfyUI is not reachable at {base_url()} (start it: python tools/comfy/comfy.py start)",
              file=sys.stderr)
        return FAILED
    for line in stats_summary(st):
        print(line)
    print("offline: " + ("yes (paid partner/API nodes blocked)" if offline_flag(st) else
                         "NO: started without --offline, paid partner/API nodes are loaded (run never queues them)"))
    return 0


def start(a):
    url = urllib.parse.urlparse(base_url())
    host, port = url.hostname or "127.0.0.1", url.port or 8188
    st = system_stats()
    if st is not None:
        print(f"a ComfyUI already answers at {base_url()}: nothing started")
        for line in stats_summary(st):
            print(line)
        return 0
    if host not in ("127.0.0.1", "localhost", "::1"):
        refuse(f"FILM_COMFY_URL {base_url()} is not this machine: start only launches a local server")
    start_guard(host, port)
    home = comfy_home()
    lay = layout(home)
    if not lay:
        refuse(f"no ComfyUI install at {home or '(FILM_COMFY_HOME unset)'}: set FILM_COMFY_HOME to the folder "
               "with ComfyUI/main.py (Comfy Desktop: %LOCALAPPDATA%\\Comfy-Desktop\\ComfyUI-Installs\\ComfyUI)")
    if not lay["python"]:
        refuse(f"no python found for {home}: set FILM_COMFY_PYTHON")
    try:
        with open(os.path.join(lay["root"], "comfy", "cli_args.py"), encoding="utf-8") as f:
            cli = f.read()
    except OSError:
        cli = ""
    flag = next((f for f in ("--offline", "--disable-partner-nodes", "--disable-api-nodes") if f'"{f}"' in cli), None)
    if not flag:
        refuse(f"{lay['root']}/comfy/cli_args.py has no flag that blocks the paid API nodes (--offline); "
               "update ComfyUI")
    cmd = [lay["python"], "-s", os.path.join(lay["root"], "main.py"), "--listen", host, "--port", str(port),
           "--disable-auto-launch", flag]
    yaml_paths = model_paths_yaml()
    if yaml_paths and os.path.isfile(yaml_paths):
        cmd += ["--extra-model-paths-config", yaml_paths]
    # The lab's uploads, outputs, temp files and UI state go to its own work folder (default out/_comfy in the lab,
    # git-ignored), never into Comfy Desktop's shared input/output folders: those sit on the owner's small C: drive
    # and hold the owner's own files. Models still come from the Desktop's shared models folder.
    work = comfy_work()
    for kind in ("input", "output", "temp", "user"):
        cmd += [f"--{kind}-directory", os.path.join(work, kind)]
    log = os.path.join(work, f"server-{datetime.date.today().isoformat()}.log")   # one per day, appended (#91)
    print("command: " + subprocess.list2cmdline(cmd))
    print(f"log: {log}")
    if a.dry_run:
        print("dry-run: not started")
        return 0
    for kind in ("input", "output", "temp", "user"):
        os.makedirs(os.path.join(work, kind), exist_ok=True)
    kw = {"stdin": subprocess.DEVNULL, "cwd": lay["root"]}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    with open(log, "ab") as lf:
        lf.write(f"\n===== comfy.py start {ark.utc_now()} by {os.environ.get('FILM_AGENT') or 'main'} =====\n".encode())
        lf.flush()
        proc = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT, env=env, **kw)
    srv = {"pid": proc.pid, "started": ark.utc_now(), "url": base_url(), "log": os.path.abspath(log),
           "by": (os.environ.get("FILM_AGENT") or "main")[:60]}
    try:
        os.makedirs(state_dir(), exist_ok=True)
        write_json_atomic(server_json_path(), srv)
    except OSError as e:
        warn(f"could not write {server_json_path()} ({e})")
    journal("start", server_pid=proc.pid)
    print(f"started pid {proc.pid}; waiting up to {a.wait}s for {base_url()}", flush=True)
    t0 = time.monotonic()
    while time.monotonic() - t0 < a.wait:
        st = system_stats()
        if st is not None:
            for line in stats_summary(st):
                print(line)
            return 0
        if proc.poll() is not None:
            print(f"ComfyUI exited with code {proc.returncode}; last lines of {log}:", file=sys.stderr)
            print(_tail(log), file=sys.stderr)
            return FAILED
        time.sleep(START_POLL)
    print(f"ComfyUI (pid {proc.pid}) is not answering after {a.wait}s; it may still be loading. Check {log} "
          "and run `comfy.py ping`", file=sys.stderr)
    return FAILED


def start_guard(host, port):
    """`start` refuses (exit 2, nothing launched, nothing killed) when a restart could hit a running job (#91):
    another process holds the GPU lock for a `comfy run` (it may be waiting for its server); something listens on the
    port but /system_stats does not answer (busy or hung, not down); server.json names a server process that still
    runs."""
    rb = "docs/RUNBOOK.md: ComfyUI tắt giữa job"
    if port_open():
        refuse(f"something listens on {host}:{port} but /system_stats does not answer: ComfyUI is busy (a long job) or "
               f"hung, not down. Not starting a second server; check `python tools/gpu_run.py status` ({rb})")
    srv = read_server()
    if srv and pid_alive(srv.get("pid")):
        refuse(f"server.json names ComfyUI pid {srv.get('pid')} (started {srv.get('started')} by {srv.get('by')}), "
               f"which still runs: it may still be loading or be hung. Not starting another one ({rb})")
    owner, free = gpu_run.status()
    if free and hasattr(gpu_run, "status2"):          # a light `comfy run` may hold slot 2 alone
        owner, free = gpu_run.status2()
    if not free and owner and "comfy run" in str(owner.get("label", "")) and not gpu_run.held_by_parent():
        refuse(f"the GPU is held by {gpu_run.describe(owner)}: that job may be waiting for its server to come back. "
               f"Not restarting under it; wait until `python tools/gpu_run.py status` no longer shows it ({rb})")


def _tail(path, n=20):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-n:])
    except OSError:
        return "(no log)"


def model_rows(lock, mdir, set_name=None, verify=False):
    """[(entry, path or None, state, ok)] for every model of the lock (of one set)."""
    rows = []
    for m in lock["models"]:
        if set_name and m["set"] != set_name:
            continue
        p = find_model(mdir, m["folder"], m["file"]) if mdir else None
        if not p:
            opt = m.get("optional")
            rows.append((m, None, "missing" + (f" (optional: {opt})" if opt else ""), bool(opt)))
            continue
        size = os.path.getsize(p)
        if m.get("size") is not None and size != m["size"]:
            rows.append((m, p, f"size {size} != {m['size']} (incomplete or another file)", False))
            continue
        if verify and m.get("sha256"):
            got = sha256_file(p)
            ok = got == m["sha256"]
            rows.append((m, p, "sha256 ok" if ok else f"sha256 MISMATCH ({got[:12]}...)", ok))
        elif verify:
            rows.append((m, p, "present, not pinned (no sha256 in the lock)", True))
        else:
            rows.append((m, p, "ok" if m.get("size") is not None else "present (size not pinned)", True))
    return rows


def models_cmd(a):
    inv = a.inventory or a.suggest_clean
    if inv and a.fetch is not None:
        refuse("--inventory/--suggest-clean and --fetch: one at a time")
    if (inv or a.fetch is not None) and (a.set or a.verify):
        refuse("--set/--verify check the lock; --inventory/--suggest-clean/--fetch SET do not take them")
    if a.yes and a.fetch is None:
        refuse("--yes goes with --fetch SET (after the owner said yes to its plan)")
    if a.fetch is not None:
        return fetch_cmd(a)
    if inv:
        return inventory_cmd(a)
    lock = load_lock(a.lock)
    lay = layout(comfy_home())
    mdir = models_dir(lay)
    if not mdir:
        refuse("no models folder: set FILM_COMFY_MODELS (or FILM_COMFY_HOME)")
    sets = sorted({m["set"] for m in lock["models"]})
    if a.set and a.set not in sets:
        glock = load_geo3d_lock() if a.lock is None else None       # #235: the sets of tools/geo3d/geo3d.lock.json
        if glock and a.set in glock["sets"]:
            return geo3d_set_cmd(glock, a.set)
        refuse(f"--set {a.set}: the lock has {', '.join(sets) or 'no set'}"
               + (f"; tools/geo3d/geo3d.lock.json has {', '.join(sorted(glock['sets']))}" if glock else ""))
    print(f"models folder: {mdir}")
    rows = model_rows(lock, mdir, a.set, a.verify)
    for m, p, state, ok in rows:
        size = f"{m['size'] / 1e9:.2f} GB" if m.get("size") else "-"
        print(f"{'ok ' if ok else 'BAD'} {m['set']:20} {m['folder'] + '/' + m['file']:70} {size:>9}  {state}")
    bad = sum(1 for *_, ok in rows if not ok)
    print(f"{len(rows) - bad}/{len(rows)} ok")
    return FAILED if bad else 0


# --- the sets of tools/geo3d/geo3d.lock.json: check and plan, never a download (#235) ------------------------------------
def geo3d_set_rows(glock, name, root):
    return [r for r in geo3d_rows(glock, root) if r[0]["set"] == name]


def geo3d_head(glock, name, root):
    """The lines every geo3d listing starts with: the folder, the licence, the registry verdict."""
    info = glock["sets"].get(name) or {}
    print(f"geo3d set {name} (tools/geo3d/geo3d.lock.json) -> {root or '? (set FILM_GEO3D_MODELS)'}")
    if info.get("license"):
        print(f"licence: {info['license']}")
    if info.get("note"):
        print(f"note: {info['note']}")
    print(f"registry: status {info.get('status') or 'not classified'} · decision {info.get('decision') or '-'} · "
          f"commercial {info.get('commercial') or '-'} · verified {info.get('verified') or '-'}"
          + (f" · {info['reason']}" if info.get("reason") else ""))
    return info


def geo3d_set_cmd(glock, name):
    """`models --set <geo3d set>`: every lock file of the set under the geo3d weights folder (read-only)."""
    root = geo3d_root()
    geo3d_head(glock, name, root)
    rows = geo3d_set_rows(glock, name, root)
    for m, p, state, ok in rows:
        size = f"{m['size'] / 1e9:.2f} GB" if m.get("size") else "-"
        label = "/".join(x for x in (m["dir"], "" if m["folder"] == "." else m["folder"], m["file"]) if x)
        print(f"{'ok ' if ok else 'BAD'} {name:20} {label:70} {size:>9}  {state}")
    bad = sum(1 for *_, ok in rows if not ok)
    print(f"{len(rows) - bad}/{len(rows)} ok")
    return FAILED if bad else 0


def geo3d_fetch_plan(a, glock, name):
    """`models --fetch <geo3d set>`: the download PLAN only (files, sizes, sources, free space). comfy.py never
    downloads geo3d weights: no network call here, and --yes is refused (exit 2)."""
    if a.yes:
        refuse(f"--fetch {name} --yes: {name} is a set of tools/geo3d/geo3d.lock.json: comfy.py only prints its "
               "plan and never downloads geo3d weights (#235); run it without --yes, show the plan to the owner; "
               "nothing downloaded")
    root = geo3d_root()
    info = geo3d_head(glock, name, root)
    if info.get("status") == "blocked" or info.get("decision") in ("rejected", "removed"):
        warn(f"geo3d set {name} is {info.get('status') or '-'}/{info.get('decision') or '-'} in the registry: do not "
             "install it before that is settled")
    for req in info.get("requires") or []:
        rr = geo3d_set_rows(glock, req, root)
        print(f"also uses geo3d set {req}: {sum(1 for _, p, state, ok in rr if ok and state == 'ok')}/{len(rr)} present")
    need, todo, problems = 0, 0, []
    for m, p, state, ok in geo3d_set_rows(glock, name, root):
        label = "/".join(x for x in (m["dir"], "" if m["folder"] == "." else m["folder"], m["file"]) if x)
        hf, size = m.get("hf"), m.get("size")
        src = (f"hf {hf['repo']}@{hf.get('revision', 'main')}:{hf['path']}" if isinstance(hf, dict) and hf.get("repo")
               and hf.get("path") else "no source in the lock")
        if state == "ok":
            print(f"  {'present':8} {label:74} {(size or 0) / GB:7.2f} GB")
        elif p and os.path.isfile(p):
            problems.append(label)
            print(f"  {'BAD':8} {label:74} {(size or 0) / GB:7.2f} GB  CONFLICT: {state}: never overwritten")
        elif src.startswith("no source") or size is None:
            if not m.get("optional"):
                problems.append(label)
            print(f"  {'MISSING':8} {label:74} {(size or 0) / GB:7.2f} GB  {src}"
                  + (" (optional)" if m.get("optional") else "") + ("" if size is not None else "; no size in the lock"))
        else:
            todo, need = todo + 1, need + size
            print(f"  {'fetch':8} {label:74} {size / GB:7.2f} GB  {src}" + (" (optional)" if m.get("optional") else "")
                  + (" · sha256 pinned in the lock" if m.get("sha256") else " · sha256 not pinned"))
    target = existing_dir(root) if root else None
    try:
        free = shutil.disk_usage(target).free if target else None
    except OSError:
        free = None
    print(f"to download: {todo} file(s), {need / GB:.2f} GB · {drive_of(target) if target else '?'} free "
          + ("?" if free is None else f"{free / GB:.1f} GB (after: {(free - need) / GB:.1f} GB)"))
    if problems:
        print(f"cannot be fetched safely: {', '.join(problems)}")
    if free is not None and free - need < FETCH_MARGIN:
        print(f"NOT ENOUGH SPACE on {drive_of(target)} (keeps {FETCH_MARGIN / GB:.0f} GB free): see models --inventory "
              "--suggest-clean")
    print("plan only: nothing downloaded, nothing contacted. comfy.py never downloads geo3d weights (#235): show this "
          "plan to the owner (CLAUDE.md: no model download without a yes); state of the folder: python "
          "tools/geo3d/geo3d.py models")
    return 0


# --- models --inventory / --suggest-clean (read-only) -----------------------------------------------------------------
MODEL_EXTS = (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".onnx", ".sft")
LEFTOVER_EXTS = (".part", ".bad")          # an interrupted download (resumable) / a file whose sha256 did not match
FAMILIES = (                               # first match wins (Qwen-Edit before Qwen-Image, H3's qwen3vl encoder first)
    ("H3", r"minimax[_-]?h3"),
    ("Qwen-Edit", r"qwen[_-]?image[_-]?edit"),
    ("Qwen-Image", r"qwen[_-]?image|qwen_?2\.5_?vl"),
    ("Hunyuan3D", r"hunyuan[_-]?3d"),
    ("LTX", r"ltx|gemma"),                 # LTX-2 reads a gemma 3 text encoder
    ("Wan", r"(^|[^a-z])wan(\d|[^a-z]|$)|umt5"),
    ("SeedVR2", r"seedvr"),
    ("Z-Image", r"z[_-]?image"),
    ("MoGe", r"moge"),
    ("Depth-Anything-3", r"depth[_-]?anything[_-]?3|(^|[^a-z])da3([^a-z]|$)"),
    ("Pixal3D", r"pixal3d|dino[_-]?v3[_-]?l[_-]?naf"),   # before TRELLIS.2: its DINOv3+NAF encoder
    ("TRELLIS.2", r"trellis[_-]?2|dino[_-]?v3"),
)
FAMILY_ORDER = [f for f, _ in FAMILIES] + ["geo3d", "other"]      # geo3d: the folders of tools/geo3d/geo3d.lock.json
GB = 1e9


def model_family(name):
    n = name.lower()
    for fam, rx in FAMILIES:
        if re.search(rx, n):
            return fam
    return "other"


def extra_model_bases(path):
    """The base_path values of an extra_model_paths yaml (ComfyUI's format), read with a regex (no PyYAML)."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError):
        return []
    out = []
    for m in re.finditer(r"(?m)^\s*base_path:\s*(.+?)\s*$", text):
        v = m.group(1)
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
            v = v[1:-1]
        if v:
            out.append(os.path.expandvars(os.path.expanduser(v)))
    return out


def model_roots():
    """ComfyUI's model folders: FILM_COMFY_MODELS / the Desktop's shared models, the base_path of every
    extra_model_paths yaml section (FILM_COMFY_MODEL_PATHS or the Desktop's), <ComfyUI>/models. Existing ones, once."""
    lay = layout(comfy_home())
    cands = [models_dir(lay)]
    y = model_paths_yaml()
    if y and os.path.isfile(y):
        cands += extra_model_bases(y)
    if lay:
        cands.append(os.path.join(lay["root"], "models"))
    roots, seen = [], set()
    for c in cands:
        if c and os.path.isdir(c):
            k = os.path.normcase(os.path.realpath(c))
            if k not in seen:
                seen.add(k)
                roots.append(c)
    return roots


def scan_models(roots):
    """[{path, root, rel, name, size, family, leftover}] of every model file (and download leftover) under roots."""
    rows, seen = [], set()
    for root in roots:
        for d, dirs, files in os.walk(root):
            dirs.sort()
            for f in sorted(files):
                low = f.lower()
                if not low.endswith(MODEL_EXTS + LEFTOVER_EXTS):
                    continue
                p = os.path.join(d, f)
                k = os.path.normcase(os.path.realpath(p))
                if k in seen:
                    continue
                seen.add(k)
                try:
                    size = os.path.getsize(p)
                except OSError:
                    continue
                leftover = low.endswith(LEFTOVER_EXTS)
                base = re.sub(r"(\.[0-9]+)?\.(part|bad)$", "", f, flags=re.I) if leftover else f
                rows.append({"path": p, "root": root, "rel": os.path.relpath(p, root).replace(os.sep, "/"), "name": f,
                             "size": size, "family": model_family(base), "leftover": leftover, "base": base})
    rows.sort(key=lambda r: (FAMILY_ORDER.index(r["family"]), r["rel"].lower()))
    return rows


def lab_usage(lock):
    """{model file: set of lab workflow ids}: the shipped graphs, their LoRA switches, the lock's `workflows`."""
    use = {}
    for wid in workflow_ids():
        graph, meta, _ = load_workflow(wid)
        for *_, f in model_entries(graph, lock):
            use.setdefault(f, set()).add(wid)
        for v in (meta.get("lightning") or {}).values():
            use.setdefault(v["lora"], set()).add(wid)
    for m in lock["models"]:
        for wid in m.get("workflows") or []:
            use.setdefault(m["file"], set()).add(wid)
    return use


def drive_of(path):
    """The drive (Windows: 'C:\\') or mount point a path lives on."""
    p = os.path.abspath(path)
    if os.name == "nt":
        d = os.path.splitdrive(p)[0]
        return d + "\\" if d else p
    while not os.path.ismount(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return p


def existing_dir(path):
    p = os.path.abspath(path)
    while not os.path.isdir(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return p


def drive_free(paths):
    """[(drive, free bytes, total bytes)] for the drives the paths are on (each once)."""
    out, seen = [], set()
    for p in paths:
        d = drive_of(existing_dir(p))
        if d in seen:
            continue
        seen.add(d)
        try:
            u = shutil.disk_usage(existing_dir(p))
            out.append((d, u.free, u.total))
        except OSError:
            out.append((d, None, None))
    return out


def inventory_cmd(a):
    lock = load_lock(a.lock)
    roots = model_roots()
    if not roots:
        refuse("no model folder found: set FILM_COMFY_MODELS (or FILM_COMFY_HOME / FILM_COMFY_MODEL_PATHS)")
    rows = scan_models(roots)
    use = lab_usage(lock)
    in_lock = {m["file"]: m["set"] for m in lock["models"]}
    status = {n: (info or {}).get("status") for n, info in (lock.get("sets") or {}).items()}
    # tools/geo3d's weights (#143): the files of geo3d.lock.json, and everything else in their <org>__<repo> folders
    glock = load_geo3d_lock()
    groot = geo3d_root() if glock else None
    grows = geo3d_rows(glock, groot) if glock else []
    key = lambda p: os.path.normcase(os.path.realpath(p))
    gfile = {key(p): m for m, p, _state, _ok in grows if p and os.path.isfile(p)}
    gdirs = {key(os.path.join(groot, m["dir"])) + os.sep: m["set"] for m in glock["models"]} if glock and groot else {}
    for r in rows:
        k = key(r["path"])
        r["geo3d"] = gfile.get(k)
        r["geo3d_set"] = (r["geo3d"] or {}).get("set") or next((s for d, s in gdirs.items() if k.startswith(d)), None)
        if r["geo3d_set"] and not r["leftover"]:
            r["family"] = "geo3d"
    rows.sort(key=lambda r: (FAMILY_ORDER.index(r["family"]), r["rel"].lower()))
    multi = len(roots) > 1
    print("model folders: " + " · ".join(f"[{i}] {r}" if multi else r for i, r in enumerate(roots, 1)))
    if a.inventory:
        print(f"{'family':10} {'GB':>7}  {'status':14} {'folder/file':74} lab")
        for r in rows:
            st = None
            if r["leftover"]:
                lab = "leftover of a download (see --suggest-clean)"
            elif r["geo3d_set"]:
                st = (glock["sets"].get(r["geo3d_set"]) or {}).get("status")
                lab = f"{(r['geo3d'] or {}).get('used_by') or 'tools/geo3d'} (geo3d lock set {r['geo3d_set']})"
            else:
                wids = sorted(use.get(r["name"], ()))
                lab = ", ".join(wids) or "-"
                if r["name"] in in_lock:
                    lab += f" (lock set {in_lock[r['name']]})"
                    st = status.get(in_lock[r["name"]])
            where = f"[{roots.index(r['root']) + 1}] {r['rel']}" if multi else r["rel"]
            print(f"{r['family']:10} {r['size'] / GB:7.2f}  {st or '-':14} {where:74} {lab}")
        fams = []
        for fam in FAMILY_ORDER:
            sel = [r for r in rows if r["family"] == fam]
            if sel:
                fams.append(f"{fam} {sum(r['size'] for r in sel) / GB:.1f} GB ({len(sel)})")
        print("families: " + (" · ".join(fams) or "none")
              + f" · total {sum(r['size'] for r in rows) / GB:.1f} GB in {len(rows)} files")
        trows = tool_rows(lock)
        if trows:
            print(f"lab tools ({lab_tools_dir() or 'no folder'}; lock 'tools', never downloaded by comfy.py):")
            for t, p, state in trows:
                print(f"  {t['name']:16} {(tool_dir_name(t) or '-'):28} {state}"
                      + (f"  ({t['home']})" if t.get("home") else ""))
        if glock:
            print(f"geo3d weights ({groot or 'no folder'}; tools/geo3d/geo3d.lock.json, run by tools/geo3d/geo3d.py):")
            for name in sorted(glock["sets"]):
                sel = [x for x in grows if x[0]["set"] == name]
                have = [x for x in sel if x[1] and os.path.isfile(x[1])]
                bad = [f"{m['dir']}/{'' if m['folder'] == '.' else m['folder'] + '/'}{m['file']}: {state}"
                       for m, _p, state, ok in sel if state != "ok"]
                note = "not installed" if not have else "; ".join(bad)
                print(f"  {name:16} {(glock['sets'][name] or {}).get('status') or '-':14} {len(have)}/{len(sel)} files "
                      f"{sum(os.path.getsize(x[1]) for x in have) / GB:7.2f} GB" + (f"  {note}" if note else ""))
        reg = registry_rows(lock, glock)
        print("registry (kind, name, status, decision, commercial, verified, reason; fields: tools/comfy/README.md "
              "\"Registry model\"; verified '-' = a claim the lab has not checked):")
        for kind, name, info in reg:
            print(registry_line(kind, name, info))
    lab_dir = os.path.dirname(os.path.dirname(HERE))
    drives = drive_free(roots + [lab_dir])
    print("drives: " + " · ".join(f"{d} {'?' if free is None else f'{free / GB:.1f}'} GB free of "
                                  f"{'?' if tot is None else f'{tot / GB:.1f}'} GB" for d, free, tot in drives))
    if a.suggest_clean:
        # of copies with the same name and size, the one kept is the copy ComfyUI loads for the lab: the lock's
        # <folder>/<file> (or its alias, in find_model's order), then the first model folder, then the path
        where = {}
        for m in lock["models"]:
            where.setdefault(m["file"], list(MODEL_FOLDER_ALIASES.get(m["folder"], (m["folder"],))))

        def keep_rank(r):
            dirs = where.get(r["name"]) or []
            parent = r["rel"].rsplit("/", 1)[0] if "/" in r["rel"] else ""
            return (dirs.index(parent) if parent in dirs else len(dirs), roots.index(r["root"]), r["rel"].lower())

        first = {}
        for r in sorted((r for r in rows if not r["leftover"] and not r["geo3d_set"]), key=keep_rank):
            first.setdefault((r["name"], r["size"]), r)
        cands = []
        for r in rows:
            if r["leftover"]:
                why = ("a download that did not finish (resume: models --fetch SET) or failed its sha256 (.bad)")
                if re.search(r"_(\.[0-9]+)?\.part$", r["name"]):
                    why += "; the name ends in '_': a \\r from a shell pipe? (RUNBOOK)"
                cands.append((r, why))
                continue
            if r["geo3d_set"]:
                continue                    # tools/geo3d's weights (geo3d.lock.json, #143): never a candidate
            keep = first[(r["name"], r["size"])]
            if keep is not r:
                cands.append((r, f"duplicate (same name and size) of {keep['path']}"))
                continue
            if r["name"] not in use and r["name"] not in in_lock:
                cands.append((r, "no lab workflow or lock set uses it"))
        cands.sort(key=lambda c: -c[0]["size"])
        print("clean-up candidates (comfy.py never deletes: delete by hand after the owner said yes; a file a lab "
              "workflow or comfy.lock.json names is never listed, except a duplicate copy; the weights folders of "
              "tools/geo3d/geo3d.lock.json are never listed):")
        for r, why in cands:
            print(f"  {r['size'] / GB:7.2f} GB  {r['family']:10} {r['path']}  -- {why}")
        total = sum(r["size"] for r, _ in cands)
        print(f"total {total / GB:.1f} GB in {len(cands)} file(s)" if cands else "none: nothing to suggest")
    return 0


# --- models --fetch SET (Hugging Face, asks first) --------------------------------------------------------------------
HF_DEFAULT = "https://huggingface.co"
HF_OPENER = urllib.request.build_opener()       # follows the CDN redirect, keeps the Range header
FETCH_MARGIN = 2 * 2**30                        # bytes kept free on the target drive after the download
FETCH_PROGRESS = 10                             # seconds between progress lines


def hf_base():
    return (os.environ.get("FILM_HF_URL") or HF_DEFAULT).rstrip("/")


def hf_open(req, timeout=60):
    """Hugging Face through the system's proxy settings; a local mirror (127.0.0.1, tests) never through a proxy."""
    host = urllib.parse.urlparse(req.full_url).hostname or ""
    return (OPENER if host in ("127.0.0.1", "localhost", "::1") else HF_OPENER).open(req, timeout=timeout)


HF_TREE_PAGES = 50                              # a tree listing is paged (Link: <...>; rel="next"): at most this many


def hf_next_page(link, url):
    """The rel="next" URL of a Link header, only on the same scheme and host as url (never another server)."""
    m = re.search(r'<([^>]+)>\s*;\s*rel="?next"?', link or "")
    if not m:
        return None
    nxt = urllib.parse.urljoin(url, m.group(1))
    a, b = urllib.parse.urlparse(url), urllib.parse.urlparse(nxt)
    return nxt if (a.scheme, a.netloc) == (b.scheme, b.netloc) else None


def hf_file_info(repo, rev, path):
    """{size, sha256} of one file of a Hugging Face model repo from the tree API (sha256 = the LFS oid). A folder
    with many files is listed in pages: the Link rel="next" cursor is followed until the file is found."""
    d = path.rsplit("/", 1)[0] if "/" in path else ""
    q = urllib.parse.quote
    url = f"{hf_base()}/api/models/{q(repo, safe='/')}/tree/{q(rev, safe='')}" + (f"/{q(d, safe='/')}" if d else "")
    for _ in range(HF_TREE_PAGES):
        req = urllib.request.Request(url, headers={"User-Agent": "film-lab-comfy/1", "Accept": "application/json"})
        with hf_open(req) as r:
            listing = json.loads(r.read() or b"[]")
            link = r.headers.get("Link")
        for e in listing if isinstance(listing, list) else []:
            if isinstance(e, dict) and e.get("path") == path and e.get("type", "file") == "file":
                lfs = e.get("lfs") if isinstance(e.get("lfs"), dict) else {}
                sha = str(lfs.get("oid") or lfs.get("sha256") or "")
                sha = sha[7:] if sha.startswith("sha256:") else sha
                size = lfs.get("size", e.get("size"))
                return {"size": size if isinstance(size, int) else None,
                        "sha256": sha if re.fullmatch(r"[0-9a-f]{64}", sha) else None}
        url = hf_next_page(link, url)
        if not url:
            break
    raise ComfyError(f"{path} is not in the listing of {repo}@{rev} (wrong path in the lock, or the repo changed)")


def hf_url(repo, rev, path):
    q = urllib.parse.quote
    return f"{hf_base()}/{q(repo, safe='/')}/resolve/{q(rev, safe='')}/{q(path, safe='/')}"


def download_verified(url, dest, size, sha, chunk=1 << 22):
    """url -> dest through dest.part (resumed with a Range request), size and sha256 checked, then moved to dest
    without ever replacing a file there (place_new). A wrong hash: the bytes go to dest.bad, dest is not made.
    An interrupted download keeps dest.part for the next run."""
    if os.path.isfile(dest) and os.path.getsize(dest) > 0:
        raise FileExistsError(dest)
    part = dest + ".part"
    have = os.path.getsize(part) if os.path.isfile(part) else 0
    if have > size:
        have = 0
    h = hashlib.sha256()
    if have:
        with open(part, "rb") as f:
            for b in iter(lambda: f.read(chunk), b""):
                h.update(b)
    if have < size:
        req = urllib.request.Request(url, headers={"User-Agent": "film-lab-comfy/1"})
        if have:
            req.add_header("Range", f"bytes={have}-")
        with hf_open(req) as r:
            status = getattr(r, "status", None) or r.getcode()
            if have and status != 206:
                print(f"  the server ignored the Range request (HTTP {status}): starting {os.path.basename(dest)} "
                      "again", flush=True)
                have, h = 0, hashlib.sha256()
            elif have:
                m = re.match(r"bytes (\d+)-", r.headers.get("Content-Range") or "")
                if not m or int(m.group(1)) != have:
                    raise OSError(f"unexpected Content-Range {r.headers.get('Content-Range')!r} for a resume at {have}")
                print(f"  resuming {os.path.basename(dest)} at {have / GB:.2f} GB", flush=True)
            got, last = have, time.monotonic()
            with open(part, "ab" if have else "wb") as f:
                while True:
                    b = r.read(chunk)
                    if not b:
                        break
                    if got + len(b) > size:
                        raise OSError(f"the server sends more than the lock's {size} bytes")
                    f.write(b)
                    h.update(b)
                    got += len(b)
                    if time.monotonic() - last >= FETCH_PROGRESS:
                        print(f"  {got / GB:.2f} / {size / GB:.2f} GB", flush=True)
                        last = time.monotonic()
    n = os.path.getsize(part)
    if n != size:
        raise OSError(f"got {n} of {size} bytes ({part} stays: run the same command again to resume)")
    got_sha = h.hexdigest()
    if got_sha != sha:
        os.replace(part, dest + ".bad")
        raise OSError(f"sha256 {got_sha[:16]}... != {sha[:16]}...: kept as {dest}.bad, not used")
    place_new(part, dest)


def fetch_cmd(a):
    raw = a.fetch
    name = raw.strip()            # a set name pasted from a Windows pipe may end in \r
    bad = name_problem(name, "set")
    if bad:
        refuse(f"--fetch {raw!r}: {bad}")
    if name != raw:
        warn(f"--fetch {raw!r}: blanks/line ends around the name dropped -> {name!r}")
    lock = load_lock(a.lock)
    sets = sorted({m["set"] for m in lock["models"]})
    if name not in sets:
        glock = load_geo3d_lock() if a.lock is None else None       # #235: a geo3d set: its plan, never a download
        if glock and name in glock["sets"]:
            return geo3d_fetch_plan(a, glock, name)
        cand = next((c for c in lock.get("candidates") or [] if c.get("name") == name), None)
        if cand:
            refuse(f"--fetch {name}: a registry candidate (status {cand.get('status') or 'not classified'}, decision "
                   f"{cand.get('decision') or '-'}), not installed and with no lock set: nothing to download. "
                   "Register its set (folder, file, size, sha256, hf, licence) in comfy.lock.json after the owner "
                   "approved it")
        refuse(f"--fetch {name}: the lock has {', '.join(sets)}"
               + (f"; tools/geo3d/geo3d.lock.json has {', '.join(sorted(glock['sets']))} (plan only)" if glock else ""))
    mdir = models_dir(layout(comfy_home()))
    if not mdir:
        refuse("no models folder: set FILM_COMFY_MODELS (or FILM_COMFY_HOME)")
    info = (lock.get("sets") or {}).get(name) or {}
    print(f"set {name} -> {mdir}")
    if info.get("license"):
        print(f"licence: {info['license']}")
    if info.get("note"):
        print(f"note: {info['note']}")
    for req in info.get("requires") or []:
        rr = model_rows(lock, mdir, req, False)
        print(f"also uses set {req}: {sum(1 for _, p, *_ in rr if p)}/{len(rr)} present"
              + ("" if all(ok for *_, ok in rr) else f"; needed and not ok: python tools/comfy/comfy.py models --set {req}"))
    todo, problems = [], []
    for m in (m for m in lock["models"] if m["set"] == name):
        dest = os.path.join(mdir, m["folder"], m["file"])
        label = f"{m['folder']}/{m['file']}"
        hf = m.get("hf")
        size = m.get("size")
        p = find_model(mdir, m["folder"], m["file"])
        src = f"hf {hf['repo']}@{hf.get('revision', 'main')}:{hf['path']}" if hf else "no source in the lock"
        if p:
            have = os.path.getsize(p)
            if size is not None and have != size:
                state = f"CONFLICT: {p} is {have} bytes, the lock says {size}: never overwritten (move it away by hand)"
                problems.append(label)
            else:
                state = "present"
            print(f"  {'present' if state == 'present' else 'BAD':8} {label:74} {(size or have) / GB:7.2f} GB  "
                  + ("" if state == "present" else state))
            continue
        if not hf:
            problems.append(label)
            print(f"  {'MISSING':8} {label:74} {(size or 0) / GB:7.2f} GB  {src}: put it in {mdir}/{m['folder']}/ by hand")
            continue
        if size is None:
            problems.append(label)
            print(f"  {'MISSING':8} {label:74} {'?':>7} GB  the lock has no size for it: add it first")
            continue
        part = dest + ".part"
        have = os.path.getsize(part) if os.path.isfile(part) else 0
        have = have if have <= size else 0
        todo.append((m, dest, have))
        print(f"  {'fetch':8} {label:74} {size / GB:7.2f} GB  {src} · sha256 "
              + ("pinned in the lock" if m.get("sha256") else "= the HF LFS oid (read with --yes)")
              + (f" · resume at {have / GB:.2f} GB ({os.path.basename(part)})" if have else ""))
    need = sum(m["size"] - have for m, _, have in todo)
    target = existing_dir(mdir)
    try:
        free = shutil.disk_usage(target).free
    except OSError:
        free = None
    print(f"to download: {len(todo)} file(s), {need / GB:.2f} GB · {drive_of(target)} free "
          + ("?" if free is None else f"{free / GB:.1f} GB (after: {(free - need) / GB:.1f} GB)"))
    if problems:
        refuse(f"set {name}: {len(problems)} file(s) cannot be fetched safely ({', '.join(problems)}); nothing "
               "downloaded")
    if not todo:
        print("nothing to download: every file of the set is present")
        return 0
    if free is not None and free - need < FETCH_MARGIN:
        refuse(f"not enough space on {drive_of(target)}: {need / GB:.1f} GB to download, {free / GB:.1f} GB free "
               f"(keeps {FETCH_MARGIN / GB:.0f} GB free); see models --inventory --suggest-clean")
    if not a.yes:
        print(f"plan only: nothing downloaded. Ask the owner first (CLAUDE.md: no model download without a yes); "
              f"after the yes: python tools/comfy/comfy.py models --fetch {name} --yes")
        return 0
    agent = (os.environ.get("FILM_AGENT") or "").strip()
    if agent:
        refuse(f"--fetch --yes downloads models: main session only, after the owner said yes (FILM_AGENT={agent} is "
               "set); nothing downloaded")
    plans = []
    for m, dest, have in todo:                # every file checked against the HF listing before the first byte
        hf = m["hf"]
        rev = hf.get("revision", "main")
        try:
            got = hf_file_info(hf["repo"], rev, hf["path"])
        except (ComfyError, urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as e:
            print(f"error: Hugging Face listing for {m['file']} failed ({getattr(e, 'reason', None) or e}); nothing "
                  "downloaded", file=sys.stderr)
            return FAILED
        if got["size"] is not None and got["size"] != m["size"]:
            refuse(f"{m['file']}: Hugging Face has {got['size']} bytes, the lock {m['size']}: the repo changed or "
                   "the lock is wrong; nothing downloaded")
        sha = m.get("sha256")
        if sha and got["sha256"] and sha != got["sha256"]:
            refuse(f"{m['file']}: the lock pins sha256 {sha[:16]}..., Hugging Face has {got['sha256'][:16]}...; "
                   "nothing downloaded")
        sha = sha or got["sha256"]
        if not sha:
            refuse(f"{m['file']}: no sha256 (not pinned in the lock, no LFS oid on Hugging Face): not downloaded "
                   "unchecked; nothing downloaded")
        plans.append((m, dest, sha, hf_url(hf["repo"], rev, hf["path"])))
    failed = 0
    for m, dest, sha, url in plans:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        print(f"fetch {m['folder']}/{m['file']} ({m['size'] / GB:.2f} GB)", flush=True)
        try:
            download_verified(url, dest, m["size"], sha)
        except FileExistsError:
            failed += 1
            print(f"error: {dest} appeared meanwhile: not replaced", file=sys.stderr)
            continue
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            failed += 1
            print(f"error: {m['file']}: {getattr(e, 'reason', None) or e}", file=sys.stderr)
            continue
        print(f"  ok {dest} (sha256 {sha[:16]}...)", flush=True)
    print(f"{len(plans) - failed}/{len(plans)} downloaded" + ("" if not failed else
          " (a .part is resumed by running the same command again)"))
    return FAILED if failed else 0


def fetch(url, dest, size, sha):
    """Download url to dest via dest.part (resumed with Range), check size and sha256, then rename."""
    part = dest + ".part"
    have = os.path.getsize(part) if os.path.exists(part) else 0
    if size and have > size:
        os.remove(part)
        have = 0
    if not size or have < size:
        req = urllib.request.Request(url, headers={"User-Agent": "film-lab-comfy/1"})
        if have:
            req.add_header("Range", f"bytes={have}-")
        with urllib.request.urlopen(req, timeout=60) as r:
            if have and r.status != 206:
                have = 0
            with open(part, "ab" if have else "wb") as f:
                got, last = have, 0.0
                while True:
                    chunk = r.read(1 << 22)
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
                    if size and time.monotonic() - last > 10:
                        print(f"  {got / 1e9:.2f} / {size / 1e9:.2f} GB", flush=True)
                        last = time.monotonic()
    if size and os.path.getsize(part) != size:
        raise OSError(f"size {os.path.getsize(part)} != {size}")
    if sha and sha256_file(part) != sha:
        os.replace(part, dest + ".bad")
        raise OSError(f"sha256 mismatch (kept as {dest}.bad)")
    os.replace(part, dest)


def install(a):
    lock = load_lock(a.lock)
    home = comfy_home()
    lay = layout(home)
    bad, plan = 0, []
    if lay:
        plan.append(f"ComfyUI: present at {lay['root']} ({lay['kind']} layout, v{comfy_version(lay['root'])}, "
                    f"python {lay['python'] or 'not found: set FILM_COMFY_PYTHON'})")
    elif a.portable:
        c = lock.get("comfyui") or {}
        if not home:
            refuse("--portable needs FILM_COMFY_HOME (the folder to create)")
        if os.name != "nt" and not a.dry_run:
            refuse("the portable ComfyUI is a Windows build; on this system install ComfyUI yourself")
        parent = os.path.dirname(os.path.abspath(home))
        need = (c.get("size") or 0) * 3
        free = shutil.disk_usage(parent if os.path.isdir(parent) else os.path.dirname(parent) or ".").free
        plan.append(f"ComfyUI: download {c.get('url')} ({(c.get('size') or 0) / 1e9:.2f} GB, sha256 pinned) "
                    f"-> {parent}, extract with tar, rename to {home} (needs ~{need / 1e9:.1f} GB, free "
                    f"{free / 1e9:.1f} GB)")
        if free < need and not a.dry_run:
            refuse(f"not enough disk space on {parent}: {free / 1e9:.1f} GB free, ~{need / 1e9:.1f} GB needed")
    else:
        plan.append(f"ComfyUI: NOT FOUND at {home or '(FILM_COMFY_HOME unset)'}: point FILM_COMFY_HOME at your "
                    "install (Comfy Desktop or portable), or pass --portable to download the pinned portable build")
        bad += 1
    root = lay["root"] if lay else os.path.join(home or "", "ComfyUI")
    for c in lock.get("custom_nodes") or []:
        d = os.path.join(root, "custom_nodes", c["name"])
        head = None
        if os.path.isdir(os.path.join(d, ".git")):
            r = subprocess.run(["git", "-C", d, "rev-parse", "HEAD"], capture_output=True, text=True)
            head = r.stdout.strip() if r.returncode == 0 else None
        if head == c["commit"]:
            plan.append(f"custom node {c['name']}: present at {c['commit'][:12]}")
        elif os.path.isdir(d):
            plan.append(f"custom node {c['name']}: present at {str(head)[:12]}, lock pins {c['commit'][:12]}: "
                        f"git -C \"{d}\" checkout {c['commit']} (not done automatically)")
            bad += 1
        else:
            plan.append(f"custom node {c['name']}: git clone {c['repo']} + checkout {c['commit'][:12]}; "
                        f"pip install --no-deps {' '.join(c.get('pip') or [])}".rstrip())
    mdir = models_dir(lay)
    for m, p, state, ok in model_rows(lock, mdir, None, False):
        tail = "" if ok or p else f": install never downloads models, put it in {mdir}/{m['folder']}/"
        plan.append(f"model {m['folder']}/{m['file']}: {state}{tail}")
        bad += 0 if ok else 1
    for line in plan:
        print(line)
    if a.dry_run:
        print("dry-run: nothing downloaded or changed")
        return FAILED if bad else 0
    if not lay and a.portable:
        c = lock["comfyui"]
        parent = os.path.dirname(os.path.abspath(home))
        os.makedirs(parent, exist_ok=True)
        arc = os.path.join(parent, c["asset"])
        try:
            if not os.path.exists(arc):
                fetch(c["url"], arc, c["size"], c["sha256"])
            if subprocess.run(["tar", "-xf", arc, "-C", parent]).returncode != 0:
                raise OSError("tar could not extract " + arc)
            top = os.path.join(parent, "ComfyUI_windows_portable")
            if not os.path.exists(home) and os.path.isdir(top):
                os.replace(top, home)
        except (OSError, urllib.error.URLError) as e:
            print(f"ComfyUI download/extract failed: {e}", file=sys.stderr)
            return FAILED
        lay = layout(home)
    for c in lock.get("custom_nodes") or []:
        d = os.path.join(lay["root"] if lay else root, "custom_nodes", c["name"])
        if not os.path.isdir(d):
            ok = (subprocess.run(["git", "clone", c["repo"], d]).returncode == 0
                  and subprocess.run(["git", "-C", d, "checkout", "--detach", c["commit"]]).returncode == 0)
            if ok and c.get("pip") and lay and lay["python"]:
                ok = subprocess.run([lay["python"], "-s", "-m", "pip", "install", "--no-deps", *c["pip"]]).returncode == 0
            if not ok:
                print(f"custom node {c['name']}: install failed", file=sys.stderr)
                bad += 1
    if lay and lay["python"]:
        r = subprocess.run([lay["python"], "-c", "import torch;print(torch.__version__, torch.version.cuda, "
                            "torch.cuda.is_available(), torch.cuda.get_arch_list())"], capture_output=True, text=True)
        print("torch: " + (r.stdout.strip() or r.stderr.strip()[-300:]))
        if "sm_120" not in r.stdout:
            warn("torch does not list sm_120 (RTX 50 / Blackwell): a custom node may have replaced torch")
    return FAILED if bad else 0


def workflows_cmd(a):
    lock = load_lock()
    by_file = {m["file"]: m for m in lock["models"]}
    for wid in workflow_ids():
        graph, meta, _ = load_workflow(wid)
        print(f"{wid}  {meta.get('title', '')}")
        files = [f for *_, f in model_entries(graph, lock)]
        gb = sum((by_file.get(f) or {}).get("size") or 0 for f in files) / 1e9
        print(f"  model {meta.get('ledger_model') or MODEL_PREFIX + wid} · set {meta.get('model_set')} · "
              f"files: {', '.join(files)} ({gb:.1f} GB)")
        if meta.get("edit"):
            d, e, r = meta["defaults"], meta.get("estimate") or {}, meta["refs"]
            light = " · ".join(f"--lightning {k}: {v['steps']} steps, cfg {v['cfg']:g}" for k, v in meta["lightning"].items())
            print(f"  inputs: --image IN (image 1, edited) · --ref IMG x{r['min']}..{r['max']} (Picture 2..) · "
                  "--prompt | --prompt-file (text) · --size WxH (default: the input's) · "
                  f"--steps (default {d['steps']}) · --cfg (default {d['cfg']:g}) · {light} · "
                  f"--denoise (default {d['denoise']:g}) · --ref-mode full|vl (default {d['ref_mode']}) · --seed · "
                  "--negative (cfg > 1 only)")
            print(f"  constraints: one {meta['output'].get('ext', '.png')} · image 1 worked at ~{d['megapixels']:g} MP "
                  "(multiple of 16), output scaled back (Lanczos) · at most 3 images"
                  + (f" · {e['note']}" if e.get("note") else ""))
            print(f"  graph: {len(graph)} nodes · verified against a live /object_info: "
                  f"{'yes' if meta.get('verified') else 'no (unverified)'}")
            continue
        if meta.get("module"):
            comfy_module(meta["module"]).describe(_Helpers(), graph, meta, lock)
            continue
        if meta.get("kind") == "mesh":
            mesh3d().describe(_Helpers(), graph, meta, lock)
            continue
        if meta.get("kind") == "image":
            sz, d, e = meta["size"], meta["defaults"], meta.get("estimate") or {}
            print(f"  inputs: --prompt | --prompt-file (text) · --negative (cfg > 1 only) · --size WxH (default "
                  f"{sz['default'][0]}x{sz['default'][1]}) · --steps (default {d['steps']}; --turbo "
                  f"{meta['turbo']['steps']}) · --cfg (default {d['cfg']:g}; --turbo {meta['turbo']['cfg']:g}) · --seed")
            print(f"  constraints: one {meta['output'].get('ext', '.png')} · sides multiple of {meta['size_multiple']}, "
                  f"{sz['min']}..{sz['max']} · trained sizes " + ", ".join(f"{x}x{y}" for x, y in sz["trained"])
                  + (f" · {e['note']}" if e.get("note") else ""))
            print(f"  graph: {len(graph)} nodes · verified against a live /object_info: "
                  f"{'yes' if meta.get('verified') else 'no (unverified)'}")
            continue
        flags = [f"{v['flag']}" + (" (needs --image)" if v.get("needs") else "") for v in meta.get("images", {}).values()]
        if meta.get("refs"):
            flags.append(f"--ref IMG x{meta['refs']['min']}..{meta['refs']['max']} (<Picture n>) · --ref-size match|max")
        if meta.get("guides"):
            flags.append(f"--guide SECONDS=IMG (up to {meta['guides']['max']})")
        flags += ["--prompt | --prompt-file (" + ", ".join(PROMPT_FIELDS[meta['prompt_format']]) + ")",
                  f"--seconds (default {meta['defaults']['seconds']})",
                  f"--res {'|'.join(meta['res'])} (default {meta['defaults']['res']})",
                  f"--steps (default {meta['defaults']['steps']}; --turbo {meta['turbo']['steps']})", "--seed"]
        print("  inputs: " + " · ".join(flags))
        fr = meta["frames"]
        print(f"  constraints: {meta['fps']} fps · frames {fr['grid'][0]}k+{fr['grid'][1]} (snapped up), "
              f"{fr['min']}..{fr['max']} (trained {fr['trained'][0]}..{fr['trained'][1]}) · "
              + ", ".join(f"{k} {v[0]}x{v[1]}" for k, v in meta["res"].items())
              + " · frames center-cropped to the canvas aspect + Lanczos to its exact size"
              + (" · no negative prompt" if meta.get("negative") is False else ""))
        print(f"  graph: {len(graph)} nodes · verified against a live /object_info: "
              f"{'yes' if meta.get('verified') else 'no (unverified)'}")
    return 0


def interrupt(a):
    ids = []
    if a.prompt_id:
        ids = [a.prompt_id]
    else:
        a.ledger = a.ledger or os.environ.get("FILM_LEDGER")
        if not a.ledger:
            refuse("interrupt needs --prompt-id ID or --ledger L.csv (it never interrupts other people's jobs)")
        if not os.path.isfile(a.ledger):
            refuse(f"no such ledger: {a.ledger}")
        for _, r in ark.request_rows(ark.ledger_rows(a.ledger)):
            if r.get("status") == "pending" and str(r.get("model", "")).startswith(MODEL_PREFIX) and r.get("task_id"):
                ids.append(r["task_id"])
        if not ids:
            print(f"no open comfy job in {a.ledger}")
            return 0
    try:
        q = call("GET", "/queue")
    except ComfyError as e:
        print(f"ComfyUI is not reachable at {base_url()} ({e})", file=sys.stderr)
        return FAILED
    running = {x[1] for x in q.get("queue_running") or [] if len(x) > 1}
    pending = {x[1] for x in q.get("queue_pending") or [] if len(x) > 1}
    journal("interrupt", prompt_ids=[i for i in ids if i in running or i in pending][:10])
    failed = 0
    for pid in ids:
        if pid in running:
            try:
                call("POST", "/interrupt", {"prompt_id": pid})
            except ComfyError as e:
                failed += 1
                print(f"{pid}: running, interrupt FAILED ({e})", file=sys.stderr)
                continue
            print(f"{pid}: running -> interrupted (the `run` process writes the ledger row)")
        elif pid in pending:
            try:
                call("POST", "/queue", {"delete": [pid]})
            except ComfyError as e:
                failed += 1
                print(f"{pid}: queued, removal FAILED ({e})", file=sys.stderr)
                continue
            print(f"{pid}: queued -> removed from the queue")
        else:
            print(f"{pid}: not queued or running (if its `run` process died, close the row with "
                  f"python3 tools/ark.py ledger-close --req <id> --status abandoned --ledger L)")
    return FAILED if failed else 0


def free_cmd(a):
    """POST /free {unload_models, free_memory}: what `run` does before it releases the GPU lock, for the case a batch
    stopped after a --keep-models call. Never starts or queues anything (ComfyUI unloads after its current job).
    It takes the GPU lock without waiting (#91): while another job holds it (or waits in the queue) /free would
    unload the models under that job, so it is refused (exit 2)."""
    agent = (os.environ.get("FILM_AGENT") or "").strip()
    try:
        with gpu_run.gpu_lock(f"{agent + ': ' if agent else ''}comfy free", 0, quiet=True):
            try:
                call("POST", "/free", {"unload_models": True, "free_memory": True}, timeout=10)
            except ComfyError as e:
                print(f"ComfyUI is not reachable at {base_url()} ({e}): nothing to free", file=sys.stderr)
                return FAILED
    except gpu_run.GpuBusy as e:
        who = gpu_run.describe(e.holder) if e.holder else "jobs waiting in the GPU queue"
        refuse(f"/free would unload the models under {who}: wait until it ends (python tools/gpu_run.py status)")
    journal("free")
    print(f"comfy: asked ComfyUI at {base_url()} to unload its models (POST /free)")
    return 0


# --- CLI ----------------------------------------------------------------------------------------------------------
def positive_float(text):
    x = float(text)
    if not x > 0:
        raise argparse.ArgumentTypeError(f"must be > 0, not {text}")
    return x


p = argparse.ArgumentParser(description="ComfyUI local video engine (AI Film Lab)",
                            epilog="tools/comfy/README.md has the details.")
sp = p.add_subparsers(dest="cmd", required=True)
sp.add_parser("ping", help="ComfyUI version, python, torch, GPU, VRAM, offline flag")
s = sp.add_parser("start", help="run the installed ComfyUI headless on FILM_COMFY_URL (paid API nodes blocked)")
s.add_argument("--wait", type=int, default=120, help="seconds to wait for /system_stats (default 120)")
s.add_argument("--dry-run", action="store_true", help="print the command, start nothing")
i = sp.add_parser("install", help="check the install against comfy.lock.json; never downloads models")
i.add_argument("--dry-run", action="store_true", help="print the plan, change nothing")
i.add_argument("--portable", action="store_true", help="download + extract the pinned portable ComfyUI if none")
i.add_argument("--lock", default=None, help=argparse.SUPPRESS)
m = sp.add_parser("models", help="model files of the lock: present / size / (--verify) sha256; --inventory; --fetch")
m.add_argument("--set", default=None, help="only this model set (e.g. minimax-h3)")
m.add_argument("--verify", action="store_true", help="hash the files whose sha256 the lock pins (slow)")
m.add_argument("--inventory", action="store_true",
               help="read-only: every model file in ComfyUI's model folders, family, lab use, free disk space")
m.add_argument("--suggest-clean", action="store_true",
               help="read-only: files no lab workflow uses, leftovers, duplicates (comfy.py never deletes)")
m.add_argument("--fetch", default=None, metavar="SET",
               help="download a lock set from Hugging Face; without --yes only the plan is printed")
m.add_argument("--yes", action="store_true",
               help="with --fetch: the owner said yes to the printed plan, download it (main session only)")
m.add_argument("--lock", default=None, help=argparse.SUPPRESS)
sp.add_parser("workflows", help="the shipped workflows: inputs, constraints, model files")
r = sp.add_parser("run", help="one clip from a workflow (see the module help)")
r.add_argument("workflow")
r.add_argument("--image", default=None,
               help="h3-i2v: start frame (center-cropped to the canvas aspect, Lanczos to its size); "
                    "qwen-edit: image 1, the one edited; hunyuan3d: the concept, whole subject on plain white")
r.add_argument("--last", default=None, help="h3-i2v: end frame (first-last-frame; needs --image)")
r.add_argument("--ref", action="append", default=None, metavar="IMG",
               help="h3-r2v: reference image (repeat, 1-9); qwen-edit: Picture 2/3 (repeat, at most 2)")
r.add_argument("--ref-size", choices=["match", "max"], default=None, help="h3-r2v: ref image sizing (default match)")
r.add_argument("--guide", action="append", default=None, metavar="SECONDS=IMG",
               help="h3-r2v: anchor IMG at that time of the clip (repeat)")
r.add_argument("--prompt", default=None)
r.add_argument("--prompt-file", default=None,
               help="video: JSON/YAML with the workflow's prompt fields; image: a UTF-8 text file")
r.add_argument("--negative", default=None,
               help="qwen-t2i, qwen-edit (cfg > 1 only): negative prompt; refused for H3 (CFG-distilled) and at cfg 1")
r.add_argument("--seconds", type=positive_float, default=None, help="clip length, snapped up to 17k+5 frames (default 5)")
r.add_argument("--res", default=None, help="480p (864x480 draft) | 768p (1344x768, default)")
r.add_argument("--seed", type=int, default=None, help="default: random (printed and logged)")
r.add_argument("--steps", type=int, default=None, help="default: the workflow's (H3 20, qwen-t2i 30; --turbo: the LoRA's)")
r.add_argument("--size", default=None, metavar="WxH",
               help="image workflows: image size (qwen-t2i default 1664x928; qwen-edit default: the input's)")
r.add_argument("--fit", choices=["pad", "crop"], default=None,
               help="qwen-edit with --size of another aspect than the input: pad (the input padded with white to that "
                    "aspect, nothing lost) | crop (centre crop; the default up to 2x, beyond that one must be given)")
r.add_argument("--cfg", type=float, default=None,
               help="image workflows: CFG scale (qwen-t2i 2.5, --turbo 1; qwen-edit 4, --lightning 1)")
r.add_argument("--turbo", action="store_true", help="the workflow's speed LoRA (few steps): drafts only")
r.add_argument("--lightning", choices=["4", "8"], default=None,
               help="qwen-edit: lightx2v Lightning LoRA, 4 or 8 steps, cfg 1 (default: no LoRA, 40 steps, cfg 4)")
r.add_argument("--denoise", type=float, default=None,
               help="qwen-edit: 1.0 (default) redraws image 1; 0.6-0.85 keeps its shapes")
r.add_argument("--ref-mode", choices=["full", "vl"], default=None,
               help="qwen-edit: full (default: refs are also reference latents) | vl (refs only seen by the VL encoder)")
r.add_argument("--lora", action="append", default=None, metavar="FILE[:S]",
               help="qwen-edit: an extra LoRA of the lock (set qwen-edit-loras), strength -2..2 (default 1); "
                    "repeat, at most 3")
r.add_argument("--octree", type=int, default=None, help="hunyuan3d: mesh grid 256 (default) | 512 (finer, ~3 min)")
r.add_argument("--allow-bg", action="store_true",
               help="hunyuan3d, trellis2, pixal3d: send an image whose border is not plain white")
r.add_argument("--detail", type=int, default=None, help="moge, moge-pano: resolution level 0..9 (default 9, most detail)")
r.add_argument("--fov", type=float, default=None,
               help="moge: horizontal field of view in degrees (default 0 = estimated); pixal3d: of the input "
                    "(default: estimated by MoGe-3); pixal3d --views: of the views (default 20)")
r.add_argument("--views", default=None, metavar="LEFT,BACK,RIGHT",
               help="pixal3d: 1-3 more views of the subject on white, 90 degrees apart in the order left,back,right "
                    "('_' or an empty slot skips one: ,back.png); --image is the front -> the multi-view model (pixal3d-mv)")
r.add_argument("--edge", type=float, default=None,
               help="moge, moge-pano: drop mesh faces across depth jumps above this share (default 0.04; 0 = off)")
r.add_argument("--refine", type=int, default=None, help="moge, moge-pano: MoGe-3 refine steps 0..8 (default 3)")
r.add_argument("--video", default=None, metavar="CLIP.mp4",
               help="da3: depth of every frame of this clip (--out = a new folder <name>_depth_v<NN>)")
r.add_argument("--work-px", type=int, default=None,
               help="da3: working resolution, a multiple of 14 (default 1008 for a still, 504 for a clip)")
r.add_argument("--voxel-res", type=int, default=None,
               help="trellis2, pixal3d: shape resolution 1024 | 1536 (default 1536)")
r.add_argument("--faces", type=int, default=None, help="trellis2, pixal3d: triangle budget of the GLB (default 200000)")
r.add_argument("--texture-size", type=int, default=None,
               help="trellis2, pixal3d: PBR texture size 1024 | 2048 | 4096 (default 2048)")
r.add_argument("--mesh", default=None, metavar="IN.glb",
               help="mesh-solid: the raw mesh to close (a GLB of pixal3d, trellis2 or hunyuan3d)")
r.add_argument("--remesh-res", type=int, default=None,
               help="mesh-solid: voxel grid of the remesh, 32..2048 (default 512; 256 ~ 100k faces, 512 ~ 1M)")
r.add_argument("--fill", type=float, default=None,
               help="mesh-solid: cost of closing an opening, 0..1000 (default 20; lower closes larger openings)")
r.add_argument("--holes", type=float, default=None,
               help="mesh-solid: FillHoles closes holes up to this perimeter (default 0.03; 0 = off)")
r.add_argument("--drop-small", type=float, default=None,
               help="mesh-solid: drop shells below this share of the largest one's faces (default 0.01; 0 = keep all)")
r.add_argument("--revoxel", type=int, default=None, metavar="RES",
               help="mesh-solid: a second remesh pass at RES (sdf, manifold dual contouring) after FillHoles; "
                    "not measured on the lab PC yet")
r.add_argument("--out", required=True,
               help="<clips>/<name>_v<NN>.mp4 | <concepts>/<id>_v<NN>.png | <dir>/<id>_v<NN>.png | "
                    "<asset>_raw_v<NN>.glb | <dir>/<name>_v<NN>.glb (moge) | <dir>/<name>_depth_v<NN> (da3 --video) "
                    "(must not exist)")
r.add_argument("--ledger", default=None, help="the episode's ledger.csv (env FILM_LEDGER)")
r.add_argument("--no-ledger", action="store_true", help="ad-hoc test without a ledger (main session only)")
r.add_argument("--dry-run", action="store_true", help="validate and print the filled graph summary; send nothing")
r.add_argument("--timeout", type=positive_float, default=None,
               help="seconds before the job is interrupted (default: auto, max(2400, 3 x the GPU estimate))")
r.add_argument("--review", default=None, metavar="BUILD",
               help="publish progress + the clip/image to the review server (env FILM_REVIEW_BUILD; tools/review/)")
r.add_argument("--keep-models", action="store_true",
               help="leave the models in VRAM after the job (default: POST /free before the GPU lock is released; "
                    "for a batch of consecutive comfy runs)")
r.add_argument("--keep-frames", action="store_true", help="also extract the raw PNG frames to <clips>/<clip stem>/raw/000001.png (ffmpeg; the folder tools/layers/matte_seq.py keys from)")
t = sp.add_parser("interrupt", help="stop our own job: --prompt-id, or every open comfy job of --ledger")
t.add_argument("--prompt-id", default=None)
t.add_argument("--ledger", default=None)
sp.add_parser("free", help="POST /free: ComfyUI unloads its models (after a failed --keep-models batch); starts nothing")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):        # a Windows pipe (cp1252) must not crash on a Vietnamese prompt
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    argv = list(sys.argv[1:] if argv is None else argv)
    resume = None
    if argv[:1] == ["run"] and any(t == "--resume" or t.startswith("--resume=") for t in argv[1:]):
        argv, resume = resume_argv(argv)            # replays <out>.job.json (#91)
    a = p.parse_args(argv)
    if a.cmd == "run":
        a.run_argv = argv[1:]                       # recorded in <out>.job.json for --resume (seed pinned there)
        a.timeout_explicit = a.timeout is not None
        if a.timeout is None:
            a.timeout = TIMEOUT_FLOOR               # numeric for every workflow; run/run_image/mesh3d raise it (auto)
        a.resume_job = resume
        a.resume_of = (resume or {}).get("req")
        prev = {}
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                prev[sig] = signal.signal(sig, ark._on_signal)
            except ValueError:          # not the main thread (tests)
                pass
        try:
            code = run(a)
        except ark.Interrupted as e:
            print(f"{e}: stopped (see the ledger for the request's final row)", file=sys.stderr)
            raise
        finally:
            GPU_HOLD.close()                # the GPU lock run() took (if any)
            for sig, h in prev.items():
                signal.signal(sig, h)
    else:
        code = {"ping": ping, "start": start, "install": install, "models": models_cmd, "workflows": workflows_cmd,
                "interrupt": interrupt, "free": free_cmd}[a.cmd](a)
    if code:
        sys.exit(code)
    return 0


if __name__ == "__main__":
    main()
