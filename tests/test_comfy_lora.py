"""comfy.py run qwen-edit --lora FILE[:S] (issue #97): extra LoRAs chained after the speed LoRA, checked against the
lock (set qwen-edit-loras), recorded in the sidecar and the ledger note. Fake ComfyUI of test_comfy.py only."""
import json, os, unittest
from pathlib import Path

import test_comfy as tc
from test_comfy_edit import EditCase, EDIT, LORA4

comfy, ark = tc.comfy, tc.ark
ANGLES = "qwen-image-edit-2511-multiple-angles-lora.safetensors"


class TestLoraGraph(EditCase):
    def test_chain_after_lightning_and_after_cfgnorm(self):
        g, meta = self.graph(turbo=True, lora=LORA4, loras=[(ANGLES, 0.8), ("b.safetensors", -0.5)])
        self.assertEqual((comfy.dangling(g), comfy.disallowed(g)), ([], []))
        self.assertEqual(g["7"], {"class_type": "LoraLoaderModelOnly",
                                  "inputs": {"model": ["6", 0], "lora_name": ANGLES, "strength_model": 0.8}})
        self.assertEqual(g["8"]["inputs"]["model"], ["7", 0])
        self.assertEqual(g["8"]["inputs"]["strength_model"], -0.5)
        self.assertEqual(g["41"]["inputs"]["model"], ["8", 0], "the sampler reads the last LoRA")
        g2, _ = self.graph(loras=[(ANGLES, 1.0)])                     # no --lightning: after CFGNorm
        self.assertNotIn("6", g2)
        self.assertEqual(g2["7"]["inputs"]["model"], ["5", 0])
        self.assertEqual(g2["41"]["inputs"]["model"], ["7", 0])
        g3, _ = self.graph()
        self.assertNotIn("7", g3)
        self.assertEqual(g3["41"]["inputs"]["model"], ["5", 0])
        self.assertLessEqual(comfy.graph_classes(g), comfy.ALLOWED_NODES)
        self.assertEqual(meta["extra_loras"]["max"], 3)

    def test_lock_entry_and_set(self):
        lock = comfy.load_lock()
        e = next(m for m in lock["models"] if m["file"] == ANGLES)
        self.assertEqual((e["set"], e["folder"], e["optional"], e["workflows"], e["size"]),
                         ("qwen-edit-loras", "loras", "--lora", [EDIT], 295140688))
        self.assertRegex(e["sha256"], r"^[0-9a-f]{64}$")
        self.assertIn("Apache-2.0", lock["sets"]["qwen-edit-loras"]["license"])
        names = [m["file"] for m in lock["models"]]
        self.assertEqual(names.index(ANGLES), max(i for i, m in enumerate(lock["models"])
                                                   if m["set"] == "qwen-image-edit-2511") + 1,
                         "right after the qwen-image-edit-2511 entries")

    def test_lora_arg(self):
        self.assertEqual(comfy.lora_arg(ANGLES), (ANGLES, 1.0))
        self.assertEqual(comfy.lora_arg(ANGLES + ":0.7"), (ANGLES, 0.7))
        self.assertEqual(comfy.lora_arg("x.safetensors:-1.5"), ("x.safetensors", -1.5))


class TestLoraRun(EditCase):
    def test_dry_run_and_refusals(self):
        f = self.server()
        code, out, err = self.run_edit("--dry-run", "--lightning", "4", "--lora", ANGLES + ":0.8")
        self.assertEqual(code, 0, err)
        self.assertIn(f"extra LoRA {ANGLES} strength 0.8", out)
        self.assertIn("· 18 nodes ·", out, "the Lightning LoRA and the extra LoRA on top of the 16 base nodes")
        self.assertIn(ANGLES, out.split("models: ", 1)[1])
        for extra, want in ((["--lora", "unknown.safetensors"], "add it to comfy.lock.json"),
                            (["--lora", ANGLES + ":0"], "not 0"), (["--lora", ANGLES + ":3"], "-2..2"),
                            (["--lora", ANGLES, "--lora", ANGLES], "given twice"),
                            (["--lora", "../x.safetensors"], "'..' is not allowed"),
                            (["--lora", "a.safetensors"] * 4, "at most 3"),
                            (["--lora", LORA4], "add it to comfy.lock.json")):   # the speed LoRA is not a --lora
            with self.subTest(extra=extra):
                code, _, err = self.run_edit(*extra)
                self.assertEqual(code, 2, err)
                self.assertIn(want, err)
        code, _, err = self.run_still("--lora", ANGLES)
        self.assertEqual(code, 2)
        self.assertIn("--lora is qwen-edit only", err)
        code, _, err = self.run_clip(tc.I2V, "--lora", ANGLES)
        self.assertEqual(code, 2)
        self.assertIn("--lora is qwen-edit only", err)
        self.assertEqual(f.calls, [])
        self.assertFalse(os.path.exists(self.ledger))

    def test_happy_path_sidecar_and_ledger_note(self):
        f = self.server()
        code, out, err = self.run_edit("--lightning", "4", "--lora", ANGLES + ":0.75")
        self.assertEqual(code, 0, err)
        (prompt,) = f.prompts
        g = prompt["prompt"]
        self.assertEqual(g["7"]["inputs"]["lora_name"], ANGLES)
        self.assertEqual(g["41"]["inputs"]["model"], ["7", 0])
        last = self.rows()[-1]
        self.assertEqual(last["status"], "ok")
        self.assertIn(f"lora={ANGLES}:0.75", last["note"])
        self.assertEqual(ark.cost_units(last), 0.0)
        side = json.loads(Path(self.edited + ".json").read_text(encoding="utf-8"))
        self.assertEqual(side["loras"], [{"file": ANGLES, "strength": 0.75,
                                          "sha256": "42426ded4e25fd22879d9e198b857556445ef4ca56e8da3246d0345155bb6765"}])
        self.assertTrue(any(m["file"] == ANGLES for m in side["models"]))

    def test_server_without_the_lora_is_refused(self):
        f = self.server()
        f.models = {m for m in f.models if m != ANGLES}
        code, _, err = self.run_edit("--lightning", "4", "--lora", ANGLES)
        self.assertEqual(code, 2, err)
        self.assertIn(f"model {ANGLES} (LoraLoaderModelOnly.lora_name) is not in ComfyUI's loras/ list", err)
        self.assertEqual((f.prompts, f.uploads), ([], {}))
        self.assertFalse(os.path.exists(self.ledger))

    def test_fetch_plan_says_by_hand(self):
        code, out, err = self.run_comfy("models", "--fetch", "qwen-edit-loras")
        self.assertEqual(code, 2, out + err)
        self.assertIn("put it in", out)
        self.assertIn("by hand", out)


if __name__ == "__main__":
    unittest.main()
