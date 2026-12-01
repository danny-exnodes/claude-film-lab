"""geo3d runner (inside the hy3dpart venv): X-Part rebuilds the parts of a mesh (the faces hidden by other parts) from
the P3-SAM boxes, with the local weights. Started by `geo3d.py parts complete` only. Outputs in --out:
xpart_parts.glb, xpart_explode.glb, xpart_parts_bbox.glb, xpart_input_bbox.glb. Not run on this PC yet.
Adapted from the lab owner's .ai3d/scripts/run_xpart.py (the lab's own code); the model code is the official
Hunyuan3D-Part checkout, imported, not copied.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402


def main(argv=None):
    ap = common.parser(__doc__.split("\n")[0])
    ap.add_argument("--mesh", required=True)
    ap.add_argument("--aabb", required=True)
    ap.add_argument("--keep", default=None)
    ap.add_argument("--steps", type=int, default=50)
    ap.add_argument("--octree", type=int, default=512)
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--dtype", choices=["fp16", "bf16", "fp32"], default="fp16")
    a = ap.parse_args(argv)
    xp = os.path.join(a.src, "XPart")
    common.bootstrap(src=xp, chdir=xp)
    sys.path.append(os.path.join(a.src, "P3-SAM"))
    import time
    import numpy as np
    import pytorch_lightning as pl
    import torch
    from partgen.models import sonata
    cfg = os.path.join(xp, "partgen", "config", "sonata.json")
    sonata.load = lambda *x, **k: sonata.load_by_config(cfg)
    from partgen.partformer_pipeline import PartFormerPipeline
    pl.seed_everything(a.seed, workers=True)
    dt = {"fp16": torch.float16, "bf16": torch.bfloat16, "fp32": torch.float32}[a.dtype]
    t0 = time.time()
    pipe = PartFormerPipeline.from_pretrained(model_path=os.path.join(a.weights, "tencent__Hunyuan3D-Part"),
                                              verbose=True)
    pipe.bbox_predictor = None
    pipe.to(device="cuda", dtype=dt)
    common.say(f"loaded in {time.time() - t0:.1f} s")
    aabb = np.load(a.aabb)
    if a.keep:
        aabb = aabb[[int(x) for x in a.keep.split(",")]]
    obj, (out_bbox, gt_bbox, explode) = pipe(mesh_path=a.mesh, aabb=aabb, octree_resolution=a.octree,
                                             num_inference_steps=a.steps, seed=a.seed, output_type="trimesh")
    obj.export(os.path.join(a.out, "xpart_parts.glb"))
    out_bbox.export(os.path.join(a.out, "xpart_parts_bbox.glb"))
    gt_bbox.export(os.path.join(a.out, "xpart_input_bbox.glb"))
    explode.export(os.path.join(a.out, "xpart_explode.glb"))
    common.say(f"XPART_DONE peak vram {torch.cuda.max_memory_allocated() / 2**30:.1f} GB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
