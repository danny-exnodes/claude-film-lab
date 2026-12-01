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
| `check` | chuỗi hoặc null | lệnh/test có thật trong repo chặn được lỗi này; null = chưa có |
| `source` | chuỗi | nguồn (xem bảng trên), nhiều nguồn cách bằng `; ` |
| `tags` | mảng | mã nhóm của `rules.md` viết thường (`ht`, `qt`, `sv`, `rg`, `ai`, `mq`, `bc`, `rc`, `kk`, `rd`) + chủ đề tự do: `blender`, `cycles`, `eevee`, `scatter`, `terrain`, `water`, `mist`, `render`, `ffmpeg`, `gpu`, `windows`, `qwen-edit`, `h3`, `hunyuan3d`, `trellis2`, `rig`, `colour`… |

Tra nhanh:
```
grep -i '"optix\|cpu' docs/knowledge/failures.jsonl
python -c "import json; [print(o['id'], o['symptom']) for o in map(json.loads, open('docs/knowledge/failures.jsonl', encoding='utf-8')) if 'rig' in o['tags']]"
python -c "import json; [print(o['id'], o['symptom']) for o in map(json.loads, open('docs/knowledge/failures.jsonl', encoding='utf-8')) if o['auto_detectable'] and not o['check']]"
```
Câu lệnh cuối liệt kê lỗi **phát hiện được bằng máy mà chưa có kiểm tra chặn** – danh sách việc cho V2-C (Visual
Intelligence, spec mục 7).

## Cách dùng
- **Trước khi giao việc** cho agent (dựng sinh vật, bối cảnh, render dài, Qwen/H3): đạo diễn tra `rules.md` theo chủ đề và
  `failures.jsonl` theo tag, chép mã luật áp dụng (`R-…`) vào hợp đồng agent; agent đọc các mục đó trước khi làm.
- **Khi gặp lỗi mới**: thêm một dòng vào `failures.jsonl` (mã kế tiếp; `cause_verified` chỉ `true` khi đã đo), kèm dòng
  `docs/RUNBOOK.md` nếu là lỗi công cụ lõi. Lỗi chỉ thuộc dự án (thiết kế, lời chủ lab) ghi vào `KNOWLEDGE.md` của dự án.
- **Khi một luật được kiểm lại** trên bench (`bench-v2.md`): cập nhật cột bằng chứng, không xoá luật cũ – đánh dấu
  `(thay bởi R-…)`.
- **Số đo mới** của V2 vào `bench-v2.md` hoặc `tools/blender/render_presets.json` (`measured`); `benchmarks-v1.md` giữ
  nguyên làm mốc lịch sử.
