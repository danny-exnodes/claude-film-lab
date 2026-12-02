"""tools/comfy/comfy.py models --inventory / --suggest-clean / --fetch (issue #75). The Hugging Face side is a fake
server (http.server in a thread, tree API + resolve with Range); nothing reaches the network or a real model folder."""
import hashlib, json, os, re, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, unquote, urlparse

import test_comfy as tc
from helpers import REPO

comfy = tc.comfy
LOCK = json.loads((REPO / "tools" / "comfy" / "comfy.lock.json").read_text(encoding="utf-8"))


class FakeHF:
    """GET /api/models/<org>/<repo>/tree/<rev>[/<dir>] and /<org>/<repo>/resolve/<rev>/<path> (Range: 206)."""

    def __init__(self, files):
        self.files = files                 # {(repo, path): bytes}
        self.calls, self.ranges = [], []
        self.ignore_range, self.serve = False, {}     # serve: (repo, path) -> other bytes (a corrupt mirror)
        self.oid = {}                       # (repo, path) -> sha256 shown by the API (default: the real one)
        self.redirect = True                # resolve answers 302 to a /cdn/ URL first, like huggingface.co
        self.page = None                    # tree listing page size (Link: <...?cursor=N>; rel="next"), None = one page
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, code, body=b"", headers=()):
                self.send_response(code)
                for k, v in headers:
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = unquote(urlparse(self.path).path)
                fake.calls.append(path)
                m = re.fullmatch(r"/api/models/([^/]+/[^/]+)/tree/([^/]+)(?:/(.*))?", path)
                if m:
                    repo, d = m.group(1), m.group(3) or ""
                    out = []
                    for (r, p), data in fake.files.items():
                        parent = p.rsplit("/", 1)[0] if "/" in p else ""
                        if r == repo and parent == d:
                            oid = fake.oid.get((r, p), hashlib.sha256(data).hexdigest())
                            out.append({"type": "file", "oid": "0" * 40, "size": len(data), "path": p,
                                        "lfs": {"oid": oid, "size": len(data), "pointerSize": 134}})
                    headers = [("Content-Type", "application/json")]
                    if fake.page:
                        start = int((parse_qs(urlparse(self.path).query).get("cursor") or ["0"])[0])
                        if start + fake.page < len(out):
                            headers.append(("Link", f'<{urlparse(self.path).path}?cursor={start + fake.page}>; '
                                                    'rel="next"'))
                        out = out[start:start + fake.page]
                    return self.send(200, json.dumps(out).encode(), headers)
                m = re.fullmatch(r"/(cdn/)?([^/]+/[^/]+)/resolve/([^/]+)/(.*)", path)
                if m:
                    key = (m.group(2), m.group(4))
                    if key not in fake.files:
                        return self.send(404, b"not found")
                    if fake.redirect and not m.group(1):
                        return self.send(302, b"", [("Location", "/cdn" + self.path)])
                    data = fake.serve.get(key, fake.files[key])
                    rng = self.headers.get("Range")
                    fake.ranges.append(rng)
                    if rng and not fake.ignore_range:
                        start = int(re.match(r"bytes=(\d+)-", rng).group(1))
                        return self.send(206, data[start:], [("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")])
                    return self.send(200, data)
                self.send(404, b"no route")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class ModelsCase(tc.ComfyCase):
    def setUp(self):
        super().setUp()
        os.environ["FILM_HF_URL"] = "http://127.0.0.1:9"        # closed port unless a test starts the fake HF
        os.environ.pop("FILM_AGENT", None)                      # --fetch --yes is main-session only
        self.models = self.tmp / "models"

    def put(self, rel, size_or_data, root=None):
        p = (root or self.models) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        data = size_or_data if isinstance(size_or_data, bytes) else None
        with open(p, "wb") as f:
            if data is not None:
                f.write(data)
            else:
                f.truncate(size_or_data)            # sparse
        return p

    def hf(self, files):
        f = FakeHF(files)
        self.addCleanup(f.stop)
        os.environ["FILM_HF_URL"] = f.url
        return f

    def lock(self, entries, sets=None):
        lock = {"comfyui": LOCK["comfyui"], "custom_nodes": [], "models": entries}
        if sets:
            lock["sets"] = sets
        self.n_locks = getattr(self, "n_locks", 0) + 1
        p = self.tmp / f"lock{self.n_locks}.json"
        p.write_text(json.dumps(lock), encoding="utf-8")
        return str(p)

    def entry(self, file, data, folder="diffusion_models", repo="Org/Repo", path=None, sha=None, set_="edit-set"):
        return {"set": set_, "folder": folder, "file": file, "workflows": [], "size": len(data),
                "sha256": sha, "hf": {"repo": repo, "path": path or f"split_files/{folder}/{file}", "revision": "main"},
                "license": "test"}


class TestInventory(ModelsCase):
    def test_inventory_families_usage_and_drives(self):
        self.put("diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors", 3000)
        self.put("diffusion_models/qwen_image_edit_2511_fp8mixed.safetensors", 2000)
        self.put("loras/Qwen-Image-Edit-2511-Lightning-8steps-V1.0-bf16.safetensors", 100)
        self.put("text_encoders/qwen_2.5_vl_7b_fp8_scaled.safetensors", 900)
        self.put("diffusion_models/wan2.2_animate_14B_bf16.safetensors", 5000)
        self.put("diffusion_models/ltx-2.3-22b-dev-fp8.safetensors", 4000)
        self.put("text_encoders/gemma_3_12B_it_fp4.safetensors", 700)
        self.put("diffusion_models/seedvr2_3b_int8_convrot.safetensors", 600)
        self.put("checkpoints/hunyuan_3d_v2.1.safetensors", 800)
        self.put("diffusion_models/z_image_turbo_bf16.safetensors", 500)
        self.put("upscale_models/4x_foo.pth", 50)
        self.put("loras/readme.txt", 10)                                    # not a model file
        other = self.tmp / "other-root"                                     # an extra_model_paths base_path
        self.put("vae/wan_2.1_vae.safetensors", 300, root=other)
        yaml = self.tmp / "paths.yaml"
        yaml.write_text(f"comfy.desktop_0:\n  base_path: '{self.models}'\n  is_default: true\n"
                        f"other:\n  base_path: \"{other}\"\n  vae: vae/\n", encoding="utf-8")
        os.environ["FILM_COMFY_MODEL_PATHS"] = str(yaml)
        before = sorted(p for p in self.tmp.rglob("*"))
        code, out, err = self.run_comfy("models", "--inventory")
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(p for p in self.tmp.rglob("*")), before, "read-only")
        self.assertIn(f"model folders: [1] {self.models} · [2] {other}", out)
        self.assertRegex(out, r"(?m)^Wan +0\.00  - +\[2\] vae/wan_2\.1_vae\.safetensors +-$")
        self.assertRegex(out, r"(?m)^family +GB  status +folder/file +lab$")                 # #226: the status column
        line = lambda name: next(l for l in out.splitlines() if name in l)
        self.assertRegex(line("minimax_h3_fl2va"), r"^H3 .* h3-i2v \(lock set minimax-h3\)$")
        self.assertRegex(line("minimax_h3_fl2va"), r"^H3 +0\.00  verified_local \[1\] diffusion_models/")
        self.assertRegex(line("hunyuan_3d_v2.1"), r"^Hunyuan3D +0\.00  verified_local ")
        self.assertRegex(line("qwen_image_edit_2511"), r"^Qwen-Edit .* qwen-edit \(lock set qwen-image-edit-2511\)$")
        self.assertRegex(line("Lightning-8steps"), r"^Qwen-Edit .* qwen-edit ")
        self.assertRegex(line("qwen_2.5_vl"), r"^Qwen-Image .* qwen-edit, qwen-t2i \(lock set qwen-image\)$")
        self.assertRegex(line("wan2.2_animate"), r"^Wan .* -$")
        self.assertRegex(line("wan_2.1_vae"), r"^Wan ")
        self.assertRegex(line("ltx-2.3"), r"^LTX ")
        self.assertRegex(line("gemma_3"), r"^LTX ")
        self.assertRegex(line("seedvr2_3b"), r"^SeedVR2 ")
        self.assertRegex(line("hunyuan_3d_v2.1"), r"^Hunyuan3D .*\(lock set hunyuan3d-2.1\)")
        self.assertRegex(line("z_image_turbo"), r"^Z-Image ")
        self.assertRegex(line("4x_foo.pth"), r"^other ")
        self.assertNotIn("readme.txt", out)
        self.assertRegex(out, r"families: H3 0\.0 GB \(1\) · Qwen-Edit 0\.0 GB \(2\) · .* total 0\.0 GB in 12 files")
        self.assertRegex(out, r"drives: .* GB free of .* GB")
        self.assertNotIn("clean-up candidates", out)

    def geo3d_lock(self, sets=None, models=None):
        """A small geo3d lock in place of tools/geo3d/geo3d.lock.json."""
        lock = {"sets": sets or {"unirig": {"status": "blocked", "reason": "needs spconv (sm_120)"},
                                 "dinov2-large": {"status": "official_only"}},
                "models": models or [
                    {"set": "unirig", "dir": "VAST-AI__UniRig", "folder": "skeleton/x", "file": "model.ckpt", "size": 700,
                     "used_by": "geo3d rig auto"},
                    {"set": "unirig", "dir": "facebook__opt-350m", "folder": ".", "file": "config.json", "size": 644,
                     "optional": True},
                    {"set": "dinov2-large", "dir": "facebook__dinov2-large", "folder": ".", "file": "model.safetensors",
                     "size": 900, "used_by": "geo3d omni gen"}]}
        p = self.tmp / "geo3d.lock.json"
        p.write_text(json.dumps(lock), encoding="utf-8")
        patch = mock.patch.object(comfy, "GEO3D_LOCK", str(p))
        patch.start()
        self.addCleanup(patch.stop)
        return lock

    def test_inventory_reads_the_geo3d_lock(self):
        """#143: the weights of tools/geo3d/geo3d.lock.json are named in the table, get their own section, and are
        never clean-up candidates (their file names are generic: matched by path, not by name)."""
        self.geo3d_lock()
        self.put("geo3d/VAST-AI__UniRig/skeleton/x/model.ckpt", 700)
        self.put("geo3d/VAST-AI__UniRig/skin/extra.ckpt", 50)              # in a geo3d folder, not in the lock
        self.put("checkpoints/model.ckpt", 700)                            # same name and size elsewhere: not geo3d
        self.put("diffusion_models/qwen_image_2512_fp8_e4m3fn.safetensors", 1000)
        code, out, err = self.run_comfy("models", "--inventory", "--suggest-clean")
        self.assertEqual(code, 0, err)
        line = lambda name: next(l for l in out.splitlines() if name in l)
        self.assertRegex(line("geo3d/VAST-AI__UniRig/skeleton/x/model.ckpt"),
                         r"^geo3d +0\.00  blocked +geo3d/VAST.* geo3d rig auto \(geo3d lock set unirig\)$")
        self.assertRegex(line("skin/extra.ckpt"), r"^geo3d .* tools/geo3d \(geo3d lock set unirig\)$")
        self.assertRegex(line("checkpoints/model.ckpt"), r"^other +0\.00  - +checkpoints/model\.ckpt +-$")
        self.assertIn(f"geo3d weights ({self.models / 'geo3d'}; tools/geo3d/geo3d.lock.json", out)
        self.assertRegex(out, r"(?m)^  unirig +blocked +1/2 files +0\.00 GB  facebook__opt-350m/config\.json: not in "
                              r"the folder yet \(optional\)$")
        self.assertRegex(out, r"(?m)^  dinov2-large +official_only +0/1 files +0\.00 GB  not installed$")
        self.assertRegex(out, r"(?m)^  geo3d +unirig +blocked +- +- +- +needs spconv \(sm_120\)$")
        self.assertRegex(out, r"families: .* geo3d 0\.0 GB \(2\) · other 0\.0 GB \(1\)")
        clean = out[out.index("clean-up candidates"):]
        self.assertNotIn("geo3d", clean.split("\n", 1)[1])
        self.assertIn(str(self.models / "checkpoints" / "model.ckpt"), clean)
        self.assertIn("total 0.0 GB in 1 file(s)", clean)

    def test_geo3d_root_and_a_broken_geo3d_lock(self):
        self.geo3d_lock()
        self.assertEqual(comfy.geo3d_root(), str(self.models / "geo3d"))                # not there yet: the new place
        os.environ["LOCALAPPDATA"] = str(self.tmp / "la")
        old = self.tmp / "la" / "film-lab-models"
        self.put("VAST-AI__UniRig/skeleton/x/model.ckpt", 700, root=old)
        self.assertEqual(comfy.geo3d_root(), str(old))                                  # the old store, until migrated
        self.put("diffusion_models/qwen_image_2512_fp8_e4m3fn.safetensors", 1000)
        code, out, err = self.run_comfy("models", "--inventory")
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"(?m)^  unirig +blocked +1/2 files")                    # found outside ComfyUI's folders
        (self.models / "geo3d").mkdir()
        self.assertEqual(comfy.geo3d_root(), str(self.models / "geo3d"))
        os.environ["FILM_GEO3D_MODELS"] = str(self.tmp / "elsewhere")
        self.assertEqual(comfy.geo3d_root(), str(self.tmp / "elsewhere"))
        for bad in ("{not json", json.dumps({"sets": {}, "models": [{"set": "x", "dir": "..", "folder": ".",
                                                                      "file": "f"}]}),
                    json.dumps({"sets": {"x": {"status": "installed"}}, "models": []})):
            Path(comfy.GEO3D_LOCK).write_text(bad, encoding="utf-8")
            code, out, err = self.run_comfy("models", "--inventory")
            self.assertEqual(code, 0, err)                                              # a warning, the rest prints
            self.assertIn("geo3d lock", err)
            self.assertNotIn("geo3d weights", out)
        with mock.patch.object(comfy, "GEO3D_LOCK", str(self.tmp / "none.json")):
            self.assertIsNone(comfy.load_geo3d_lock())

    def test_the_shipped_geo3d_lock_is_valid_and_names_opt_350m(self):
        g = comfy.load_geo3d_lock()
        self.assertIsNotNone(g)
        self.assertEqual({n: i["status"] for n, i in g["sets"].items()},
                         {"hunyuan3d-part": "blocked", "unirig": "blocked", "hunyuan3d-omni": "official_only",
                          "dinov2-large": "official_only"})
        opt = [m for m in g["models"] if m["dir"] == "facebook__opt-350m"]             # #172
        self.assertEqual([(m["set"], m["file"], m["size"], m["optional"]) for m in opt],
                         [("unirig", "config.json", 644, True)])
        self.assertRegex(opt[0]["sha256"], r"^[0-9a-f]{64}$")

    def test_suggest_clean_never_deletes_and_never_lists_lab_files(self):
        lab = self.put("diffusion_models/qwen_image_2512_fp8_e4m3fn.safetensors", 1000)
        lab_lock_only = self.put("checkpoints/hunyuan_3d_v2.1.safetensors", 800)
        unused = self.put("diffusion_models/wan2.2_animate_14B_bf16.safetensors", 5000)
        dup = self.put("unet/qwen_image_2512_fp8_e4m3fn.safetensors", 1000)              # same name + size
        part = self.put("diffusion_models/qwen_image_edit_2511_fp8mixed.safetensors_.part", 400)   # the \r bug
        bad = self.put("loras/x.safetensors.bad", 30)
        before = {p: p.stat().st_size for p in self.tmp.rglob("*") if p.is_file()}
        code, out, err = self.run_comfy("models", "--suggest-clean")
        self.assertEqual(code, 0, err)
        self.assertEqual({p: p.stat().st_size for p in self.tmp.rglob("*") if p.is_file()}, before, "never deletes")
        cands = out.split("clean-up candidates", 1)[1]
        self.assertIn(f"{unused}  -- no lab workflow or lock set uses it", cands)
        self.assertRegex(cands, re.escape(str(dup)) + r"  -- duplicate \(same name and size\) of .*" +
                         re.escape(str(lab)))
        self.assertIn(f"{part}  -- a download that did not finish", cands)
        self.assertIn("the name ends in '_': a \\r from a shell pipe?", cands)
        self.assertIn(f"{bad}  -- a download that did not finish", cands)
        self.assertNotIn(f"{lab}  --", cands)
        self.assertNotIn(str(lab_lock_only), cands)
        self.assertIn("total 0.0 GB in 4 file(s)", cands)
        self.assertNotIn("families:", out)                                  # --inventory not asked
        code, out, _ = self.run_comfy("models", "--inventory", "--suggest-clean")
        self.assertEqual(code, 0)
        self.assertIn("families:", out)
        self.assertIn("clean-up candidates", out)

    def test_duplicate_keeps_the_copy_the_lock_loads(self):
        lab = self.put("checkpoints/hunyuan_3d_v2.1.safetensors", 800)
        stray = self.put("3d/hunyuan_3d_v2.1.safetensors", 800)              # sorts before checkpoints/
        unet = self.put("diffusion_models/qwen_image_2512_fp8_e4m3fn.safetensors", 1000)
        alias = self.put("aaa/qwen_image_2512_fp8_e4m3fn.safetensors", 1000)
        code, out, err = self.run_comfy("models", "--suggest-clean")
        self.assertEqual(code, 0, err)
        cands = out.split("clean-up candidates", 1)[1]
        self.assertRegex(cands, re.escape(str(stray)) + r"  -- duplicate \(same name and size\) of " + re.escape(str(lab)))
        self.assertRegex(cands, re.escape(str(alias)) + r"  -- duplicate .* of " + re.escape(str(unet)))
        self.assertNotIn(f"{lab}  --", cands)
        self.assertNotIn(f"{unet}  --", cands)

    def test_flag_combinations(self):
        for argv, want in ((["--inventory", "--fetch", "x"], "one at a time"),
                           (["--inventory", "--set", "qwen-image"], "do not take them"),
                           (["--yes"], "--yes goes with --fetch")):
            code, _, err = self.run_comfy("models", *argv)
            self.assertEqual(code, 2, argv)
            self.assertIn(want, err)


class TestFetch(ModelsCase):
    DATA = os.urandom(3000) + b"tail"

    def setUp(self):
        super().setUp()
        self.e = self.entry("qwen_image_edit_2511_fp8mixed.safetensors", self.DATA)
        self.lockp = self.lock([self.e], {"edit-set": {"license": "Apache-2.0 (test)", "note": "n"}})
        self.dest = self.models / "diffusion_models" / self.e["file"]
        self.key = ("Org/Repo", self.e["hf"]["path"])
        self.f = self.hf({self.key: self.DATA})
        comfy_chunk = mock.patch.object(comfy, "FETCH_PROGRESS", 0)
        comfy_chunk.start()
        self.addCleanup(comfy_chunk.stop)

    def fetch(self, *extra, set_="edit-set", lock=None):
        return self.run_comfy("models", "--fetch", set_, "--lock", lock or self.lockp, *extra)

    def test_plan_only_without_yes(self):
        code, out, err = self.fetch()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.f.calls, [], "the plan contacts nothing")
        self.assertFalse(self.dest.exists())
        self.assertFalse(Path(str(self.dest) + ".part").exists())
        self.assertIn("licence: Apache-2.0 (test)", out)
        self.assertRegex(out, r"fetch +diffusion_models/qwen_image_edit_2511_fp8mixed\.safetensors +0\.00 GB  "
                              r"hf Org/Repo@main:split_files/diffusion_models/qwen_image_edit_2511_fp8mixed\.safetensors"
                              r" · sha256 = the HF LFS oid")
        self.assertRegex(out, r"to download: 1 file\(s\), 0\.00 GB · .* free [0-9.]+ GB \(after: ")
        self.assertIn("plan only: nothing downloaded. Ask the owner first", out)
        self.assertIn("models --fetch edit-set --yes", out)

    def test_yes_downloads_checks_sha_and_renames(self):
        code, out, err = self.fetch("--yes")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.dest.read_bytes(), self.DATA)
        self.assertFalse(Path(str(self.dest) + ".part").exists())
        self.assertIn(f"sha256 {hashlib.sha256(self.DATA).hexdigest()[:16]}", out)
        self.assertIn("1/1 downloaded", out)
        self.assertTrue(any(c.startswith("/api/models/Org/Repo/tree/main/split_files/diffusion_models")
                            for c in self.f.calls))
        self.assertTrue(any(c.startswith("/cdn/Org/Repo/resolve/main/") for c in self.f.calls), "redirect followed")
        code, out, _ = self.fetch("--yes")                                 # second time: present, nothing fetched
        self.assertEqual(code, 0)
        self.assertIn("nothing to download", out)

    def test_tree_listing_pages_are_followed(self):
        folder = self.e["hf"]["path"].rsplit("/", 1)[0]
        for i in range(3):                                                  # listed before the lock's file
            self.f.files[("Org/Repo", f"{folder}/a{i}.safetensors")] = b"x"
        self.f.files = dict(sorted(self.f.files.items(), key=lambda kv: kv[0][1]))
        self.f.page = 2
        code, out, err = self.fetch("--yes")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.dest.read_bytes(), self.DATA)
        self.assertEqual(sum(1 for c in self.f.calls if c.startswith("/api/models/")), 2, "two pages")
        self.assertEqual(comfy.hf_next_page('<http://evil.example/x?cursor=2>; rel="next"', self.f.url + "/api/x"),
                         None, "a next page on another host is never followed")

    def test_resume_with_range(self):
        part = Path(str(self.dest) + ".part")
        part.parent.mkdir(parents=True)
        part.write_bytes(self.DATA[:1000])
        code, out, err = self.fetch()
        self.assertIn("resume at 0.00 GB", out)
        code, out, err = self.fetch("--yes")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.f.ranges, ["bytes=1000-"])
        self.assertEqual(self.dest.read_bytes(), self.DATA)
        self.assertIn("resuming", out)

    def test_server_ignoring_range_restarts(self):
        part = Path(str(self.dest) + ".part")
        part.parent.mkdir(parents=True)
        part.write_bytes(b"x" * 1000)                                      # garbage: must not stay in the file
        self.f.ignore_range = True
        code, out, err = self.fetch("--yes")
        self.assertEqual(code, 0, err)
        self.assertIn("ignored the Range request", out)
        self.assertEqual(self.dest.read_bytes(), self.DATA)

    def test_hash_mismatch_keeps_bad_and_makes_no_file(self):
        self.f.serve[self.key] = bytes(len(self.DATA))                      # right size, wrong bytes
        code, out, err = self.fetch("--yes")
        self.assertEqual(code, 1, out + err)
        self.assertFalse(self.dest.exists())
        self.assertTrue(Path(str(self.dest) + ".bad").exists())
        self.assertIn("sha256", err)
        self.assertIn("not used", err)

    def test_lock_pin_must_match_hf(self):
        lockp = self.lock([dict(self.e, sha256="0" * 64)])
        code, _, err = self.fetch("--yes", lock=lockp)
        self.assertEqual(code, 2, err)
        self.assertIn("the lock pins sha256 0000000000000000..., Hugging Face has", err)
        self.assertFalse(any("/resolve/" in c for c in self.f.calls), "nothing downloaded")
        lockp = self.lock([dict(self.e, size=len(self.DATA) + 1)])
        code, _, err = self.fetch("--yes", lock=lockp)
        self.assertEqual(code, 2, err)
        self.assertIn("Hugging Face has 3004 bytes, the lock 3005", err)
        self.assertFalse(self.dest.exists())

    def test_missing_on_hf_downloads_nothing(self):
        lockp = self.lock([self.e, self.entry("other.safetensors", b"abc", path="nowhere/other.safetensors")])
        code, _, err = self.fetch("--yes", lock=lockp)
        self.assertEqual(code, 1, err)
        self.assertIn("is not in the listing of Org/Repo@main", err)
        self.assertFalse(any("/resolve/" in c for c in self.f.calls))
        self.assertFalse(self.dest.exists())

    def test_never_overwrites(self):
        self.put(f"diffusion_models/{self.e['file']}", b"another file")
        code, out, err = self.fetch("--yes")
        self.assertEqual(code, 2, out + err)
        self.assertIn("never overwritten", out)
        self.assertEqual(self.dest.read_bytes(), b"another file")
        self.assertEqual(self.f.calls, [])
        with self.assertRaises(FileExistsError):
            comfy.download_verified(self.f.url + "/x", str(self.dest), 3, "0" * 64)

    def test_names_with_control_chars_are_refused(self):
        bad = self.lock([dict(self.e, file=self.e["file"] + "\r")])
        code, _, err = self.fetch(lock=bad)
        self.assertEqual(code, 2)
        self.assertIn("control character(s) '\\r'", err)
        for field, value in (("folder", "diffusion_models\n"), ("folder", "../up"), ("file", "a/b.safetensors"),
                             ("file", " x.safetensors")):
            code, _, err = self.fetch(lock=self.lock([dict(self.e, **{field: value})]))
            self.assertEqual(code, 2, (field, value))
        code, _, err = self.fetch(lock=self.lock([dict(self.e, hf=dict(self.e["hf"], path="x/../y.safetensors"))]))
        self.assertEqual(code, 2)
        code, _, err = self.fetch(lock=self.lock([dict(self.e, hf=dict(self.e["hf"], path="x/other.safetensors"))]))
        self.assertEqual(code, 2)
        self.assertIn("must end in the file name", err)
        code, out, err = self.fetch(set_="edit-set\r\n")                     # a CLI name from a pipe: stripped
        self.assertEqual(code, 0, err)
        self.assertIn("blanks/line ends around the name dropped", err)
        code, _, err = self.fetch(set_="edit\x07set")
        self.assertEqual(code, 2)
        self.assertIn("control character", err)
        self.assertEqual(self.f.calls, [])

    def test_agent_cannot_download_and_space_is_checked(self):
        os.environ["FILM_AGENT"] = "film-3d-artist"
        code, out, err = self.fetch("--yes")
        self.assertEqual(code, 2, err)
        self.assertIn("main session only", err)
        self.assertEqual(self.f.calls, [])
        code, out, err = self.fetch()                                       # the plan is fine for an agent
        self.assertEqual(code, 0, err)
        os.environ.pop("FILM_AGENT")
        full = mock.Mock(free=1024, total=2048, used=1024)
        with mock.patch.object(comfy.shutil, "disk_usage", return_value=full):
            code, _, err = self.fetch("--yes")
        self.assertEqual(code, 2)
        self.assertIn("not enough space", err)
        self.assertFalse(self.dest.exists())

    def test_set_without_source_or_unknown(self):
        code, _, err = self.run_comfy("models", "--fetch", "minimax-h3")    # the real lock: no HF source pinned
        self.assertEqual(code, 2, err)
        self.assertIn("cannot be fetched safely", err)
        code, _, err = self.run_comfy("models", "--fetch", "nope")
        self.assertEqual(code, 2)
        self.assertIn("the lock has ", err)


class TestRealLock(ModelsCase):
    def test_new_sets(self):
        lock = comfy.load_lock()
        by = {m["file"]: m for m in lock["models"]}
        want = {"qwen_image_edit_2511_fp8mixed.safetensors": ("qwen-image-edit-2511", "diffusion_models", 20533762817,
                                                              "Comfy-Org/Qwen-Image-Edit_ComfyUI"),
                "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors": ("qwen-image-edit-2511", "loras",
                                                                                849608296, "lightx2v/Qwen-Image-Edit-2511-Lightning"),
                "Qwen-Image-Edit-2511-Lightning-8steps-V1.0-bf16.safetensors": ("qwen-image-edit-2511", "loras",
                                                                                849608296, "lightx2v/Qwen-Image-Edit-2511-Lightning"),
                "hunyuan_3d_v2.1.safetensors": ("hunyuan3d-2.1", "checkpoints", 7365943290,
                                                "Comfy-Org/hunyuan3D_2.1_repackaged")}
        for f, (s, folder, size, repo) in want.items():
            m = by[f]
            self.assertEqual((m["set"], m["folder"], m["size"], m["hf"]["repo"]), (s, folder, size, repo), f)
            self.assertTrue(m["hf"]["path"].endswith(f))
            self.assertIsNone(m["sha256"])                                  # unknown: never hashed on C:
            self.assertTrue(m["license"])
        self.assertIn("không áp dụng EU/UK/Hàn Quốc", by["hunyuan_3d_v2.1.safetensors"]["license"])
        self.assertIn("Tencent Hunyuan", lock["sets"]["hunyuan3d-2.1"]["license"])

    def test_real_lock_plan_lists_the_edit_set(self):
        roomy = mock.Mock(free=500 * 10**9, total=1000 * 10**9, used=500 * 10**9)
        with mock.patch.object(comfy.shutil, "disk_usage", return_value=roomy):
            code, out, err = self.run_comfy("models", "--fetch", "qwen-image-edit-2511")
        self.assertEqual(code, 0, err)
        self.assertIn("also uses set qwen-image: 0/4 present", out)
        self.assertIn("to download: 3 file(s), 22.23 GB", out)
        self.assertIn("plan only: nothing downloaded", out)

    def test_geometry_and_trellis2_sets(self):
        # issues #96/#101: sizes from the files installed on the owner's PC (2026-11-27), sha256 never hashed on C:
        lock = comfy.load_lock()
        by = {m["file"]: m for m in lock["models"]}
        want = {"moge_3_vitl_fp16.safetensors": ("geometry", "geometry_estimation", 740652334, "Comfy-Org/MoGe"),
                "depth_anything_3_mono_large.safetensors": ("geometry", "geometry_estimation", 1336748056,
                                                            "Comfy-Org/Depth-Anything-3"),
                "trellis_2_int8_convrot.safetensors": ("trellis2", "diffusion_models", 5253048192, "Comfy-Org/TRELLIS.2"),
                "trellis_2_shape_vae_bf16.safetensors": ("trellis2", "vae", 1095844024, "Comfy-Org/TRELLIS.2"),
                "trellis_2_texture_vae_bf16.safetensors": ("trellis2", "vae", 948461364, "Comfy-Org/TRELLIS.2"),
                "dino_v3_vit_l.safetensors": ("trellis2", "clip_vision", 1212559776, "Comfy-Org/TRELLIS.2")}
        for f, (s, folder, size, repo) in want.items():
            m = by[f]
            self.assertEqual((m["set"], m["folder"], m["size"], m["hf"]["repo"]), (s, folder, size, repo), f)
            self.assertIsNone(m["sha256"])
            self.assertTrue(m["workflows"])
        self.assertIn("MIT", lock["sets"]["trellis2"]["license"])
        self.assertIn("MoGe", lock["sets"]["geometry"]["license"])
        for fam, name in (("MoGe", "moge_3_vitl_fp16.safetensors"), ("Depth-Anything-3",
                                                                    "depth_anything_3_mono_large.safetensors"),
                          ("TRELLIS.2", "trellis_2_int8_convrot.safetensors"), ("TRELLIS.2", "dino_v3_vit_l.safetensors")):
            self.assertEqual(comfy.model_family(name), fam, name)
        self.assertNotEqual(comfy.model_family("dinov2_vitl14.safetensors"), "TRELLIS.2")

    def test_fetch_geometry_and_trellis2_are_plan_only(self):
        roomy = mock.Mock(free=500 * 10**9, total=1000 * 10**9, used=500 * 10**9)
        with mock.patch.object(comfy.shutil, "disk_usage", return_value=roomy):
            code, out, err = self.run_comfy("models", "--fetch", "geometry")
            self.assertEqual(code, 0, err)
            self.assertIn("to download: 2 file(s), 2.08 GB", out)
            self.assertIn("plan only: nothing downloaded", out)
            self.put("geometry_estimation/moge_3_vitl_fp16.safetensors", 740652334)   # installed: not fetched
            code, out, err = self.run_comfy("models", "--fetch", "geometry")
            self.assertIn("present  geometry_estimation/moge_3_vitl_fp16.safetensors", out)
            self.assertIn("to download: 1 file(s), 1.34 GB", out)
            code, out, err = self.run_comfy("models", "--fetch", "trellis2")
        self.assertEqual(code, 0, err)
        self.assertIn("to download: 4 file(s), 8.51 GB", out)
        self.assertIn("plan only: nothing downloaded", out)
        self.assertFalse((self.models / "diffusion_models" / "trellis_2_int8_convrot.safetensors.part").exists())


if __name__ == "__main__":
    unittest.main()


class TestGeo3dSets(ModelsCase):
    """#235: `models --set/--fetch` know the sets of tools/geo3d/geo3d.lock.json: check and plan, never a download."""

    def setUp(self):
        super().setUp()
        lock = {"sets": {"unirig": {"license": "MIT (test)", "status": "blocked", "decision": "watch",
                                    "reason": "needs spconv (sm_120)", "requires": ["dinov2-large"]},
                         "dinov2-large": {"license": "Apache-2.0", "status": "official_only", "decision": "planned"}},
                "models": [
                    {"set": "unirig", "dir": "VAST-AI__UniRig", "folder": "skeleton/x", "file": "model.ckpt", "size": 700,
                     "hf": {"repo": "VAST-AI/UniRig", "path": "skeleton/x/model.ckpt", "revision": "main"}},
                    {"set": "unirig", "dir": "VAST-AI__UniRig", "folder": "skin", "file": "skin.ckpt", "size": 300,
                     "hf": {"repo": "VAST-AI/UniRig", "path": "skin/skin.ckpt"}},
                    {"set": "unirig", "dir": "facebook__opt-350m", "folder": ".", "file": "config.json", "size": 644,
                     "optional": True},
                    {"set": "dinov2-large", "dir": "facebook__dinov2-large", "folder": ".", "file": "model.safetensors",
                     "size": 900, "hf": {"repo": "facebook/dinov2-large", "path": "model.safetensors"}}]}
        p = self.tmp / "geo3d.lock.json"
        p.write_text(json.dumps(lock), encoding="utf-8")
        patch = mock.patch.object(comfy, "GEO3D_LOCK", str(p))
        patch.start()
        self.addCleanup(patch.stop)
        self.calls = []                                         # any network call of the command fails the test
        for name in ("hf_open", "hf_file_info", "download_verified"):
            pt = mock.patch.object(comfy, name, side_effect=lambda *a, _n=name, **k: self.calls.append(_n))
            pt.start()
            self.addCleanup(pt.stop)

    def test_set_lists_the_geo3d_files(self):
        self.put("geo3d/VAST-AI__UniRig/skeleton/x/model.ckpt", 700)
        self.put("geo3d/VAST-AI__UniRig/skin/skin.ckpt", 299)                      # wrong size
        code, out, err = self.run_comfy("models", "--set", "unirig")
        self.assertEqual(code, 1, err)
        self.assertIn(f"geo3d set unirig (tools/geo3d/geo3d.lock.json) -> {self.models / 'geo3d'}", out)
        self.assertIn("registry: status blocked · decision watch", out)
        self.assertIn("needs spconv (sm_120)", out)
        self.assertRegex(out, r"(?m)^ok  unirig +VAST-AI__UniRig/skeleton/x/model\.ckpt .* ok$")
        self.assertRegex(out, r"(?m)^BAD unirig +VAST-AI__UniRig/skin/skin\.ckpt .* size 299 != 300$")
        self.assertRegex(out, r"(?m)^ok  unirig +facebook__opt-350m/config\.json .*optional\)$")
        self.assertIn("2/3 ok", out)
        self.put("geo3d/facebook__dinov2-large/model.safetensors", 900)
        code, out, err = self.run_comfy("models", "--set", "dinov2-large")
        self.assertEqual(code, 0, err)
        self.assertIn("1/1 ok", out)
        code, out, err = self.run_comfy("models", "--set", "nope")
        self.assertEqual(code, 2)
        self.assertIn("tools/geo3d/geo3d.lock.json has dinov2-large, unirig", err)

    def test_fetch_prints_the_plan_and_never_downloads(self):
        self.put("geo3d/VAST-AI__UniRig/skeleton/x/model.ckpt", 700)
        code, out, err = self.run_comfy("models", "--fetch", "unirig")
        self.assertEqual(code, 0, err)
        self.assertIn("licence: MIT (test)", out)
        self.assertIn("also uses geo3d set dinov2-large: 0/1 present", out)
        self.assertRegex(out, r"(?m)^  present +VAST-AI__UniRig/skeleton/x/model\.ckpt")
        self.assertRegex(out, r"(?m)^  fetch +VAST-AI__UniRig/skin/skin\.ckpt .* hf VAST-AI/UniRig@main:skin/skin\.ckpt")
        self.assertRegex(out, r"(?m)^  MISSING +facebook__opt-350m/config\.json .* no source in the lock \(optional\)$")
        self.assertIn("to download: 1 file(s), 0.00 GB", out)
        self.assertIn("plan only: nothing downloaded, nothing contacted", out)
        self.assertIn("is blocked/watch in the registry", err)
        self.assertEqual(self.calls, [])
        before = sorted(str(p) for p in self.models.rglob("*"))
        code, out, err = self.run_comfy("models", "--fetch", "unirig", "--yes")
        self.assertEqual(code, 2)
        self.assertIn("never downloads geo3d weights", err)
        self.assertIn("nothing downloaded", err)
        self.assertEqual(self.calls, [])
        self.assertEqual(sorted(str(p) for p in self.models.rglob("*")), before)   # no .part, no folder
        code, out, err = self.run_comfy("models", "--fetch", "nope")
        self.assertEqual(code, 2)
        self.assertIn("geo3d.lock.json has dinov2-large, unirig (plan only)", err)

    def test_a_comfy_set_still_fetches_through_the_comfy_lock(self):
        code, out, err = self.run_comfy("models", "--fetch", "geometry")
        self.assertEqual(code, 0, err)
        self.assertIn("set geometry ->", out)
        self.assertNotIn("geo3d set", out)

    def test_the_real_geo3d_lock_plans_every_set(self):
        real = os.path.join(os.path.dirname(comfy.HERE), "geo3d", "geo3d.lock.json")
        with mock.patch.object(comfy, "GEO3D_LOCK", real):
            glock = comfy.load_geo3d_lock()
            self.assertTrue(glock and glock["sets"])
            for name in glock["sets"]:
                code, out, err = self.run_comfy("models", "--fetch", name)
                self.assertEqual(code, 0, (name, err))
                self.assertIn("plan only: nothing downloaded, nothing contacted", out)
        self.assertEqual(self.calls, [])


class TestRegistry(ModelsCase):
    """#226 (+ #134): verification status per set / tool, and the candidates the lab did not install."""

    def lock_with(self, **extra):
        lock = {"comfyui": LOCK["comfyui"], "custom_nodes": [],
                "models": [self.entry("a.safetensors", b"x" * 10)], "sets": {"edit-set": {"license": "test"}}}
        for k, v in extra.items():
            if k == "set":
                lock["sets"]["edit-set"].update(v)
            else:
                lock[k] = v
        self.n_locks = getattr(self, "n_locks", 0) + 1
        p = self.tmp / f"reg{self.n_locks}.json"
        p.write_text(json.dumps(lock), encoding="utf-8")
        return str(p)

    def refused(self, path, text):
        code, _, err = self.run_comfy("models", "--lock", path)
        self.assertEqual(code, 2, err)
        self.assertIn(text, err)

    def test_registry_fields_are_checked(self):
        ok = {"status": "verified_local", "decision": "default", "commercial": "conditional", "verified": "2026-12-01",
              "license_code": "MIT", "license_weights": None, "sources": ["https://example.org/x"], "evidence": "r.md"}
        self.assertIsNone(comfy.registry_problem(ok))
        self.assertIsNone(comfy.registry_problem({}))                              # every field is optional
        self.assertIsNone(comfy.registry_problem({"status": None, "decision": "watch"}))
        for bad, text in (({"status": "installed"}, "status 'installed': one of verified_local | official_only | "
                                                    "community_only | research_only | blocked"),
                          ({"decision": "maybe"}, "decision 'maybe'"), ({"commercial": True}, "commercial True"),
                          ({"verified": "2026-13-01"}, "a date YYYY-MM-DD"), ({"verified": "yesterday"}, "a date"),
                          ({"sources": ["http://x"]}, "https URLs"), ({"sources": "https://x"}, "https URLs"),
                          ({"license_code": ""}, "license_code must be"), ({"status": "blocked"}, "needs a reason"),
                          ({"decision": "rejected"}, "decision rejected needs a reason"),
                          ({"decision": "removed", "reason": " "}, "reason must be")):
            with self.subTest(bad=bad):
                self.assertIn(text, comfy.registry_problem(bad))
                self.refused(self.lock_with(set=bad), "sets.edit-set: ")
        self.assertIsNone(comfy.registry_problem({"status": "blocked", "reason": "no sm_120 kernel"}))

    def test_candidates_are_checked_and_can_never_be_fetched(self):
        cand = {"name": "sam-x", "title": "SAM X", "status": "research_only", "decision": "planned", "installed": False}
        p = self.lock_with(candidates=[cand])
        code, out, err = self.run_comfy("models", "--lock", p)
        self.assertIn(code, (0, 1), err)                                           # the lock loads
        for bad, text in (([dict(cand, installed=True)], "installed must be false"),
                          ([{k: v for k, v in cand.items() if k != "installed"}], "installed must be false"),
                          ([dict(cand, hf={"repo": "a/b", "path": "f"})], "hf belong to a lock set"),
                          ([dict(cand, file="x.safetensors", size=3)], "file, size belong to a lock set"),
                          ([dict(cand, name="edit-set")], "already a set, a tool or a candidate"),
                          ([cand, dict(cand)], "already a set, a tool or a candidate"),
                          ([dict(cand, name="bad name")], "candidates[0].name"),
                          ([dict(cand, status="blocked")], "status blocked needs a reason"),
                          ({"sam-x": cand}, "'candidates' must be a list"), (["sam-x"], "must be an object")):
            with self.subTest(text=text):
                self.refused(self.lock_with(candidates=bad), text)
        self.hf({})
        for yes in ((), ("--yes",)):
            code, out, err = self.run_comfy("models", "--lock", p, "--fetch", "sam-x", *yes)
            self.assertEqual(code, 2, err)
            self.assertIn("a registry candidate (status research_only, decision planned), not installed", err)
            self.assertIn("nothing to download", err)
        self.assertEqual(list(self.models.rglob("*")) if self.models.exists() else [], [])

    def test_the_shipped_registry(self):
        """Every set and tool of the real lock is classified; the rejected ones say why; nothing here is fetchable."""
        lock = comfy.load_lock()
        sets = {m["set"] for m in lock["models"]}
        self.assertEqual(sets, set(lock["sets"]), "every set has a registry entry")
        for name, info in lock["sets"].items():
            self.assertEqual(info["status"], "verified_local", name)
            self.assertIn(info["commercial"], comfy.REG_COMMERCIAL, name)
            self.assertTrue(info["evidence"], name)
        self.assertEqual((lock["sets"]["pixal3d"]["decision"], lock["sets"]["trellis2"]["decision"]),
                         ("default", "fallback"))
        tools = {t["name"]: t for t in lock["tools"]}
        self.assertEqual((tools["autoremesher"]["decision"], tools["quadwild-bimdf"]["decision"],
                          tools["ftetwild"]["status"]), ("default", "rejected", "official_only"))
        cands = {c["name"]: c for c in lock["candidates"]}
        for name in ("sam-3.1", "marigold-iid"):                                   # #134: registered, never fetched
            self.assertEqual((cands[name]["decision"], cands[name]["installed"], cands[name]["verified"]),
                             ("planned", False, None), name)
            self.assertNotIn(name, sets)
        for name in ("hunyuan3d-2.1-paint", "sampart3d", "tripo-commercial", "safe-hair"):
            self.assertEqual((cands[name]["status"], cands[name]["decision"]), ("blocked", "rejected"), name)
        for name in ("im2haircut", "neural-haircut", "difflocks", "gaussian-haircut", "partfield"):
            self.assertEqual((cands[name]["status"], cands[name]["commercial"], cands[name]["decision"]),
                             ("research_only", "no", "rejected"), name)
        self.assertIsNone(cands["rife"]["status"])                                 # not classified yet
        for c in lock["candidates"]:
            self.assertTrue(c["reason"], c["name"])
            self.assertTrue(c["evidence"], c["name"])
        unchecked = [c["name"] for c in lock["candidates"] if c["verified"] is None]
        self.assertIn("partfield", unchecked, "third-party claims stay marked as not checked by the lab")

    def test_inventory_prints_the_registry(self):
        self.put("diffusion_models/qwen_image_2512_fp8_e4m3fn.safetensors", 1000)
        code, out, err = self.run_comfy("models", "--inventory")
        self.assertEqual(code, 0, err)
        self.assertIn("registry (kind, name, status, decision, commercial, verified, reason", out)
        self.assertRegex(out, r"(?m)^  set +pixal3d +verified_local +default +conditional +2026-12-01$")
        self.assertRegex(out, r"(?m)^  tool +quadwild-bimdf +verified_local +rejected +conditional +2026-12-01  .*#211")
        self.assertRegex(out, r"(?m)^  geo3d +unirig +blocked +watch +unknown +2026-12-01  .*spconv")
        self.assertRegex(out, r"(?m)^  candidate +sam-3\.1 +research_only +planned +unknown +- +SAM License")
        self.assertRegex(out, r"(?m)^  candidate +rife +- +watch +unknown +- ")
        code, out, err = self.run_comfy("models", "--suggest-clean")               # the registry belongs to --inventory
        self.assertEqual(code, 0, err)
        self.assertNotIn("registry (", out)

    def test_models_md_lists_the_registry(self):
        """docs/MODELS.md "Registry model local" names every set, tool, geo3d set and candidate with its status."""
        text = (REPO / "docs" / "MODELS.md").read_text(encoding="utf-8")
        sec = text[text.index("## Registry model local"):text.index("## Blender (render 3D local)")]
        lock, glock = comfy.load_lock(), comfy.load_geo3d_lock()
        for kind, name, info in comfy.registry_rows(lock, glock):
            row = next((l for l in sec.splitlines() if l.startswith(f"| `{name}` |")
                        and f"| {info.get('status') or 'chưa xếp'} | {info.get('decision') or '–'} |" in l), None)
            self.assertIsNotNone(row, f"{kind} {name}: no row with its status and decision in docs/MODELS.md")
            self.assertIn(f"| {info.get('verified') or 'chưa kiểm'} |", row, name)
