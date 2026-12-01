"""tools/gpu_health.py (#100, #102): TdrDelay, GPU resets, LiveKernelReports size and bugchecks of the Windows lab PC.
Every test goes through FILM_GPU_HEALTH_FIXTURE (sanitised event XML in the shapes seen on the host): nothing queries
this machine's registry or event log."""
import json, os, re, subprocess, sys, unittest
from unittest import mock

import helpers

gh = helpers.load("gpu_health.py", "film_gpu_health")
FIX = helpers.FIX / "gpu_health"
CLI = str(helpers.TOOLS / "gpu_health.py")
NOW = "2026-11-30T06:00:00Z"


class HealthCase(helpers.TmpDirCase, unittest.TestCase):
    n = 0

    def fixture(self, **over):
        data = {"windows": True, "now": NOW, "tdr": {"TdrDelay": 60, "TdrDdiDelay": 60},
                "events": {"System": (FIX / "system.xml").read_text(encoding="utf-8"),
                           "Application": (FIX / "application.xml").read_text(encoding="utf-8")},
                "lkr_bytes": 3 * 2**30, "bugcheck_dir": str(self.tmp / "no-crash-dir"),
                "cuda_envs": str(self.tmp / "no-envs.json")}
        data.update(over)
        HealthCase.n += 1
        path = self.tmp / f"fixture-{HealthCase.n}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        p = mock.patch.dict(os.environ, {"FILM_GPU_HEALTH_FIXTURE": str(path)})
        p.start()
        self.addCleanup(p.stop)
        return str(path)

    def lines(self):
        return {name: (st, msg) for st, name, msg in gh.doctor_lines()}


class TestParsers(HealthCase):
    def test_parse_events(self):
        evs = gh.parse_events((FIX / "system.xml").read_text(encoding="utf-8"))
        self.assertEqual([(e["provider"], e["id"]) for e in evs][:4],
                         [("Microsoft-Windows-WER-SystemErrorReporting", 1001)] * 3 + [("nvlddmkm", 153)])
        self.assertEqual(evs[0]["data"]["param2"], r"C:\WINDOWS\Minidump\112926-11111-01.dmp")
        self.assertEqual(evs[3]["values"][1], "Error occurred on GPUID: 200")
        self.assertAlmostEqual(evs[0]["time"], gh.iso_ts("2026-11-29T12:07:08.875120Z"), places=3)
        self.assertEqual(gh.parse_events(""), [])
        self.assertEqual(gh.parse_events("<Event><broken"), [])
        self.assertEqual(gh.parse_events("<!DOCTYPE x [<!ENTITY a 'b'>]><Event/>"), [])

    def test_cdb_text(self):
        rec = gh.parse_cdb((FIX / "112926-11111-01.dmp.txt").read_text(encoding="utf-8"))
        self.assertEqual(rec, {"bucket": "0x133_DPC_nvlddmkm!unknown_function", "module": "nvlddmkm", "code": "133",
                               "dump": r"D:\lab\out\_crash\112926-11111-01.dmp"})
        self.assertEqual(set(gh.cdb_buckets(str(FIX))), {"112926-11111-01"})
        self.assertEqual(gh.cdb_buckets(str(self.tmp / "none")), {})

    def test_dump_time_and_reset_clusters(self):
        import datetime
        self.assertEqual(gh.dump_time(r"C:\x\WATCHDOG-20261130-0404.dmp"),
                         datetime.datetime(2026, 11, 30, 4, 4).timestamp())
        self.assertIsNone(gh.dump_time("x.dmp"))
        evs = [{"time": t} for t in (0, 60, 100, 1000, 1100, 5000)]
        self.assertEqual(gh.count_resets(evs), 3)
        self.assertEqual(gh.count_resets([]), 0)


class TestDoctor(HealthCase):
    def test_tdr_unset_warns_set_is_ok(self):
        self.fixture(tdr={"TdrDelay": None, "TdrDdiDelay": None})
        st, msg = self.lines()["gpu-tdr"]
        self.assertEqual(st, "WARN")
        self.assertIn("TdrDelay unset (Windows default 2 s)", msg)
        self.assertIn("docs/RUNBOOK.md: GPU reset / TDR", msg)
        self.fixture(tdr={"TdrDelay": 10, "TdrDdiDelay": 10})
        self.assertEqual(self.lines()["gpu-tdr"], ("OK", "TdrDelay 10 s, TdrDdiDelay 10 s"))
        self.fixture()
        st, msg = self.lines()["gpu-tdr"]
        self.assertEqual(st, "OK")
        self.assertIn("lower to 10-20 s while testing a new CUDA model", msg)
        self.fixture(tdr=None)
        self.assertEqual(self.lines()["gpu-tdr"][0], "INFO")

    def test_resets_in_24h_once_per_dump(self):
        self.fixture()
        resets = gh.live_kernel_events(gh.now_ts() - 86400)
        self.assertEqual(sorted(r["code"] for r in resets), ["141", "193"], "the twice-reported dump counts once, "
                                                                          "an old dump reported again not at all")
        st, msg = self.lines()["gpu-resets"]
        self.assertEqual(st, "WARN")
        self.assertRegex(msg, r"^\d+ GPU reset\(s\) in 24 h \(Display 4101 x1, LiveKernelEvent 141 x1, "
                              r"LiveKernelEvent 193 x1, nvlddmkm 153 x1; last \d{4}-\d\d-\d\d \d\d:\d\d\), "
                              r"LiveKernelReports 3\.0 GB")

    def test_no_resets_ok_big_dump_folder_warns_denied_is_said(self):
        quiet = {"System": "", "Application": ""}
        self.fixture(events=quiet)
        self.assertEqual(self.lines()["gpu-resets"], ("OK", "no GPU reset in 24 h, LiveKernelReports 3.0 GB"))
        self.assertEqual(self.lines()["bugcheck"], ("OK", "no bugcheck in 48 h"))
        self.fixture(events=quiet, lkr_bytes=50 * 2**30)
        st, msg = self.lines()["gpu-resets"]
        self.assertEqual(st, "WARN")
        self.assertIn("50.0 GB of dumps on C:", msg)
        self.fixture(events=quiet, lkr_bytes="denied")
        self.assertIn("LiveKernelReports not readable without admin", self.lines()["gpu-resets"][1])

    def test_bugchecks_with_buckets_and_the_new_env(self):
        self.fixture()
        bcs = gh.bugchecks(gh.now_ts() - 2 * 86400)
        self.assertEqual([b["code"] for b in bcs], ["0x133", "0x20001"])
        self.assertEqual(bcs[1]["bucket"], "0x20001_28_1_intelppm!HvRequestIdle")     # Application BlueScreen join
        self.assertEqual(bcs[1]["bucket_from"], "WER")
        self.assertIsNone(bcs[0]["bucket"])
        self.assertEqual(bcs[0]["params"][1], "0x0000000000000500")
        st, msg = self.lines()["bugcheck"]
        self.assertEqual(st, "WARN")
        self.assertIn("2 in 48 h: 0x133 DPC_WATCHDOG_VIOLATION at ", msg)
        self.assertIn("0x20001 HYPERVISOR_ERROR at ", msg)
        self.assertIn("Máy BSOD khi chạy model mới", msg)
        envs = self.tmp / "cuda_envs.json"
        envs.write_text(json.dumps({"fp1": {"python": r"D:\envs\hy3dpart\Scripts\python.exe",
                                            "first_seen": "2026-11-29T10:30:00Z"},
                                    "fp2": {"python": "old", "first_seen": "2026-10-01T00:00:00Z"}}))
        self.fixture(bugcheck_dir=str(FIX), cuda_envs=str(envs))
        bcs = gh.bugchecks(gh.now_ts() - 2 * 86400)
        self.assertEqual((bcs[0]["bucket"], bcs[0]["bucket_from"], bcs[0]["module"]),
                         ("0x133_DPC_nvlddmkm!unknown_function", "cdb", "nvlddmkm"))
        msg = self.lines()["bugcheck"][1]
        self.assertIn("(bucket 0x133_DPC_nvlddmkm!unknown_function) after new env "
                      r"D:\envs\hy3dpart\Scripts\python.exe first seen", msg)

    def test_not_windows_is_one_info_line(self):
        self.fixture(windows=False)
        self.assertEqual(gh.doctor_lines(), [("INFO", "gpu-health", gh.doctor_lines()[0][2])])
        self.assertIn("not a Windows host", gh.doctor_lines()[0][2])
        self.assertEqual(gh.events_since(0), [])
        self.assertEqual(gh.report(), {"windows": False})

    @unittest.skipIf(os.name == "nt", "without a fixture this host would be queried")
    def test_without_fixture_off_windows_nothing_is_queried(self):
        with mock.patch.dict(os.environ, {"FILM_GPU_HEALTH_FIXTURE": ""}), \
                mock.patch.object(gh.subprocess, "run", side_effect=AssertionError("queried")):
            self.assertEqual([l[1] for l in gh.doctor_lines()], ["gpu-health"])
            self.assertIsNone(gh.tdr_values())


class TestCliAndComfy(HealthCase):
    def run_cli(self, *args, fixture=None):
        env = dict(os.environ, FILM_GPU_HEALTH_FIXTURE=fixture or "")
        return subprocess.run([sys.executable, CLI, *args], capture_output=True, text=True, encoding="utf-8",
                              env=env, timeout=60)

    def test_doctor_lines_are_tab_separated(self):
        r = self.run_cli("doctor", fixture=self.fixture())
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = [l.split("\t") for l in r.stdout.splitlines()]
        self.assertEqual([x[1] for x in rows], ["gpu-tdr", "gpu-resets", "bugcheck"])
        self.assertTrue(all(len(x) == 3 and x[0] in ("OK", "WARN", "INFO") for x in rows))

    def test_report_text_and_json(self):
        fx = self.fixture(bugcheck_dir=str(FIX))
        r = self.run_cli("report", "--hours", "48", fixture=fx)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("TDR: TdrDelay 60 s, TdrDdiDelay 60 s", r.stdout)
        self.assertIn("bugchecks in 48 h: 2", r.stdout)
        self.assertIn("0x133_DPC_nvlddmkm!unknown_function [cdb]", r.stdout)
        self.assertIn("Event 6008 is the last heartbeat", r.stdout)
        r = self.run_cli("report", "--json", fixture=fx)
        rep = json.loads(r.stdout)
        self.assertEqual(rep["live_kernel_reports_bytes"], 3 * 2**30)
        self.assertEqual(len(rep["bugchecks"]), 2)
        self.assertEqual(self.run_cli("bogus").returncode, 2)

    def test_events_since_for_comfy(self):
        self.fixture()
        evs = gh.events_since(gh.iso_ts("2026-11-29T21:00:00Z"))
        kinds = [e["kind"] for e in evs]
        self.assertIn("tdr", kinds)
        self.assertIn("reset", kinds)
        self.assertNotIn("bugcheck", kinds)
        self.assertTrue(all(re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$", e["time"]) for e in evs))


if __name__ == "__main__":
    unittest.main()
