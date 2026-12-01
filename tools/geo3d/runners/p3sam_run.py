"""geo3d runner (inside the hy3dpart venv): P3-SAM part segmentation of one mesh with the local weights (no
facebook/sonata download: Sonata is built from the config shipped in X-Part), then one coloured GLB per part.
Started by `geo3d.py parts segment` only. Outputs in --out: <stem>_parts_all.glb (faces coloured by part),
parts/<stem>_pNN_<name>.glb, parts.json (rank, id, faces, area %, colour, centre, bbox, components), aabb.npy,
face_ids.npy. NOT verified on this PC after the BSODs of 2026-11-27 (#102): the owner runs the smoke test first.
Adapted from the lab owner's .ai3d/scripts/run_p3sam.py and p3sam_export_parts.py (the lab's own code); the model code
is the official Hunyuan3D-Part checkout (Tencent Hunyuan 3D Community License), imported, not copied.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

PAL = [[230, 25, 75], [60, 180, 75], [255, 225, 25], [0, 130, 200], [245, 130, 48], [145, 30, 180], [70, 240, 240],
       [240, 50, 230], [210, 245, 60], [250, 190, 212], [0, 128, 128], [220, 190, 255], [170, 110, 40],
       [255, 250, 200], [128, 0, 0], [170, 255, 195], [128, 128, 0], [255, 215, 180], [0, 0, 128], [128, 128, 128]]


def export_parts(mesh, face_ids, out, stem, names=None, min_faces=0):
    import numpy as np
    import trimesh
    names = names or {}
    os.makedirs(os.path.join(out, "parts"), exist_ok=True)
    pal = np.array(PAL, np.uint8)
    ids = [int(i) for i in np.unique(face_ids) if i >= 0]
    area = mesh.area_faces
    ids.sort(key=lambda i: -area[face_ids == i].sum())
    cols = np.tile(np.array([40, 40, 40, 255], np.uint8), (len(mesh.faces), 1))
    stats = []
    for k, i in enumerate(ids):
        mask = face_ids == i
        if mask.sum() < min_faces:
            continue
        c = pal[k % len(pal)]
        cols[mask, :3] = c
        sub = mesh.submesh([np.nonzero(mask)[0]], append=True)
        sub.visual = trimesh.visual.ColorVisuals(sub, face_colors=np.tile(np.r_[c, 255], (len(sub.faces), 1)))
        nm = names.get(str(i), f"part{k:02d}")
        fn = f"{stem}_p{k:02d}_{nm}.glb"
        sub.export(os.path.join(out, "parts", fn))
        b = sub.bounds
        comp = trimesh.graph.connected_components(sub.face_adjacency, nodes=np.arange(len(sub.faces)))
        stats.append({"rank": k, "id": i, "name": nm, "file": f"parts/{fn}", "faces": int(mask.sum()),
                      "area_pct": round(100 * float(area[mask].sum() / area.sum()), 2),
                      "color": "#" + "".join(f"{int(x):02x}" for x in c),
                      "center": [round(float(x), 4) for x in sub.centroid],
                      "bbox_min": [round(float(x), 4) for x in b[0]], "bbox_max": [round(float(x), 4) for x in b[1]],
                      "components": int(len(comp))})
    allm = trimesh.Trimesh(mesh.vertices, mesh.faces, process=False)
    allm.visual = trimesh.visual.ColorVisuals(allm, face_colors=cols)
    allm.export(os.path.join(out, f"{stem}_parts_all.glb"))
    with open(os.path.join(out, "parts.json"), "w", encoding="utf-8") as f:
        json.dump({"parts": stats, "unlabeled_faces": int((face_ids < 0).sum()), "total_faces": int(len(mesh.faces))},
                  f, indent=1, ensure_ascii=False)
    return stats


def main(argv=None):
    ap = common.parser(__doc__.split("\n")[0])
    ap.add_argument("--mesh", required=True)
    ap.add_argument("--stem", required=True)
    ap.add_argument("--point-num", type=int, default=100000)
    ap.add_argument("--prompt-num", type=int, default=400)
    ap.add_argument("--threshold", type=float, default=0.95)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--device", choices=["cuda", "cpu"], default="cuda")
    a = ap.parse_args(argv)
    demo = os.path.join(a.src, "P3-SAM", "demo")
    common.bootstrap(src=demo, chdir=demo)
    sys.path.append(os.path.join(a.src, "P3-SAM"))
    sys.path.append(os.path.join(a.src, "XPart", "partgen"))
    import numpy as np
    import torch
    import trimesh
    if a.device == "cpu":                                   # unverified: the official code may assume CUDA
        torch.set_default_device("cpu")
    from models import sonata
    cfg = os.path.join(a.src, "XPart", "partgen", "config", "sonata.json")
    sonata.load = lambda *x, **k: sonata.load_by_config(cfg)
    import auto_mask as AM
    ckpt = os.path.join(a.weights, "tencent__Hunyuan3D-Part", "p3sam", "p3sam.safetensors")
    common.say(f"P3-SAM {a.mesh} points {a.point_num} prompts {a.prompt_num} device {a.device}")
    model = AM.AutoMask(ckpt)
    mesh = trimesh.load(a.mesh, force="mesh")
    AM.set_seed(a.seed)
    raw = os.path.join(a.out, "raw")
    os.makedirs(raw, exist_ok=True)
    aabb, face_ids, mesh = model.predict_aabb(mesh, save_path=raw, point_num=a.point_num, prompt_num=a.prompt_num,
                                              threshold=a.threshold, post_process=0, save_mid_res=0, show_info=1,
                                              seed=a.seed, is_parallel=0, clean_mesh_flag=1)
    np.save(os.path.join(a.out, "aabb.npy"), np.asarray(aabb))
    np.save(os.path.join(a.out, "face_ids.npy"), np.asarray(face_ids))
    mesh.export(os.path.join(a.out, f"{a.stem}_clean_for_parts.glb"))
    stats = export_parts(mesh, np.asarray(face_ids), a.out, a.stem)
    common.say(f"P3SAM_DONE {len(stats)} parts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
