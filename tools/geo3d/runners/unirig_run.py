"""geo3d runner (inside the unirig venv): UniRig skeleton (+ skin with --skin) of one mesh with the local weights.
Started by `geo3d.py rig auto` only. Outputs in --out: <stem>_skeleton.fbx (+ <stem>_rigged.glb with --skin), the
task files it wrote (unirig_*.yaml) and the extracted data (npz/). Rewritten 2026-12-01 (#153: the round-4 file was
lost) from the official launch/inference/{generate_skeleton,generate_skin,merge}.sh and the lab owner's
.ai3d/scripts/run_unirig.py; NOT run on this PC yet (the unirig venv is refused by tools/cuda_check.py: spconv-cu126,
#102). The model code is the official VAST-AI-Research/UniRig checkout (MIT), imported, not copied.
Steps (each a child process of this python, cwd = the checkout, so UniRig's relative configs resolve):
  1 python -m src.data.extract (Blender's bpy module in the venv) -> npz/
  2 run.py --task <out>/unirig_skeleton.yaml (checkpoint = <weights>/VAST-AI__UniRig/skeleton/...) -> skeleton FBX
  3 --skin: extract of the skeleton FBX, run.py --task <out>/unirig_skin.yaml --data_name raw_data.npz, then
    python -m src.inference.merge (source = skin FBX, target = the mesh) -> rigged GLB (as generate_skin.sh, merge.sh)
The task files copy the official ones with the lab's changes: absolute local checkpoints, the SDPA model config
(configs/model/lab_unirig_ar_sdpa.yaml when the checkout has it: no flash-attn wheel on Windows).
opt-350m (#172): the model config names the folder of the OPT-350m config (the transformer's architecture; its
weights come from the UniRig checkpoint). When <weights>/facebook__opt-350m/config.json exists (geo3d.lock.json, set
unirig; put there by `geo3d.py models --migrate`), the runner writes <out>/unirig_model.yaml = the checkout's model
config with pretrained_model_name_or_path pointing at the shared folder, and the skeleton task names that file
(run.py joins 'configs/model' with the name: an absolute name wins). Without it: the checkout's config as it is.
"""
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

SKELETON_CKPT = ("skeleton", "articulation-xl_quantization_256", "model.ckpt")
SKIN_CKPT = ("skin", "articulation-xl", "model.ckpt")
SUFFIX = "obj,fbx,FBX,dae,glb,gltf,vrm"
OPT_DIR = "facebook__opt-350m"          # geo3d.lock.json, set unirig (#172)
OPT_LINE = re.compile(r"(?m)^(\s*pretrained_model_name_or_path:\s*).*$")


def model_name(src):
    """The model config of the skeleton task in the checkout: the lab's SDPA one when it is there."""
    return "lab_unirig_ar_sdpa" if os.path.isfile(os.path.join(src, "configs", "model", "lab_unirig_ar_sdpa.yaml")) \
        else "unirig_ar_350m_1024_81920_float32"


def model_yaml(src, weights):
    """#172: the checkout's model config with the OPT-350m folder replaced by <weights>/facebook__opt-350m, or None
    when that folder has no config.json yet, or the checkout's config cannot be read or names no such folder (then
    the checkout's own config is used unchanged)."""
    opt = os.path.join(weights, OPT_DIR)
    if not os.path.isfile(os.path.join(opt, "config.json")):
        return None
    try:
        with open(os.path.join(src, "configs", "model", model_name(src) + ".yaml"), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return None
    if not OPT_LINE.search(text):
        return None
    path = opt.replace("\\", "/")
    return OPT_LINE.sub(lambda m: m.group(1) + path, text, count=1)


def task_yaml(src, weights, kind, model=None):
    """The text of the task file for kind skeleton|skin (YAML written by hand: no yaml import needed here).
    model: the skeleton task's model config (a name under configs/model, or an absolute path without .yaml)."""
    if kind == "skeleton":
        ckpt = os.path.join(weights, "VAST-AI__UniRig", *SKELETON_CKPT).replace("\\", "/")
        model = model or model_name(src)
        return f"""mode: predict
debug: False
experiment_name: quick_inference_skeleton_articulationxl_ar_256
resume_from_checkpoint: {ckpt}

components:
  data: quick_inference
  tokenizer: tokenizer_parts_articulationxl_256
  transform: inference_ar_transform
  model: {model}
  system: ar_inference_articulationxl
  data_name: raw_data.npz

writer:
  __target__: ar
  output_dir: ~
  add_num: False
  repeat: 1
  export_npz: predict_skeleton
  export_obj: skeleton
  export_fbx: skeleton

trainer:
  max_epochs: 1
  num_nodes: 1
  devices: 1
  precision: bf16-mixed
  accelerator: gpu
  strategy: auto
"""
    ckpt = os.path.join(weights, "VAST-AI__UniRig", *SKIN_CKPT).replace("\\", "/")
    transform = "lab_skin_transform" if os.path.isfile(os.path.join(src, "configs", "transform",
                                                                    "lab_skin_transform.yaml")) \
        else "inference_skin_transform"
    return f"""mode: predict
debug: False
experiment_name: quick_inference_skin
resume_from_checkpoint: {ckpt}

components:
  data: quick_inference
  transform: {transform}
  model: unirig_skin
  system: skin
  data_name: raw_data.npz

writer:
  __target__: skin
  output_dir: results
  add_num: False
  repeat: 1
  save_name: predict
  export_npz: predict_skin
  export_fbx: result_fbx

trainer:
  num_nodes: 1
  devices: 1
  precision: bf16-mixed
  accelerator: gpu
  strategy: auto
  inference_mode: True
"""


def steps(a):
    """The child commands, in order: [(name, argv)] (argv after `python this_file --step`)."""
    npz = os.path.join(a.out, "npz")
    skel = os.path.join(a.out, f"{a.stem}_skeleton.fbx")
    out = [("extract", ["-m", "src.data.extract", "--config=configs/data/quick_inference.yaml",
                        f"--require_suffix={SUFFIX}", "--force_override=true", "--num_runs=1", "--id=0",
                        f"--time={time.strftime('%Y_%m_%d_%H_%M_%S')}", f"--faces_target_count={a.faces}",
                        f"--input={a.mesh}", f"--output_dir={npz}"]),
           ("skeleton", ["run.py", f"--task={os.path.join(a.out, 'unirig_skeleton.yaml')}", f"--seed={a.seed}",
                         f"--input={a.mesh}", f"--output={skel}", f"--npz_dir={npz}"])]
    if a.skin:
        skin = os.path.join(a.out, f"{a.stem}_skin.fbx")
        out += [("extract skeleton", ["-m", "src.data.extract", "--config=configs/data/quick_inference.yaml",
                                      f"--require_suffix={SUFFIX}", "--force_override=true", "--num_runs=1", "--id=0",
                                      f"--time={time.strftime('%Y_%m_%d_%H_%M_%S')}",
                                      f"--faces_target_count={a.faces}", f"--input={skel}", f"--output_dir={npz}"]),
                ("skin", ["run.py", f"--task={os.path.join(a.out, 'unirig_skin.yaml')}", f"--seed={a.seed}",
                          f"--input={skel}", f"--output={skin}", f"--npz_dir={npz}", "--data_name=raw_data.npz"]),
                ("merge", ["-m", "src.inference.merge", f"--require_suffix={SUFFIX}", "--num_runs=1", "--id=0",
                           f"--source={skin}", f"--target={a.mesh}",
                           f"--output={os.path.join(a.out, a.stem + '_rigged.glb')}"])]
    return out


def run_step(argv):
    """`--step -m module args...` or `--step script.py args...`: run one official entry point in this process (the
    lab bootstrap first; torch.backends.cuda.sdp_kernel exists again for UniRig on torch >= 2.10)."""
    import runpy
    import torch
    if not hasattr(torch.backends.cuda, "sdp_kernel"):
        import contextlib
        torch.backends.cuda.sdp_kernel = lambda **k: contextlib.nullcontext()
    if argv[0] == "-m":
        sys.argv = [argv[1]] + argv[2:]
        runpy.run_module(argv[1], run_name="__main__", alter_sys=True)
    else:
        sys.argv = [argv[0]] + argv[1:]
        runpy.run_path(argv[0], run_name="__main__")
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--step"]:
        src = os.getcwd()
        common.bootstrap(src=src)
        return run_step(argv[1:])
    ap = common.parser(__doc__.split("\n")[0])
    ap.add_argument("--mesh", required=True)
    ap.add_argument("--stem", required=True)
    ap.add_argument("--seed", type=int, default=12345)
    ap.add_argument("--faces", type=int, default=50000)
    ap.add_argument("--skin", action="store_true")
    a = ap.parse_args(argv)
    common.bootstrap()
    os.makedirs(a.out, exist_ok=True)
    model = None
    text = model_yaml(a.src, a.weights)
    if text:                                # #172: OPT-350m's config from the shared models folder
        with open(os.path.join(a.out, "unirig_model.yaml"), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        model = os.path.abspath(os.path.join(a.out, "unirig_model")).replace("\\", "/")
        common.say(f"UniRig model config: {model}.yaml (opt-350m from {os.path.join(a.weights, OPT_DIR)})")
    for kind in ("skeleton", "skin"):
        with open(os.path.join(a.out, f"unirig_{kind}.yaml"), "w", encoding="utf-8", newline="\n") as f:
            f.write(task_yaml(a.src, a.weights, kind, model))
    for name, args in steps(a):
        common.say(f"UniRig {name}: {' '.join(args[:2])} ...")
        t0 = time.monotonic()
        rc = subprocess.call([sys.executable, os.path.abspath(__file__), "--step"] + args, cwd=a.src)
        common.say(f"UniRig {name}: exit {rc} in {time.monotonic() - t0:.0f} s")
        if rc != 0:
            return rc
    common.say("UNIRIG_DONE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
