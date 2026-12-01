"""geo3d runner (inside the omni venv): Hunyuan3D-Omni, one GLB from an image under one control (skeleton pose, bbox
or points), with the local weights. Started by `geo3d.py omni gen` only; writes <out>/omni.glb (+ omni_points.ply,
omni_meta.json) and geo3d.py renames it to the requested file. Rewritten 2026-12-01 (#153: the round-4 file was lost)
from the official inference.py (infer_pose / infer_bbox / infer_point) with OUR inputs instead of demos/; NOT run on
this PC yet (the omni venv does not exist). The model code is the official Tencent Hunyuan3D-Omni checkout (Tencent
Hunyuan 3D Community License), imported, not copied.
Weights: <weights>/tencent__Hunyuan3D-Omni (from_pretrained of a local folder: no download) and
<weights>/facebook__dinov2-large (the image encoder: Dinov2Model.from_pretrained("facebook/dinov2-large") is sent to
that folder; HF_HUB_OFFLINE stays on).
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

DINO = "facebook/dinov2-large"


def local_dino(weights):
    """Send Dinov2Model.from_pretrained('facebook/dinov2-large') to the lab's copy (no hub access)."""
    from transformers import Dinov2Model
    path = os.path.join(weights, "facebook__dinov2-large")
    orig = Dinov2Model.from_pretrained.__func__

    def from_pretrained(cls, name, *a, **k):
        return orig(cls, path if name == DINO else name, *a, **k)

    Dinov2Model.from_pretrained = classmethod(from_pretrained)
    return path


def control(a, torch, np, pipeline):
    """-> (kwargs for the pipeline, description)."""
    dev, dt = pipeline.device, pipeline.dtype
    if a.pose:
        bones = torch.from_numpy(np.loadtxt(a.pose, ndmin=2)).to(dev).to(dt).unsqueeze(0)
        return {"pose": bones}, f"pose {tuple(bones.shape)}"
    if a.bbox:
        v = [float(x) for x in a.bbox.split(",")]
        return {"bbox": torch.FloatTensor(v).unsqueeze(0).unsqueeze(0).to(dev).to(dt)}, f"bbox {v}"
    pts = np.load(a.points)[:, :3]
    return {"point": torch.FloatTensor(pts).unsqueeze(0).to(dev).to(dt)}, f"points {len(pts)}"


def main(argv=None):
    ap = common.parser(__doc__.split("\n")[0])
    ap.add_argument("--image", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--pose", help="N x 6 bone segments (geo3d.py skeleton_to_omni)")
    g.add_argument("--bbox", help="W,H,D in 0..1")
    g.add_argument("--points", help=".npy (N, 3)")
    ap.add_argument("--steps", type=int, default=50)
    ap.add_argument("--octree", type=int, default=512)
    ap.add_argument("--guidance", type=float, default=4.5)
    ap.add_argument("--seed", type=int, default=1234)
    ap.add_argument("--flashvdm", action="store_true")
    a = ap.parse_args(argv)
    common.bootstrap(src=a.src, chdir=a.src)
    os.makedirs(a.out, exist_ok=True)
    import numpy as np
    import torch
    dino = local_dino(a.weights)
    from hy3dshape.pipelines import Hunyuan3DOmniSiTFlowMatchingPipeline
    from hy3dshape.postprocessors import DegenerateFaceRemover, FloaterRemover
    model = os.path.join(a.weights, "tencent__Hunyuan3D-Omni")
    if not os.path.isdir(model) or not os.path.isdir(dino):
        common.say(f"weights missing: {model} / {dino}")
        return 1
    common.say(f"Omni {a.image} steps {a.steps} octree {a.octree} guidance {a.guidance} seed {a.seed}")
    pipeline = Hunyuan3DOmniSiTFlowMatchingPipeline.from_pretrained(model, fast_decode=a.flashvdm)
    kw, what = control(a, torch, np, pipeline)
    common.say(f"control: {what}")
    result = pipeline(image=a.image, num_inference_steps=a.steps, octree_resolution=a.octree, mc_level=0,
                      guidance_scale=a.guidance, generator=torch.Generator("cuda").manual_seed(a.seed), **kw)
    mesh = DegenerateFaceRemover()(FloaterRemover()(result["shapes"][0][0]))
    mesh.export(os.path.join(a.out, "omni.glb"))
    pts = result["sampled_point"][0].float().cpu().numpy()
    with open(os.path.join(a.out, "omni_points.ply"), "w", encoding="utf-8", newline="\n") as f:
        f.write(f"ply\nformat ascii 1.0\nelement vertex {len(pts)}\nproperty float x\nproperty float y\n"
                "property float z\nend_header\n")
        f.writelines(f"{p[0]:.6f} {p[1]:.6f} {p[2]:.6f}\n" for p in pts)
    with open(os.path.join(a.out, "omni_meta.json"), "w", encoding="utf-8") as f:
        json.dump({"image": a.image, "control": what, "steps": a.steps, "octree": a.octree, "guidance": a.guidance,
                   "seed": a.seed, "faces": int(len(mesh.faces))}, f, indent=1)
    common.say(f"OMNI_DONE {len(mesh.faces)} faces")
    return 0


if __name__ == "__main__":
    sys.exit(main())
