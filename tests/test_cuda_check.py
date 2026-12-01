"""tools/cuda_check.py (#102, #152): every compiled .pyd/.so of a model env is read (PE/ELF imports, CUDA fat binary
kernels) in pure Python; the rules refuse an env that could run kernels without the GPU's arch. Synthetic binaries,
no GPU, no torch (FILM_GPU_ARCH=12.0)."""
import json, os, struct, subprocess, sys, time, unittest
from pathlib import Path
from unittest import mock

import helpers

cc = helpers.load("cuda_check.py", "film_cuda_check_test")


# ---------------------------------------------------------------------------------------------- synthetic binaries
def fatbin(entries):
    """entries [(kind 'sass'|'ptx', arch)] -> one CUDA fat binary (fatbinary.h layout)."""
    body = b""
    for kind, arch in entries:
        payload = b"\0" * 32
        h = bytearray(64)
        struct.pack_into("<HHIQ", h, 0, 2 if kind == "sass" else 1, 0x0101, 64, len(payload))
        struct.pack_into("<I", h, 28, arch)
        body += bytes(h) + payload
    return struct.pack("<IHHQ", 0xBA55ED50, 1, 16, len(body)) + body


def pe(imports=(), delay=(), fat=None, fat_section=".nv_fatb"):
    """A minimal PE32+ (x64) with an import table (and delay imports) in .rdata and an optional fat binary section."""
    rdata = bytearray(0x400)
    names_at = 0x200
    descs = []
    for i, dll in enumerate(imports):
        rva = 0x1000 + names_at
        rdata[names_at:names_at + len(dll) + 1] = dll.encode() + b"\0"
        names_at += len(dll) + 1
        descs.append(struct.pack("<IIIII", 0, 0, 0, rva, 0))
    imp = b"".join(descs) + b"\0" * 20
    rdata[0:len(imp)] = imp
    dl = []
    for dll in delay:
        rva = 0x1000 + names_at
        rdata[names_at:names_at + len(dll) + 1] = dll.encode() + b"\0"
        names_at += len(dll) + 1
        dl.append(struct.pack("<IIIIIIII", 1, rva, 0, 0, 0, 0, 0, 0))
    dimp = b"".join(dl) + b"\0" * 32
    rdata[0x100:0x100 + len(dimp)] = dimp
    secs = [(b".rdata", 0x1000, bytes(rdata))]
    if fat is not None:
        data = bytes(fat) + b"\0" * (-len(fat) % 0x200)
        secs.append((fat_section.encode()[:8], 0x2000, data))
    opt = bytearray(240)
    struct.pack_into("<H", opt, 0, 0x20B)
    struct.pack_into("<Q", opt, 24, 0x180000000)
    struct.pack_into("<I", opt, 108, 16)
    if imports:
        struct.pack_into("<II", opt, 112 + 8 * 1, 0x1000, len(imp))
    if delay:
        struct.pack_into("<II", opt, 112 + 8 * 13, 0x1100, len(dimp))
    coff = struct.pack("<HHIIIHH", 0x8664, len(secs), 0, 0, 0, 240, 0x2022)
    hdr = bytearray(0x40)
    hdr[0:2] = b"MZ"
    struct.pack_into("<I", hdr, 0x3C, 0x40)
    table = b""
    raw, off = b"", 0x400
    for name, va, data in secs:
        table += struct.pack("<8sIIIIIIHHI", name, len(data), va, len(data), off + len(raw), 0, 0, 0, 0, 0x40000040)
        raw += data
    head = bytes(hdr) + b"PE\0\0" + coff + bytes(opt) + table
    return head + b"\0" * (0x400 - len(head)) + raw


def elf(needed=(), fat=None):
    """A minimal 64-bit little-endian ELF shared object: .dynstr + .dynamic (DT_NEEDED) and an optional .nv_fatbin."""
    dynstr = b"\0"
    offs = []
    for n in needed:
        offs.append(len(dynstr))
        dynstr += n.encode() + b"\0"
    dynamic = b"".join(struct.pack("<qQ", 1, o) for o in offs) + struct.pack("<qQ", 0, 0)
    names = [b"", b".shstrtab", b".dynstr", b".dynamic"] + ([b".nv_fatbin"] if fat is not None else [])
    shstr, name_off = b"", []
    for n in names:
        name_off.append(len(shstr))
        shstr += n + b"\0"
    bodies = [b"", shstr, dynstr, dynamic] + ([bytes(fat)] if fat is not None else [])
    types = [0, 3, 3, 6] + ([1] if fat is not None else [])
    data, pos, offsets = b"", 64, []
    for b in bodies:
        offsets.append(pos + len(data))
        data += b + b"\0" * (-len(b) % 8)
    shoff = 64 + len(data)
    sh = b""
    for i, b in enumerate(bodies):
        link = 2 if types[i] == 6 else 0
        sh += struct.pack("<IIQQQQIIQQ", name_off[i], types[i], 0, 0, offsets[i], len(b), link, 0, 1, 0)
    eh = bytearray(64)
    eh[0:4] = b"\x7fELF"
    eh[4], eh[5], eh[6] = 2, 1, 1
    struct.pack_into("<HHIQQQIHHHHHH", eh, 16, 3, 62, 1, 0, 0, shoff, 0, 64, 0, 0, 64, len(bodies), 1)
    return bytes(eh) + data + sh


class Case(helpers.TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("FILM_GPU", "FILM_AGENT"))}
        env.update(FILM_GPU_ARCH="12.0", FILM_GPU_LOCK=str(self.tmp / "gpu" / "gpu.lock"))
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)

    def write(self, rel, data):
        p = self.tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data) if isinstance(data, bytes) else p.write_text(data, encoding="utf-8")
        return p

    def site(self, torch="2.12.1+cu130"):
        sp = self.tmp / "site"
        (sp / f"torch-{torch}.dist-info").mkdir(parents=True)
        return sp


class TestReaders(Case):
    def test_pe_imports_delay_imports_and_kernels(self):
        p = self.write("a.pyd", pe(["KERNEL32.dll", "c10_cuda.dll", "cudart64_12.dll"], delay=["nvrtc64_120_0.dll"],
                                   fat=fatbin([("sass", 86), ("sass", 120), ("ptx", 90)])))
        b = cc.read_binary(str(p))
        self.assertEqual(b["format"], "pe")
        self.assertEqual(b["cuda_imports"], ["c10_cuda.dll", "cudart64_12.dll", "nvrtc64_120_0.dll"])
        self.assertEqual(b["runtimes"], [12])
        self.assertEqual((b["sass"], b["ptx"], b["fatbin"]), ([86, 120], [90], ".nv_fatb"))

    def test_fatbin_outside_its_section_is_found_when_cuda_is_imported(self):
        p = self.write("b.pyd", pe(["cudart64_13.dll"], fat=fatbin([("sass", 120)]), fat_section=".rdata2"))
        b = cc.read_binary(str(p))
        self.assertEqual((b["sass"], b["fatbin"]), ([120], "file"))

    def test_elf_needed_and_fatbin(self):
        p = self.write("libx.so", elf(["libc.so.6", "libcudart.so.12"], fat=fatbin([("ptx", 80)])))
        b = cc.read_binary(str(p))
        self.assertEqual((b["format"], b["cuda_imports"], b["runtimes"], b["ptx"]),
                         ("elf", ["libcudart.so.12"], [12], [80]))

    def test_not_a_binary(self):
        p = self.write("c.pyd", b"hello")
        self.assertEqual(cc.read_binary(str(p))["error"], "not a PE/ELF file")

    def test_runtime_major_names(self):
        for name, major in (("cudart64_12.dll", 12), ("cudart64_110.dll", 11), ("cudart64_13.dll", 13),
                            ("nvrtc64_120_0.dll", 12), ("nvrtc64_130_0.alt.dll", 13), ("nvrtc64_112_0.dll", 11),
                            ("libcudart.so.12", 12), ("c10_cuda.dll", None)):
            self.assertEqual(cc.runtime_major(name), major, name)

    def test_runs_on_sm120(self):
        cap = (12, 0)
        self.assertEqual(cc.runs_on({"sass": [120], "ptx": []}, cap), (True, "sm_120"))
        self.assertEqual(cc.runs_on({"sass": [], "ptx": [120]}, cap), (True, "PTX compute_120"))
        ok, why = cc.runs_on({"sass": [86, 90], "ptx": [90]}, cap)       # the spconv-cu126 case (#102)
        self.assertFalse(ok)
        self.assertIn("compute_90", why)
        self.assertFalse(cc.runs_on({"sass": [121], "ptx": []}, cap)[0])  # a newer minor does not run on 12.0
        self.assertTrue(cc.runs_on({"sass": [86], "ptx": []}, (8, 9))[0])  # same major, lower minor runs

    def test_scan_reads_every_compiled_file_not_only_known_names(self):
        self.write("site/weird_pkg/_k.cp313-win_amd64.pyd", pe(["c10_cuda.dll"], fat=fatbin([("sass", 86)])))
        self.write("site/plain/_p.pyd", pe(["KERNEL32.dll"]))
        self.write("site/__pycache__/x.pyd", pe(["cudart64_12.dll"]))
        found, n, errors = cc.scan_binaries([str(self.tmp / "site")])
        self.assertEqual(n, 2)
        self.assertEqual([os.path.basename(b["file"]) for b in found], ["_k.cp313-win_amd64.pyd"])
        self.assertEqual(errors, [])


class TestRules(Case):
    def check(self, *extra, **kw):
        return cc.check(str(self.tmp / "site"), **kw)

    def test_unknown_extension_without_sm120_is_refused_r5(self):
        self.site()
        self.write("site/weird_pkg/_k.pyd", pe(["c10_cuda.dll"], fat=fatbin([("sass", 86), ("ptx", 86)])))
        rep = self.check()
        self.assertFalse(rep.ok)
        self.assertTrue(any(p.startswith("R5:") and "_k.pyd" in p for p in rep.problems), rep.problems)
        rep = self.check(allow_unknown=["weird_pkg"])
        self.assertTrue(rep.ok, rep.problems)

    def test_extension_with_sm120_passes(self):
        self.site()
        self.write("site/good/_g.pyd", pe(["c10_cuda.dll", "torch_cuda.dll"], fat=fatbin([("sass", 120)])))
        rep = self.check()
        self.assertTrue(rep.ok, rep.problems)
        self.assertEqual([b["why"] for b in rep.binaries], ["sm_120"])

    def test_cuda12_import_next_to_torch_cu130_is_r2(self):
        self.site()
        self.write("site/old/_o.pyd", pe(["cudart64_12.dll"]))
        rep = self.check()
        self.assertTrue(any(p.startswith("R2:") and "_o.pyd imports cudart64_12.dll" in p for p in rep.problems),
                        rep.problems)

    def test_named_extension_with_readable_sm120_kernels_is_not_r4(self):
        self.site()
        (self.tmp / "site" / "flash_attn-2.8.3.dist-info").mkdir()
        self.write("site/flash_attn/flash_attn_2_cuda.pyd", pe(["c10_cuda.dll"], fat=fatbin([("sass", 120)])))
        rep = self.check()
        self.assertTrue(rep.ok, rep.problems)
        self.assertIn("sm_120", rep.exts[0]["cuda"])

    def test_named_extension_with_no_visible_kernels_stays_r4(self):
        self.site()
        (self.tmp / "site" / "flash_attn-2.8.3.dist-info").mkdir()
        self.write("site/flash_attn/flash_attn_2_cuda.pyd", pe(["KERNEL32.dll"]))
        self.assertTrue(any(p.startswith("R4:") for p in self.check().problems))

    def test_scan_folders_are_read_too(self):
        self.site()
        self.write("checkout/ext/_c.pyd", pe(["c10_cuda.dll"], fat=fatbin([("sass", 89)])))
        self.assertTrue(self.check().ok)
        rep = self.check(scan=[str(self.tmp / "checkout"), str(self.tmp / "missing")])
        self.assertTrue(any(p.startswith("R5:") and "_c.pyd" in p for p in rep.problems), rep.problems)
        self.assertTrue(any("missing" in w for w in rep.warnings))

    def test_pth_folders_are_scanned(self):
        sp = self.site()
        other = self.tmp / "comfy_site"
        self.write("comfy_site/k/_k.pyd", pe(["c10_cuda.dll"], fat=fatbin([("sass", 75)])))
        (sp / "zz.pth").write_text(str(other) + "\n", encoding="utf-8")
        self.assertTrue(any(p.startswith("R5:") for p in self.check().problems))

    def test_hy3dpart_like_env_is_refused_r1_r2_r5(self):
        sp = self.site()
        for d in ("spconv_cu126-2.3.8", "cumm_cu126-0.7.11", "nvidia_cuda_runtime_cu12-12.9.79"):
            (sp / f"{d}.dist-info").mkdir()
        self.write("site/spconv/core_cc.cp313-win_amd64.pyd",
                   pe(["cudart64_12.dll"], fat=fatbin([("sass", a) for a in (80, 86, 89, 90)] + [("ptx", 90)])))
        self.write("site/nvidia/cuda_runtime/bin/cudart64_12.dll", b"MZ")
        rep = self.check()
        kinds = {p.split(":")[0] for p in rep.problems}
        self.assertEqual(kinds, {"R1", "R2", "R5"}, rep.problems)
        code, out, _ = helpers.run_main(cc.main, ["check", "--python", str(sp), "--no-record"])
        self.assertEqual(code, 2)
        self.assertIn("REFUSED: R1: spconv_cu126-2.3.8", out)
        self.assertIn("NO KERNEL FOR THIS GPU", out)

    def test_fingerprint_changes_when_a_cuda_binary_changes(self):
        self.site()
        p = self.write("site/good/_g.pyd", pe(["c10_cuda.dll"], fat=fatbin([("sass", 120)])))
        a = self.check().fingerprint
        p.write_bytes(pe(["c10_cuda.dll"], fat=fatbin([("sass", 120), ("sass", 90)])))
        self.assertNotEqual(a, self.check().fingerprint)


class TestSmoke(Case):
    def setUp(self):
        super().setUp()
        self.site()
        p = mock.patch.object(cc, "blender_running", lambda: False)
        p.start()
        self.addCleanup(p.stop)

    def test_a_python_command_must_be_the_env_python(self):
        venv_py = self.write("venv/bin/python", "")
        with self.assertRaises(cc.Refused) as e:
            cc.smoke(str(venv_py), "t", [sys.executable, "-c", "pass"], watched=True)
        self.assertIn("not the env's python", str(e.exception))

    def test_child_gets_the_given_env(self):
        out = self.tmp / "env.txt"
        code = f"import os; open({str(out)!r}, 'w').write(os.environ.get('FILM_X', ''))"
        rep = cc.smoke(str(self.tmp / "site"), "t", [sys.executable, "-c", code], watched=True,
                       env=dict(os.environ, FILM_X="from-geo3d"))
        self.assertEqual(rep.smoke["status"], "ok")
        self.assertEqual(out.read_text(), "from-geo3d")

    def test_timeout_kills_the_whole_tree(self):
        pidf = self.tmp / "grandchild.pid"
        grand = "import time; time.sleep(60)"
        code = (f"import subprocess, sys, time; p = subprocess.Popen([sys.executable, '-c', {grand!r}]); "
                f"open({str(pidf)!r}, 'w').write(str(p.pid)); time.sleep(60)")
        rep = cc.smoke(str(self.tmp / "site"), "t", [sys.executable, "-c", code], timeout=3, watched=True)
        self.assertEqual((rep.smoke["status"], rep.returncode), ("timeout", cc.SMOKE_EXIT))
        pid = int(pidf.read_text())
        deadline = time.time() + 10
        while time.time() < deadline and _alive(pid):
            time.sleep(0.2)
        self.assertFalse(_alive(pid), "the grandchild survived the timeout")


def _alive(pid):
    if os.name == "nt":
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
        return str(pid) in r.stdout
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split()[2] != "Z"
    except OSError:
        return False


if __name__ == "__main__":
    unittest.main()
