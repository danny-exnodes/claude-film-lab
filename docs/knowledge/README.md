# Tri thức sản xuất của lab (`docs/knowledge/`)

Kinh nghiệm kỹ thuật **chung** (Blender, Cycles/EEVEE, Geometry Nodes, ComfyUI, Qwen-Image/Edit, MiniMax H3, TRELLIS.2,
Hunyuan3D, ffmpeg, GPU/Windows, điều phối agent) rút từ sản xuất V1 (tập 3D đầu tiên, 2026-11-25 → 2026-12-01) để V2
không trả giá lại. Thu hoạch theo spec V2 mục 3 (`docs/superpowers/specs/2026-12-01-film-lab-v2-design.md`), issue #125.

| File | Nội dung | Dạng |
|---|---|---|
| `rules.md` | Luật quyết định: làm gì, khi nào, bằng chứng, nguồn. Mã `R-<chủ đề>-<NN>` | Markdown, theo chủ đề |
| `failures.jsonl` | Cơ sở dữ liệu lỗi: triệu chứng → nguyên nhân → cách sửa → kiểm tra chặn | JSON Lines, một lỗi một dòng |
| `benchmarks-v1.md` | Mọi số đo V1 có nguồn và điều kiện (máy, độ phân giải, spp, engine) | Markdown, theo hạng mục |
| `bench-v2.md` | Số đo trên cảnh chuẩn `bench-v2` (#127) – do agent bench viết khi có | Markdown |
| `metrics-candidates.md` | Kiểm chứng giấy phép và điều kiện chạy local của số đo mới cho `evidence.json` (#225): RAFT, LPIPS, depth, Qwen3-VL | Markdown, nghiên cứu |

## Ranh giới repo ↔ dự án
- Ở đây chỉ có tri thức **dùng được cho dự án khác**: không tên sinh vật/bối cảnh/kinh văn, không lời khen chê của chủ lab,
  không ảnh. Ví dụ ghi "sinh vật dạng rắn dài", "chim lớn cánh xoè", "cảnh sông núi nhiều km".
- Lời duyệt/bác, quyết định thiết kế, ảnh và khung đã duyệt là **dữ liệu dự án**: `projects/<dự án>/KNOWLEDGE.md` (git bỏ
  qua, đẩy lên Drive như mọi file dự án – `CLAUDE.md` "Dữ liệu dự án không bao giờ commit"). File đó cũng giữ bảng ánh xạ
  từ mã nguồn rút gọn dưới đây ra đường dẫn đầy đủ.

## Mã nguồn (cột `source`)
Mỗi mục có ít nhất một nguồn. Nguồn trong repo ghi đường dẫn thật; nguồn là dữ liệu dự án V1 (không có trong repo, nằm
trên máy chủ lab và Drive) ghi bằng tiền tố:

| Tiền tố | Nghĩa |
|---|---|
| `#N` | issue GitHub số N của repo |
| `docs/…`, `tools/…`, `tests/…` | file trong repo (đường dẫn thật) |
| `FB/<đường dẫn>` | thư mục script 3D của tập V1 (`projects/<dự án V1>/<tập>/film3d-blender/`): NOTES/PROGRESS/README và docstring |
| `EP` | nhật ký `EPISODE.md` của tập V1 (kèm `§` mục/ngày) |
| `TAP/<file>` | file khác trong thư mục tập V1 (`HANDOFF.md`, `ASSETS.md`, `CAMERA-BIBLE.md`, `review/*.md`) |
| `PRJ/<đường dẫn>` | file khác của dự án V1 (`demo-*/DESIGN.md`, `characters/*/CHARACTER.md`) |
| `OUT/<đường dẫn>` | chữ/log còn lại trong `out/<dự án V1>/<tập>/` (vd. `OUT/env360-test/saban_map/p6/queue_status.csv`) |
| `MEM:<tên>` | bộ nhớ dự án của Claude Code trên máy chủ lab (`~/.claude/projects/<repo>/memory/<tên>.md`) |
| `AUDIT:<file>` | báo cáo thu hoạch sơ bộ `out/_v2-audit/<file>` (chỉ khi file gốc đã mất) |

Một số NOTES của sinh vật đã mất trong đợt dọn dự án 2026-12-01; mục rút từ chúng ghi nguồn còn lại (docstring script,
`EP`, `AUDIT:`).

## `failures.jsonl`
Một object JSON mỗi dòng, khoá cố định:

| Khoá | Kiểu | Nghĩa |
|---|---|---|
| `id` | chuỗi | `F-<NNN>`, không đổi, không dùng lại |
| `date` | `YYYY-MM-DD` hoặc null | ngày gặp |
| `symptom` | chuỗi | điều người ta thấy (log, ảnh, số đo) |
| `cause` | chuỗi | nguyên nhân |
| `cause_verified` | bool | `true` khi nguồn đã đo/tái hiện/xác nhận; `false` = suy luận |
| `fix` | chuỗi | cách sửa đã dùng, hoặc `chưa sửa` |
| `auto_detectable` | bool | phát hiện được bằng máy trước khi người xem không |
| `check` | chuỗi | `eye-only`, `none`, hoặc một hay nhiều tham chiếu tới bước kiểm tự động **có thật trong repo**, cách nhau bằng ` ; ` (xem "Trường `check`"); không bao giờ null |
| `check_note` | chuỗi hoặc null | với `eye-only`: lý do (bắt buộc); với bước kiểm: nó đo gì, còn sót gì; với `none`: thiếu bước kiểm nào hoặc vì sao không kiểm được |
| `source` | chuỗi | nguồn (xem bảng trên), nhiều nguồn cách bằng `; ` |
| `tags` | mảng | mã nhóm của `rules.md` viết thường (`ht`, `qt`, `sv`, `rg`, `ai`, `mq`, `bc`, `rc`, `kk`, `rd`) + chủ đề tự do: `blender`, `cycles`, `eevee`, `scatter`, `terrain`, `water`, `mist`, `render`, `ffmpeg`, `gpu`, `windows`, `qwen-edit`, `h3`, `hunyuan3d`, `trellis2`, `rig`, `colour`… |

Tra nhanh:
```
grep -i '"optix\|cpu' docs/knowledge/failures.jsonl
python -c "import json; [print(o['id'], o['symptom']) for o in map(json.loads, open('docs/knowledge/failures.jsonl', encoding='utf-8')) if 'rig' in o['tags']]"
python -c "import json; [print(o['id'], o['symptom']) for o in map(json.loads, open('docs/knowledge/failures.jsonl', encoding='utf-8')) if o['auto_detectable'] and o['check'] == 'none']"
```
Câu lệnh cuối liệt kê lỗi **phát hiện được bằng máy mà chưa có kiểm tra chặn** – danh sách việc cho V2-C (Visual
Intelligence, spec mục 7).

## Trường `check` (#241, V2-43)
Mỗi lỗi thuộc đúng một trong ba nhóm:

| Giá trị | Nghĩa | Luật |
|---|---|---|
| tham chiếu bước kiểm | lệnh hoặc test của repo phát hiện hay chặn được lỗi | `tests/test_x.py[::tên]` hoặc `[python\|python3\|bash] tools/<file> [<lệnh con>] [--cờ …]`; nhiều tham chiếu cách nhau bằng ` ; `; từ trong `<…>` là chỗ điền |
| `eye-only` | chỉ người xem ảnh/clip mới thấy (thẩm mỹ, nhận dạng, chi tiết model bịa) | `check_note` ghi lý do; `auto_detectable` phải là `false` |
| `none` | chưa có bước kiểm nào | `auto_detectable: true` = ứng viên issue; `false` = bài học quy trình hoặc giới hạn model |

Tham chiếu chỉ được ghi sau khi **đọc mã của công cụ** và thấy nó đo đúng triệu chứng đó; cách sửa (vd. `mesh-clean`,
`lod-fix`) không phải bước kiểm. `python tools/knowledge.py check` (một bước của `tools/ci.sh`, test
`tests/test_knowledge.py`) kiểm: khoá đủ và đúng kiểu, `id` duy nhất và tăng dần, file của tham chiếu tồn tại, lệnh con
được `add_parser` đăng ký, cờ có trong mã, và bảng dưới đây khớp với DB. Sau khi sửa DB:
`python tools/knowledge.py stats --write-readme`.

Thống kê (sinh tự động, đừng sửa tay):

<!-- knowledge:stats:begin -->
| Nhóm | `check` | Số lỗi | Tỉ lệ |
|---|---|---|---|
| Đã có bước kiểm tự động | lệnh hoặc test có thật | 49 | 29 % |
| Chỉ mắt | `eye-only` + lý do | 43 | 26 % |
| Chưa có gì | `none` | 75 | 45 % |
| Tổng | | 167 | |

Trong nhóm `none` có 33 lỗi `auto_detectable: true` (máy thấy được, chưa có bước kiểm: ứng viên issue); phần còn lại là bài học quy trình hoặc giới hạn của model.

| Bước kiểm | Số lỗi trỏ tới |
|---|---|
| `tools/blender/blender.py mesh-check` | 4 |
| `tools/blender/blender.py motion-check` | 4 |
| `tests/test_gpu_run.py` | 3 |
| `tools/blender/blender.py flicker` | 3 |
| `tools/blender/blender.py lod-check` | 3 |
| `tools/gpu_run.py status` | 3 |
| `tools/styleframes.py compare` | 3 |
| `tests/test_blender_render.py` | 2 |
| `tools/blender/blender.py check` | 2 |
| `tools/check_episode.py episode` | 2 |
| `tools/review/review.py status` | 2 |
| `tests/test_blender.py` | 1 |
| `tests/test_blender_dof.py` | 1 |
| `tests/test_blender_motion.py` | 1 |
| `tests/test_comfy_jobs.py` | 1 |
| `tests/test_comfy_models.py` | 1 |
| `tests/test_drive_sync_state.py` | 1 |
| `tests/test_golden_v1.py` | 1 |
| `tests/test_gpu_guard.py` | 1 |
| `tests/test_pathsafe.py` | 1 |
| `tests/test_review.py` | 1 |
| `tests/test_textio.py` | 1 |
| `tools/blender/web_glb.py check` | 1 |
| `tools/comfy/comfy.py models` | 1 |
| `tools/comfy/comfy.py run` | 1 |
| `tools/compose/grade.py --check` | 1 |
| `tools/cuda_check.py check` | 1 |
| `tools/doctor.sh` | 1 |
| `tools/drive_sync.py plan` | 1 |
| `tools/gpu_health.py doctor` | 1 |
| `tools/gpu_health.py report` | 1 |
| `tools/jobs/jobs.py concat` | 1 |
| `tools/review/review.py publish-model` | 1 |
| `tools/storage.py preflight` | 1 |
<!-- knowledge:stats:end -->

## Cách dùng
- **Trước khi giao việc** cho agent (dựng sinh vật, bối cảnh, render dài, Qwen/H3): đạo diễn tra `rules.md` theo chủ đề và
  `failures.jsonl` theo tag, chép mã luật áp dụng (`R-…`) vào hợp đồng agent; agent đọc các mục đó trước khi làm.
- **Khi gặp lỗi mới**: thêm một dòng vào `failures.jsonl` (mã kế tiếp; `cause_verified` chỉ `true` khi đã đo), kèm dòng
  `docs/RUNBOOK.md` nếu là lỗi công cụ lõi. Lỗi chỉ thuộc dự án (thiết kế, lời chủ lab) ghi vào `KNOWLEDGE.md` của dự án.
- **Khi một luật được kiểm lại** trên bench (`bench-v2.md`): cập nhật cột bằng chứng, không xoá luật cũ – đánh dấu
  `(thay bởi R-…)`.
- **Số đo mới** của V2 vào `bench-v2.md` hoặc `tools/blender/render_presets.json` (`measured`); `benchmarks-v1.md` giữ
  nguyên làm mốc lịch sử.
