"""geo3d runner (inside a model's venv): facts of the environment as one JSON line - python, torch, its CUDA version
and arch list, the GPU and its compute capability, the CUDA extensions found (spconv, cumm, torch_scatter, ...) with
their versions. Started by `geo3d.py env --probe` only (it creates a CUDA context: GPU lock). The verdict
(architecture mismatch, two CUDA runtimes) is tools/cuda_check.py's (infra, #102), not this file's.
"""
import argparse
import json
import sys

EXTS = ("spconv", "spconv-cu126", "spconv-cu128", "cumm", "cumm-cu126", "cumm-cu128", "torch_scatter",
        "torch-scatter", "torch_cluster", "torch-cluster", "flash_attn", "flash-attn", "trimesh", "pytorch_lightning",
        "transformers", "diffusers")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", default="")
    ap.add_argument("--src", default="")
    a = ap.parse_args(argv)
    from importlib import metadata
    facts = {"model": a.model, "python": sys.version.split()[0], "executable": sys.executable, "dists": {}}
    for name in EXTS:
        try:
            facts["dists"][name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            pass
    try:
        import torch
        facts.update(torch=torch.__version__, torch_cuda=torch.version.cuda, cuda=torch.cuda.is_available())
        if torch.cuda.is_available():
            facts.update(gpu=torch.cuda.get_device_name(0), capability=list(torch.cuda.get_device_capability(0)),
                         arch_list=torch.cuda.get_arch_list())
    except Exception as e:                                  # report, never crash: the probe is the diagnosis
        facts["torch_error"] = f"{type(e).__name__}: {e}"
    print("PROBE " + json.dumps(facts), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
