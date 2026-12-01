"""geo3d runner (inside a model's venv): the smoke test of the env, the smallest CUDA work that goes through the same
code paths as the model (#102, #153). Started by `geo3d.py <job> --smoke-only --watched` through
tools/cuda_check.py smoke only (GPU lock, timeout that kills the process tree, the owner at the screen; the check of
every compiled file of the venv, the checkout and the shims has passed before it starts). Steps, each timed and
synchronised, stop at the first failure:
  1 torch: CUDA available, the GPU's sm_XY in torch.cuda.get_arch_list() (or a PTX of its generation)
  2 a 256x256 matmul on the GPU
  3 attention through the lab shim (flash_attn -> torch SDPA), 2 sequences of 64 tokens
  4 parts, unirig: torch_scatter shim segment_csr; torch_cluster shim fps on 2 000 points
  5 parts, unirig: spconv SubMConv3d on 10 000 random voxels (the #102 crash path), when spconv is installed
  6 omni: import of hy3dshape from the checkout (no weights loaded)
  7 the lock weights of the model exist under --weights (names only, sizes are geo3d.py's job)
Writes <out>/smoke.json {model, steps: [{name, ok, seconds, detail}], ok}; prints SMOKE_OK or SMOKE_FAILED; exit 0/1.
Never loads model weights, never downloads (HF_HUB_OFFLINE from geo3d.py).
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

WEIGHT_DIRS = {"parts": ["tencent__Hunyuan3D-Part"], "unirig": ["VAST-AI__UniRig"],
               "omni": ["tencent__Hunyuan3D-Omni", "facebook__dinov2-large"]}


def _sync(torch):
    if torch.cuda.is_available():
        torch.cuda.synchronize()


def step_torch(torch, model, src):
    if not torch.cuda.is_available():
        raise RuntimeError("torch.cuda.is_available() is False")
    cap = torch.cuda.get_device_capability(0)
    want = f"sm_{cap[0]}{cap[1]}"
    arch = torch.cuda.get_arch_list()
    ptx = [a for a in arch if a.startswith("compute_") and cap[0] * 10 <= int("".join(c for c in a if c.isdigit()))
           <= cap[0] * 10 + cap[1]]
    if want not in arch and not ptx:
        raise RuntimeError(f"torch arch list {arch} has no {want}")
    return f"torch {torch.__version__} CUDA {torch.version.cuda} on {torch.cuda.get_device_name(0)} ({want})"


def step_matmul(torch, model, src):
    a = torch.randn(256, 256, device="cuda")
    b = (a @ a.T).sum().item()
    return f"sum {b:.3g}"


def step_attention(torch, model, src):
    from flash_attn import flash_attn_varlen_qkvpacked_func
    qkv = torch.randn(128, 3, 4, 32, device="cuda", dtype=torch.float16)
    cu = torch.tensor([0, 64, 128], device="cuda", dtype=torch.int32)
    out = flash_attn_varlen_qkvpacked_func(qkv, cu, 64)
    import flash_attn
    return f"flash_attn {getattr(flash_attn, '__version__', '?')} -> {tuple(out.shape)}"


def step_scatter(torch, model, src):
    from torch_cluster import fps
    from torch_scatter import segment_csr
    x = torch.randn(2000, 3, device="cuda")
    idx = fps(x, ratio=0.01)
    s = segment_csr(torch.ones(10, 2, device="cuda"), torch.tensor([0, 4, 10], device="cuda"))
    return f"fps {idx.numel()} points, segment_csr {s.tolist()}"


def step_spconv(torch, model, src):
    try:
        import spconv.pytorch as spconv
    except ImportError:
        return "spconv not installed: skipped"
    n = 10000
    coords = torch.unique(torch.randint(0, 64, (n, 3), device="cuda", dtype=torch.int32), dim=0)
    coords = torch.cat([torch.zeros(len(coords), 1, device="cuda", dtype=torch.int32), coords], 1)
    feats = torch.randn(len(coords), 16, device="cuda")
    x = spconv.SparseConvTensor(feats, coords, [64, 64, 64], 1)
    conv = spconv.SubMConv3d(16, 16, 3, indice_key="smoke").cuda()
    y = conv(x)
    return f"SubMConv3d on {len(coords)} voxels -> {tuple(y.features.shape)}"


def step_hy3dshape(torch, model, src):
    if src and src not in sys.path:
        sys.path.insert(0, src)
    import hy3dshape  # noqa: F401
    from hy3dshape.pipelines import Hunyuan3DOmniSiTFlowMatchingPipeline  # noqa: F401
    return "hy3dshape imports"


def run(model, src, weights, out):
    import torch
    steps = [("torch", step_torch), ("matmul", step_matmul), ("attention", step_attention)]
    if model in ("parts", "unirig"):
        steps += [("scatter", step_scatter), ("spconv", step_spconv)]
    if model == "omni":
        steps += [("hy3dshape", step_hy3dshape)]
    res = []
    for name, fn in steps:
        t0 = time.monotonic()
        try:
            detail = fn(torch, model, src)
            _sync(torch)
            ok = True
        except Exception as e:                      # report and stop: the smoke test is the diagnosis
            detail, ok = f"{type(e).__name__}: {e}", False
        res.append({"name": name, "ok": ok, "seconds": round(time.monotonic() - t0, 3), "detail": detail})
        common.say(f"smoke {name}: {'ok' if ok else 'FAILED'} ({detail})")
        if not ok:
            break
    if all(r["ok"] for r in res):
        missing = [d for d in WEIGHT_DIRS.get(model, []) if not os.path.isdir(os.path.join(weights, d))]
        res.append({"name": "weights", "ok": not missing, "seconds": 0.0,
                    "detail": f"missing under {weights}: {', '.join(missing)}" if missing else "present"})
    return res


def main(argv=None):
    ap = common.parser(__doc__.split("\n")[0])
    ap.add_argument("--model", required=True, choices=sorted(WEIGHT_DIRS))
    a = ap.parse_args(argv)
    common.bootstrap()
    os.makedirs(a.out, exist_ok=True)
    res = run(a.model, a.src, a.weights, a.out)
    ok = bool(res) and all(r["ok"] for r in res)
    with open(os.path.join(a.out, "smoke.json"), "w", encoding="utf-8") as f:
        json.dump({"model": a.model, "python": sys.executable, "steps": res, "ok": ok}, f, indent=1)
    print("SMOKE_OK" if ok else "SMOKE_FAILED", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
