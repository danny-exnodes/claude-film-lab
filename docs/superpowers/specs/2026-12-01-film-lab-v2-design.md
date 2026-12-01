# AI Film Lab V2 – audit và thiết kế (bản trình duyệt)

Ngày: 2026-12-01 · Nhánh: `claude/v2-design` · Gốc audit: `main` = `cd7d11d` (đã gộp round 4, PR #123; WIP chưa review: #122)
Trạng thái: **ĐÃ DUYỆT (chủ lab, 2026-12-01).** Kèm quyết định: cảnh benchmark dựng mới bằng CC0 (8.0); video benchmark
5 giây; dữ liệu SHK local đã dọn, dự án tạm dừng. Issue tạo theo mục 11: M0, M1 và V2-06/V2-07 trước; M2–M5 mở sau M1.
Âm thanh/lời bình (mục 12.6) chưa quyết: ngoài phạm vi cho tới khi chủ lab đưa vào.

Đầu vào chi tiết (dữ liệu làm việc, không commit): `out/_v2-audit/` – `harvest-creature.md`, `harvest-environment.md`,
`storage-inventory.md` (ba báo cáo chỉ đọc). Tài liệu này chỉ giữ phần chung của lõi; tri thức riêng của dự án (lời
duyệt, tên sinh vật, ảnh đã duyệt) thuộc dữ liệu dự án và sẽ nằm trên Drive (mục 3.3).

## 0. Mục tiêu và nguyên tắc

**Mục tiêu (chủ lab, 2026-12-01):** chứng minh một hệ thống AI điều phối Blender có thể sản xuất những cảnh phim 3D
ngày càng **đẹp, nhất quán và kiểm soát được** – không chỉ render nhanh hơn. V2 có ba nhánh:

| Nhánh | Câu hỏi | Kết quả cần có |
|---|---|---|
| **V2-A Pipeline Engineering** | Nền sản xuất có an toàn, lặp lại được, đủ chỗ, chạy tiếp được không? | thu hoạch V1, storage/GPU guard, profile, resume/segment, EXR opt-in, tương thích V1, benchmark + test |
| **V2-B Cinematic Production** | Giới hạn chất lượng thật của Claude + Blender + TRELLIS/Hunyuan + Qwen + H3 ở đâu? | benchmark Chúc Long 10 bài, so sánh 3 backend, nghiên cứu sinh vật/chuyển động/ánh sáng/FX/ghép |
| **V2-C Visual Intelligence** | Agent có tự thấy lỗi và sửa đúng chỗ được không, mà không tự chấm điểm cho mình? | critic độc lập dựa trên bằng chứng, failure DB, knowledge base, sửa có mục tiêu, cổng người duyệt |

Nguyên tắc bất biến: không viết lại pipeline đang chạy; audit trước khi thêm module; giữ G1–G4 và các cổng mắt
(`hybrid.py approve`); schema chỉ **cộng thêm** (`shot3d.json` vẫn `version: 1`); dữ liệu dự án ngoài git; một việc GPU
nặng một lúc qua `tools/gpu_run.py`; **GPU, không lùi về CPU**; không cài dependency/model khi chưa được đồng ý; không xoá
dữ liệu nào trước khi có bản sao lưu và chủ lab xác nhận; điểm tự chấm của LLM không bao giờ là bằng chứng duy nhất.

## 1. Audit hiện trạng (main cd7d11d)

### 1.1 Lõi đã có (sau round 4)
Lõi `tools/blender/` tăng từ ~4,3k lên ~15,8k dòng trong round 4. Nhiều mục trong đề xuất V2 ban đầu **đã có ở dạng WIP**:

| Năng lực | Module | Trạng thái |
|---|---|---|
| Profile render đóng băng (final, cycles-fast = F4, eevee-fast, playblast-wb/eevee, cycles-fast-cmist) | `render_presets.json/.py`, `blender.py render --preset` | WIP chưa review (#108, #122) |
| bench (SSIM so tham chiếu, flicker), playblast, render `.blend` có sẵn | `fastcli.py`, `fastrender.py`, `benchmetrics.py`, `blendscene.py` | WIP (#108) |
| LOD đóng băng theo đường bay + tint_rand ổn định | `lodpath.py`, `scenetools.py` | WIP (#109) |
| Sương rẻ / final / compositor (Mist pass) | `mist.py` | WIP (#110); sương compositor chưa bench thật |
| Kiểm dung lượng ước lượng + encode theo đoạn | `fastrender.py` (free-disk estimate) | WIP |
| DOF / rack focus, unwrap góc quay, motion-check/test, thư viện rig (wing, leg, serpent, spring) | `motion*.py`, `rigs/` | đã commit có chủ đích (#79 #86 #111) |
| Phôi là chính: mesh-clean, mesh-regions, auto-rig; sơn nhiều góc + chiếu + bake | `creature.py`, `phoi.py`, `autorig.py`, `meshclean.py`, `paintproj.py`, `tools/comfy/project_paint.py` | đã commit (#97) |
| Wrapper TRELLIS.2, Hunyuan3D, MoGe/DA3, Qwen-Edit `--lora` | `tools/comfy/{trellis2,mesh3d,geometry}.py` | đã commit (#96 #97 #101) |
| Geo-reference (DEM, WorldCover, OSM), env kit | `tools/geo/`, `tools/env/`, `tools/geo3d/` | geo đã commit; env/geo3d WIP |
| GPU: FIFO + slot nhẹ, health/TDR, CUDA arch check | `gpu_run.py`, `gpu_health.py`, `cuda_check.py` | đã commit (cuda_check WIP) |
| Review web: cây dự án, trang tài sản, stepper pipeline, GLB viewer, hàng đợi GPU | `tools/review/` | phần lớn WIP (#122) |
| Grade thuỷ mặc hai lớp, style-frame compare, mesh IoU | `grade.py`, `styleframes.py`, `meshcheck.py` | ổn định (v1.6.0) |

**Lỗ hổng chắc chắn còn lại trong lõi:**
- `scene.py` vẫn **lùi về CPU** (`setup_engine`, dòng ~474 và ~806) – trái luật chủ lab (#115).
- Không có EXR, Cryptomatte, Light Group, Vector, Emission pass; pass lõi là PNG (`depth` tuyến tính 16-bit, `normal`,
  `line`, `mask/<asset>/` qua AOV).
- `render.json` chỉ ghi khi xong; `--out` phải trống → **không chạy tiếp được** sau crash.
- Grade v2 đã duyệt chạy bằng script của tập, không chạy bằng `grade.py` (#113).
- Pipeline video dài theo đoạn (P6) nằm trong dữ liệu tập (#120); kiểm flycam (#119), hiện/ẩn sinh vật (#118), grade đêm (#121).

### 1.2 Chỉ có trong dữ liệu dự án (990 script, ~20 NOTES)
Tóm tắt (chi tiết và đường dẫn: `out/_v2-audit/harvest-*.md`):
- **Bối cảnh:** DEM thật (luật đã duyệt: không tự vẽ lại núi), kitbash scan CC0 cho cận < 500 m, thẻ matte 2.5D vành xa,
  scatter GN, xói mòn, nước, tod bằng handler, driver P6 (segments → queue có STOP-DISK → encode LUT → check → redo → concat).
- **Không khí:** `mist_comp.py` 2D theo log-depth (đã duyệt), `haze_mix` + **hộp volume cục bộ** ở trạm hero + "veil" bám
  camera – tức "Hybrid Local Volume" **đã tồn tại không chính thức** trong P2–P6, chưa được bench chất lượng.
- **Sinh vật:** phôi TRELLIS.2 + weight thẳng + rig giải phẫu (hướng hiện tại), groom hair curves, lò xo váy/tóc, shader
  vảy, chẩn đoán sRGB TRELLIS, chẩn đoán giãn khớp, chuyển động theo đường độ dài cung.
- **Pass của dự án lệch lõi:** `_aux.png` (R=G log-depth tới 30 km, B = ObjectIndex của sinh vật) + `_cam.json`; lõi dùng
  depth tuyến tính + `mask/<asset>/` + `render.json`.

### 1.3 Đã thử và hỏng (đầu vào failure DB)
Remesh/opening phôi rồi dựng lại bằng thẻ; lông vũ thẻ phiến cứng; concept nhiều góc bằng LoRA; ghép bộ phận P3-SAM
(BSOD); quét 360 Qwen/MoGe làm hình học; LOD theo camera (chớp); gộp instance thành lưới (hết VRAM); Qwen-Edit từng khung
(MAD 6,5–8,1, không nhất quán); Ocean modifier; Dynamic Paint headless; SeedVR2 nối đoạn; keyframe thưa + H3 cho FPV.

### 1.4 Bản đồ năng lực V2-B (rút gọn)
| Chủ đề | Lõi | Chỉ dự án | Hỏng / thiếu |
|---|---|---|---|
| Concept nhiều góc | project_paint (từ clay) | – | LoRA không xoay thật |
| Giải phẫu, hình khối | – | sửa tay theo con | không có quy trình chung |
| Topology sản xuất | mesh-prep (QuadriFlow) | – | súp tam giác 947k; không vòng cạnh mặt |
| PBR / micro-detail / displacement | texture TRELLIS | vảy, sửa sRGB, displace | bake disp từ hi bị loại |
| Groom | – | hair curves, lò xo | không mô phỏng, phôi nướng tóc thành khối |
| Biến dạng rig | autorig, rigs/ | Corrective Smooth | thiếu bả vai, weight thể tích; giãn 4–11 % |
| Diễn xuất | – | quay đầu, chớp mắt | **không có rig mặt** |
| Hoạt hình thủ tục | rigs/, motion-check | bodypath, bơi | đuôi xuyên ~86 % (không va chạm) |
| Ánh sáng điện ảnh | look realistic | tod, mặt trời thấp | không có bộ quy tắc/preset ánh sáng shot |
| FX vật lý | – | Mantaflow, vfx_lib | lá rơi, khói hương chưa có |
| Ghép nhiều pass | AOV PNG, grade.py | mist_comp, grade v2 | không EXR; #113 |
| Nhất quán thời gian | flicker index | – | không đo cho clip H3 |
| Trôi nhận dạng | – | – | **không có kiểm tự động** |

### 1.5 Lưu trữ và sao lưu (số đo 2026-12-01)
- D: trống **7,3 GB**/294 (177 GB là SteamLibrary, không thuộc lab); C: trống 75 GB (model Comfy ~148 GB).
- `out/` 62 GB: tái tạo được ~25 GB (bản sao review 11,7, PNG cạnh mp4, asset CC0), trung gian ~8 GB, **không thay được /
  đã duyệt ~15–20 GB** (model đã nặn + rig, style frame, showreel, sa bàn mới nhất).
- **Media không có bản sao lưu nào** (Drive chỉ có chữ; lần đẩy cuối 2026-11-27). Không ổ ngoài.
- Beauty PNG 1080p 1,8–8,3 MB/khung tuỳ cảnh; chưa có EXR nào để đo.

### 1.6 Thiếu hụt ghi nhận khi chốt bản V1 cuối (HANDOFF Q1·T3 §9–11, 2026-12-01)
Đối chiếu với HANDOFF đã cập nhật (repo `main` = cd7d11d, round 4 gộp, #122 theo dõi phần WIP; không còn worktree):
| Thiếu hụt | Nhánh / issue V2 |
|---|---|
| Sinh vật quá nhỏ trong khung (vài chục px); hiện/ẩn theo máy (#118, đã có `p6_hold/p6_show`) | V2-B (DoP + bố cục) · M3 thu hoạch #118 |
| Máy xuyên/sát vách, lặn mây trống, máy chúc xuống nước tối, chân trời tĩnh > 2 phút | V2-C bằng chứng `evidence.json` (#119 flycheck) |
| Địa hình LG/NN trơn như đất sét (DEM 30 m) | V2-B / M3 environment library |
| Grade đêm theo tod (LUT làm mất lam, #121) | V2-A Compositing API (V2-22, V2-24) |
| Âm thanh, lời bình, chữ | **ngoài ba nhánh** – cần chủ lab quyết (mục 12) |

## 2. Kiến trúc module dùng chung

Chín tầng; mỗi tầng chỉ gọi tầng dưới. Tên mới là **đề xuất**, chưa tạo.

| Tầng | Trách nhiệm | Module có sẵn | Đề xuất mới / mở rộng |
|---|---|---|---|
| L0 Hạ tầng | GPU, đường dẫn, dung lượng, job | `gpu_run`, `gpu_health`, `cuda_check`, `pathsafe` | `tools/storage.py` (inventory, phân loại, preflight, lifecycle – **không bao giờ xoá**); `tools/jobs/` (journal, resume, segment, redo, concat – thu hoạch P6) |
| L1 Spec & cảnh | shot3d, `.blend` có sẵn, asset | `spec.py`, `blendscene.py`, `presets.py`, `env/`, `geo/` | khoá spec cộng thêm (mục 9) |
| L2 Asset sinh vật | phôi → sạch → rig → groom → lookdev | `creature`, `phoi`, `autorig`, `rigs/`, `comfy/trellis2` | `tools/blender/groom/`, chẩn đoán sRGB/giãn (thu hoạch), rig mặt (nghiên cứu) |
| L3 Render | profile, pass, thiết bị | `render_presets`, `scene.py`, `fastcli` | **Pass Contract v2**: PNG cũ giữ nguyên + EXR opt-in + adapter `_aux/_cam` |
| L4 Ghép | grade, sương, lớp | `grade.py`, (`mist_comp` trong dự án) | **Compositing API** `tools/comp/`: đồ thị JSON + backend `numpy` / `blender` / `oiio` |
| L5 Không khí & FX | sương, bụi, tàn lửa, khói, vải, lông | `mist.py`, (`vfx_lib`, `haze_mix` trong dự án) | `tools/fx/` preset (mục 6) |
| L6 Cầu nối sinh ảnh | Qwen-Edit, H3, MoGe | `comfy.py`, `hybrid.py` | đo trôi nhận dạng, căn pass sau Qwen/H3 |
| L7 Visual Intelligence | bằng chứng, critic, lỗi, tri thức | `benchmetrics`, `styleframes`, `meshcheck`, `motion-check`, review web | `tools/critic/`, agent `film-critic`, failure DB, knowledge base (mục 7) |
| L8 Điều phối | skill, agent, cổng | `film-pipeline`, agent `film-*`, `check_episode`, `status` | hợp đồng agent bắt dùng profile/preset; cờ "chờ thu hoạch" cho script mới |

### 2.1 Pass Contract v2 (L3)
- Không đổi gì của PNG hiện tại (`beauty/`, `depth/`, `normal/`, `line/`, `mask/<asset>/`, `beauty.mp4`, `render.json`):
  test vàng cùng byte.
- `outputs.exr` (opt-in): một EXR multilayer mỗi khung ở `renders3d/s<NN>/exr/0001.exr`; lớp chọn từ danh sách:
  `combined` (scene-linear, trước view transform), `depth` (mét), `mist`, `normal`, `position`, `vector` (chỉ khi profile
  tắt motion blur – Blender tắt pass Vector khi bật motion blur), `emission`, `diffuse_*`/`glossy_*`, `ao`, `shadow`,
  `crypto_object`, `crypto_material`, `crypto_asset`, `lightgroup_<tên>` (Cycles), AOV `film_*`.
- `render.json` thêm: `profile`, `profile_sha256`, `outputs`, `exr_channels`, `colorspace` (ví dụ `Linear Rec.709` +
  view `AgX`), `alpha: premultiplied`, `upscale` (nếu có), `journal`.
- Adapter: `exr → png` (đúng định dạng PNG lõi) và `exr → aux` (`_aux.png` log-30000 + mask kênh B + `_cam.json`) để
  `mist_comp`, `grade_thuymac`, `grade.py` chạy không sửa.
- Đọc EXR không cần cài thêm: **Python đi kèm Blender 5.3** có sẵn OpenImageIO 3.1, OpenEXR 3.4, numpy 2.3 và cấu hình
  OCIO (đã kiểm 2026-12-01). Backend `oiio` chạy bằng trình thông dịch đó (không `bpy`, không GPU). CI trên WSL dùng fake.

### 2.2 Compositing API (L4)
Python là giao diện chuẩn; cài đặt không giới hạn ở numpy.
- `comp.json`: đồ thị nút có kiểu (`read`, `mist`, `haze`, `grade`, `layer`, `holdout`, `glow`, `lut`, `write`), tham số và
  ghi rõ không gian màu của từng cạnh. Phiên bản trong file.
- Backend: `numpy` (bọc `grade.py` + `mist_comp` đã duyệt, không đổi kết quả), `blender` (sinh node group compositor từ
  cùng đồ thị – dùng cho chỉnh look trong GUI qua MCP), `oiio` (EXR/OCIO, nặng, chạy theo khung song song CPU).
- Cùng đồ thị + cùng đầu vào → backend `numpy` và `blender` khác nhau ≤ ngưỡng (đo, không giả định).
- Bắt buộc kiểm: màu scene-linear vs display-referred (grade đã duyệt được hiệu chỉnh trên PNG sau AgX: chuyển sang linear
  phải **tái tạo sf v2** trong ngưỡng `styleframes compare`); alpha premultiplied (EXR) vs straight (PNG); khớp pixel của
  depth/mask với beauty khi bật motion blur, DOF, lọc pixel; **profile F4 render 720p rồi phóng lên** → pass phải đi cùng
  phép biến đổi; Cryptomatte với instance GN (286k) – tên/ID có ổn định không.
- **Pass sau Qwen/H3:** không giả định còn đúng vì cùng số khung. Qwen-Edit đổi đường viền (sf07: aux không khớp); H3 cắt
  7:4, 1344×768, sinh lại theo thời gian. Phải đo: IoU mặt nạ Blender ↔ mặt nạ tách lại trên ảnh sau Qwen/H3 (SAM3 #114
  hoặc ngưỡng màu), độ lệch biên theo px; chỉ dùng pass khi đạt ngưỡng, không thì tách lại.

## 3. Thu hoạch V1 (M0)

### 3.1 Sáu loại
| Loại | Đích | Ví dụ |
|---|---|---|
| Production tool | lõi `tools/` (qua issue, test, review) | driver P6, mist_comp, bodypath, groom, sRGB diag |
| Preset | `render_presets.json`, `looks.json`, style pack `grade:`, `tools/fx/presets/` | F4/P6 bounces, tod, scatter LOD, TRELLIS cascade |
| Decision rule | `docs/knowledge/rules.md` (chung) + `KNOWLEDGE.md` của dự án (Drive) | "núi từ DEM thật", "Qwen-Edit chỉ cho khung khoá" |
| Failure DB | `docs/knowledge/failures.jsonl` (chung) + bản dự án (Drive) | cusp Catmull-Rom, sRGB hai lần, world volume 0 → đen |
| Benchmark | `docs/knowledge/benchmarks.md` + `render_presets.json.measured` | R0 15,2 s/khung, F4 43 phút, H3 711 s/clip |
| Visual reference | chỉ mục trên Drive (`02_KinhThu/.../refs`), không chép ảnh vào repo | sf01–sf10, khung khoá đã duyệt, turntable |

### 3.2 Luật thu hoạch
- Không đưa máy móc 990 script vào lõi; mỗi ứng viên phải có: nguồn, kết quả đã duyệt, điều kiện áp dụng, test.
- **Đối chiếu với round 4 trước** (tránh trùng: `step6_lodpath.py` ↔ `lodpath.py`, `mist_cheap` ↔ `mist.py`, `p1_project.py`
  ↔ `project_paint.py`).
- Không xoá, không chuyển script/dữ liệu gốc. Trước mọi thay đổi chỗ ở: sao lưu (`drive_sync.py pack`, `bundle.py --asset`)
  và chủ lab xác nhận.
- Mỗi mục failure DB: `id, ngày, triệu chứng, nguyên nhân (đã xác minh / suy luận), cách sửa, phát hiện được tự động?,
  kiểm tra nào chặn, nguồn`.

### 3.3 Ranh giới repo ↔ Drive
Tri thức **chung** (kỹ thuật Blender/AI, không gắn kinh văn hay nhân vật) vào repo `docs/knowledge/`. Tri thức gắn dự án
(lời duyệt của chủ lab, tên sinh vật, ảnh đã duyệt, quyết định thiết kế) là dữ liệu dự án: `projects/<p>/KNOWLEDGE.md` +
Drive, theo quy tắc CLAUDE.md.

## 4. V2-A Pipeline Engineering
1. **Nghiệm thu round 4 trên máy thật (#122)** trước mọi việc mới: bench F4 trên flycam2 v07, playblast, lodpath, mist
   cheap/compositor, motion-check, auto-rig. Số đo phải khớp `measured` ±10 % hoặc được ghi lại.
2. **GPU guard:** bỏ lùi về CPU trong `scene.py`/`blendscene.py`; profile mang `device: OPTIX`; không có GPU → thoát 2 trước
   khi lấy khoá; `render.json` ghi thiết bị thật; test giả lập không GPU.
3. **Storage guard:** preflight mọi lệnh render/comfy/bake: ước dung lượng (MB/khung theo profile × số khung × pass) so với
   chỗ trống trừ biên an toàn; từ chối ghi đầu ra dài lên C:; vòng đời `keep | purge-after-encode | archive` được khai
   trong spec/profile, **thực thi xoá chỉ bằng lệnh in kế hoạch + chủ lab chạy**; `storage.py inventory` (phân loại như 1.5).
4. **Resume & segment:** `render --resume` chỉ nhận thư mục có `spec_sha256` + `profile_sha256` khớp; nhật ký từng khung
   (`journal.jsonl`); khung cuối dở (thiếu pass, ảnh hỏng) render lại; tổng quát driver P6 thành `tools/jobs/` (#120).
5. **EXR opt-in + Pass Contract v2** (mục 2.1) và sửa #113.
6. **Benchmark & test:** test vàng V1 (demo spec → cùng byte), validator EXR, bench lưu trữ (codec ZIP/PIZ/DWAA × bộ pass),
   bench thời gian ghi EXR, CI không cần GPU.

## 5. V2-B Cinematic Production

### 5.1 Ba backend sản xuất
| | A Native 3D | B Generative Hybrid | C Layered Hybrid VFX |
|---|---|---|---|
| Chuỗi | Blender → Cycles → multi-pass → ghép | Blender layout → Qwen-Edit khung khoá → H3 | sinh vật 3D + bối cảnh thủ tục/DEM + matte painting AI + FX 3D + ghép |
| Mạnh (V1) | điều khiển máy/hình học, lặp lại, pass đầy đủ | chất "vẽ" đạt sf02, chủ lab chọn cho shot sinh vật | đàn tế v2 (2.5D matte + sương 2D) được duyệt |
| Yếu (V1) | trần = chất lượng model ("trần chất lượng do model Blender quyết định") | trôi nhận dạng, mất chi tiết, không pass, 711 s/clip | chưa có sinh vật chuyển động trong cảnh lai |
| Cần đo | 10 tiêu chí dưới | 10 tiêu chí | 10 tiêu chí |

Tiêu chí so sánh (mỗi backend, cùng shot): chất lượng hình ảnh (chủ lab xem mù A/B, thang 1–5 + lý do), nhận dạng nhân vật
(IoU bóng so concept/model, khoảng cách embedding – xem 7.3), nhất quán thời gian (flicker index, đếm lỗi trôi), điều khiển
máy quay (sai số đường máy so spec), điều khiển hình học (đếm sai số chân/sừng/mắt), khả năng sửa (số bước + phút để sửa một
lỗi đã nêu), thời gian render, VRAM đỉnh, dung lượng đĩa, tái lập (cùng đầu vào → cùng ra?). **Không backend nào mặc định
cho mọi shot**: kết quả là một luật chọn backend theo loại shot.

### 5.2 Không khí: bốn backend
`comp2d` (mist_comp / sương compositor) · `cheap-volume` (mist.py cheap) · `full-volume` · **`hybrid-local`**: sương xa 2D,
volume thật chỉ ở hộp cục bộ nơi có tương tác ánh sáng/nhân vật/vật thể (chính thức hoá `haze_mix` + hộp hero + veil của
P2–P6). Bench cả chất lượng (SSIM so full-volume, chủ lab xem) và hiệu suất trên ba loại shot: flycam xa, cận sinh vật trong
sương, tia sáng xuyên sương. Mặc định theo loại shot, không theo cái nhanh nhất.

### 5.3 Câu hỏi nghiên cứu sinh vật (bám benchmark Chúc Long, mục 8.2)
Mở rộng thành nhánh **V2-B1 High-Fidelity Creature Production** (R01–R07, thang 10 công đoạn Chúc Long):
`docs/superpowers/specs/2026-12-01-v2-b1-creature-research.md` (đề xuất, chờ duyệt).
- Phôi: TRELLIS.2 vs Hunyuan hi cho sinh vật dài; ảnh vào nhìn ngang đủ thân; sửa sRGB; trôi dáng.
- Topology: weight thẳng trên súp tam giác vs retopo có vòng cạnh cho mặt/khớp – đo giãn và chất lượng cận cảnh.
- Micro-detail/displacement: shader vảy thủ tục vs bake từ phôi hi; chi phí render cận.
- Groom: hair curves có trọng lực + va chạm; mô phỏng (GN simulation zone hay cloth trên guide) – Blender 5.3 có gì thật thì
  kiểm trước.
- Rig: bả vai, weight theo thể tích, Corrective Smooth; va chạm đuôi; **rig mặt tối thiểu** (mí, hàm, mũi, râu) cho diễn xuất.
- Chuyển động: thư viện rigs/ + bodypath; ngưỡng motion-check làm cổng.
- Ánh sáng: preset ánh sáng shot (key/rim/khí quyển, mặt trời thấp), light group cho shot hero (≥ 64 spp; F4 8 spp không hợp).
- Trôi nhận dạng qua Qwen-Edit/H3: ref model đã duyệt, seed cố định, denoise theo vùng; đo bằng 7.3.

## 6. FX & Environment Library (M3)
Ba loại kỹ thuật, không chung một khuôn:
- **A – GN không trạng thái** (bụi, lá bay theo gió, tàn lửa, sương tấm): hàm của (t, seed), không cache, tất định. Làm trước.
- **B – GN Simulation Zone** (lá rơi chạm đất, tàn va chạm): bake, cache, chính sách vòng đời.
- **C – solver gốc** (Mantaflow lửa/khói – CPU, cache 0,65–3,4 GB; vải; groom động): gắn asset/rig; lửa trại ưu tiên thư
  viện VDB bake một lần rồi dùng lại.

Mỗi preset có `preset.json`: schema tham số (đơn vị, khoảng), phụ thuộc, `seed`, quy ước toạ độ (Z lên, mét, `world|camera`),
profile `preview`/`production`, cache (`none|bake`, dung lượng ước), kiểm tra (chớp – ID ổn định; motion blur – unwrap; VRAM
ước để khai `--light --vram`), ảnh tham chiếu đã duyệt. Node group sinh từ **builder Python** (tất định, review được như mã),
`.blend` thư viện là đầu ra build ở `out/_lib/`, không commit binary. Từ vựng tham số thống nhất với FX 2.5D của
`tools/compose/` (`embers.js`, `smoke.js`, `fire.js`, `mist.js`, `cloth.js`).
Environment library: DEM (geo), kitbash scan CC0, scatter + LOD đường bay, nước, trời/tod, thẻ matte – gom từ thu hoạch.

## 7. V2-C Visual Intelligence

### 7.1 Nguyên tắc
Bằng chứng trước, ý kiến sau. Critic là agent **độc lập** (như `film-reviewer`: chỉ thấy sản phẩm + bằng chứng, không thấy
quá trình), đầu ra là **danh sách phát hiện có cấu trúc**, không phải điểm. Người duyệt cuối ở mọi cổng.

### 7.2 Thành phần
| Thành phần | Có sẵn | Mới |
|---|---|---|
| Bằng chứng số | SSIM, flicker (`benchmetrics`), IoU bóng (`meshcheck`), drift bảng màu (`styleframes compare`), motion-check, mesh report, check flycam (#119) | `tools/critic/evidence.py`: gom thành một `evidence.json` theo shot/asset |
| Critic đa phương thức | – | agent `film-critic`: đọc khung + `evidence.json` + concept/style frame đã duyệt → `findings.json` (`frame`, `bbox`, `loại`, `mức`, `bằng chứng` (tham chiếu số đo), `đề xuất sửa có mục tiêu`, `độ tin`) |
| Sửa có mục tiêu | `hybrid.py` vòng edit, `qwen-edit` | ánh xạ loại phát hiện → công cụ sửa (ví dụ giãn khớp → weight; trôi nhận dạng → denoise vùng + ref) |
| Failure DB | RUNBOOK, BACKLOG, NOTES rải rác | `failures.jsonl` (mục 3.2), mỗi mục có kiểm tra tự động nếu có |
| Knowledge base | CLAUDE.md, skill references, memory | `docs/knowledge/` + `KNOWLEDGE.md` dự án |
| Cổng người | G1–G4, `hybrid approve`, review web | trang review hiện `findings.json` cạnh ảnh; chủ lab đánh dấu đúng/sai → dữ liệu hiệu chỉnh critic |

### 7.3 Hiệu chỉnh critic bằng lịch sử V1
V1 có sẵn **tập nhãn thật**: các lời duyệt/bác của chủ lab kèm ảnh (ví dụ model bị bác vì "nhìn như robot, lông sắc nhọn",
tóc "giống rễ cây", khung khoá được chọn là tốt nhất). Dựng tập đánh giá từ đó (dữ liệu dự án, Drive) và đo critic: tỉ lệ
bắt được lỗi chủ lab đã nêu, tỉ lệ báo động giả trên ảnh đã duyệt. Critic chỉ được dùng làm cổng tự động khi đạt ngưỡng
chủ lab chấp nhận; trước đó chỉ là gợi ý. Embedding nhận dạng: ưu tiên model đã có trên máy (Comfy `clip_vision` 1,1 GB) –
model mới (DINOv2…) phải hỏi trước.

## 8. Benchmark

**Độ dài chuẩn (chủ lab, 2026-12-01): mọi video benchmark 5 giây = 120 khung @ 24 fps.** Ước theo s/khung của flycam cũ, ở
1080p: F4 ~5 phút, R0 ~30 phút mỗi biến thể; EXR đầy đủ 20–40 MB/khung → 2,4–4,8 GB mỗi biến thể (vừa ổ D: nếu xoá EXR
sau khi đo). Resume kiểm bằng cách tắt ngang ở khoảng khung 60; pipeline theo đoạn kiểm bằng 4 đoạn × 30 khung. Số đo
1008 khung dưới đây là mốc lịch sử, quy về s/khung để so.

### 8.0 Cảnh benchmark chuẩn `bench-v2` (chủ lab chọn 2026-12-01: dựng mới, CC0)
Thay cảnh flycam đã xoá. Nằm trong repo (`tools/blender/bench/`), dựng **hoàn toàn bằng mã + asset có sẵn** (preset thủ
tục của `presets.py`, `rigs/`, node hair của Blender, HDRI studio đi kèm Blender – Poly Haven CC0): **không tải gì**,
không giấy phép phải ghi thêm, tất định (cùng seed → cùng cảnh). 120 khung, 24 fps.
- Hai cỡ: `ci` (64×36, 3 khung, chạy trong test không GPU bằng Blender giả / bỏ qua khi không có Blender) và `lab` (1920×1080).
- Ba mức tải instance chọn bằng tham số: `S` ~10k, `M` ~100k, `L` ~300k (gần cảnh flycam cũ 286k) để đo sàn sync.
- Thành phần, mỗi cái bật/tắt được để làm ablation: địa hình + núi xa, nước, đá, scatter GN (thông, cỏ) có LOD đường bay,
  hộp sương thể tích (`cheap|final`) + sương compositor, một sinh vật có rig từ `rigs/` (serpent hoặc wing) chạy action và
  có hair curves, máy quay di chuyển với motion blur + DOF, ba nhóm đèn (mặt trời, fill, rim) để làm light group, vật
  phát sáng (chỗ cho FX loại A), một vật có alpha (thẻ matte) để kiểm premultiplied alpha.
- Đầu ra mốc: `render.json` của từng preset, bảng s/khung, VRAM đỉnh, MB/khung PNG và EXR, SSIM/flicker so `final`.
- Không thay số đo cũ: so V1 ↔ V2 chỉ trên `bench-v2` (đo lại mốc V1 = preset hiện tại trên chính cảnh này).

### 8.1 Engineering – flycam2 v07 (mốc lịch sử)
1008 khung, 286k instance. Mốc: R0 15,2 s/khung (255 phút), F4 2,56 s/khung (43 phút, SSIM 0,887, flicker ×1,28), EEVEE
1,81 s/khung, sàn sync 1,1–1,7 s/khung, sương thể tích 68 % khung. Thêm: dung lượng EXR theo codec × bộ pass, thời gian
ghi EXR, chi phí mỗi view layer thêm, resume sau khi tắt ngang.
Cảnh nhỏ thủ tục chỉ dùng asset CC0 vào repo cho CI (cảnh flycam là dữ liệu dự án).
**Cập nhật 2026-12-01 sau khi dọn SHK:** `.blend` flycam2 v07 và heightfield đã bị xoá (chỉ còn `path_v07.json` và số đo
dạng chữ). Số đo trên thành mốc lịch sử, không đo lại được trên cùng cảnh. Chủ lab chọn dựng cảnh CC0 mới (8.0); các
`.blend` trong `out/_review_views/` sẽ bị xoá.

### 8.2 Cinematic – Chúc Long
Đầu vào: demo Chúc Long v2 làm mốc V1. **Media local đã xoá 2026-12-01** (dự án SHK tạm dừng, chủ lab chấp nhận mất
`.blend`, video 15 s, bản H3): mốc V1 phải dựng lại từ script `projects/son-hai-kinh/demo-chuc-long-v2/` (còn giữ). Lưu ý: DESIGN.md ghi hai tỉ lệ rig khác
nhau (×12 và ×5) – kiểm lại trong script trước khi lấy số. Chúc Long chưa từng qua phôi TRELLIS/Hunyuan, chưa có mặt điêu
khắc → đây là lần đầu ghép chuyển động đã được khen với phôi sinh.

| # | Bài | So sánh | Số đo | Chủ lab xem |
|---|---|---|---|---|
| 1 | Hình khối & giải phẫu | V1 SDF vs phôi TRELLIS vs Hunyuan hi | IoU bóng so concept, đếm sai số bộ phận | turntable |
| 2 | High-poly vs production mesh | phôi 950k vs LOD 200k vs retopo | giãn khi gập, thời gian render, VRAM | cận khớp |
| 3 | PBR, shader, micro-detail | texture phôi vs vảy thủ tục vs bake | cận 85 mm, s/khung | ảnh tĩnh |
| 4 | Cận cực đại (mắt, vảy, miệng) | 3 cách trên | độ nét, nhiễu, lỗi texture | ảnh tĩnh |
| 5 | Groom (bờm, râu) | V1 khối vs hair curves vs curves + động | đếm sợi, s/khung, lỗi xuyên | clip 3 s |
| 6 | Rig & chuyển động thủ tục | rig V1 vs rigs/ + bodypath | motion-check (trượt, kink, pop, giãn) | motion test |
| 7 | Ánh sáng điện ảnh | preset vs light group | luma/contrast, s/khung | 3 khung |
| 8 | FX & không khí | 4 backend sương + 1 FX loại A | SSIM so full, s/khung | clip |
| 9 | Shot 5 s (120 khung) | backend A vs B vs C | toàn bộ tiêu chí 5.1 | xem mù A/B |
| 10 | Liên tục nhiều góc máy | 3 góc cùng hành động | drift nhận dạng giữa góc, khớp ánh sáng | ghép thử |

Mỗi bài có: hợp đồng agent kèm luật dừng (trần thời gian, ≤ 2 vòng sửa, phiên bản mới chỉ cho lỗi có tên), ngân sách GPU,
kết quả ghi về failure DB/knowledge base. Không sản xuất phim dài trong giai đoạn nghiên cứu.

## 9. Đề xuất schema (cộng thêm, `docs/CONVENTIONS.md`)
`shot3d.json` vẫn `version: 1`; spec cũ hợp lệ nguyên vẹn; khoá mới đều tuỳ chọn (`spec.py TOP_KEYS` thêm):
```json
{
  "render":  {"profile": "cycles-fast", "device": "optix"},
  "outputs": {"png_passes": ["depth", "mask"],
              "exr": {"layers": ["combined", "depth", "mist", "crypto_object", "emission"], "codec": "zip"},
              "lifecycle": "purge-after-encode"},
  "light_groups": {"key": ["sun"], "fill": ["fill_*"], "world": true},
  "atmosphere": {"backend": "hybrid-local", "far": {"comp": "mist_comp"}, "local": [{"box": [...], "density": 0.014}]},
  "fx": [{"preset": "dust", "version": 1, "seed": 7, "space": "world", "params": {}}]
}
```
`passes` cũ giữ nghĩa cũ (PNG). `render.json` thêm khoá ở mục 2.1. CONVENTIONS §2 thêm `renders3d/s<NN>/exr/`, `comp.json`,
`evidence.json`, `findings.json`; §4 thêm vòng đời lưu trữ. Mỗi thay đổi kèm `check_episode` và `tests/test_docs.py`.

## 10. Giới hạn kỹ thuật và phần cứng
| Giới hạn | Số | Hệ quả |
|---|---|---|
| VRAM 16 GB, nền ~7,5 GB khi có app khác + GUI Blender | cảnh flycam đỉnh 12,2 GB | việc nặng cần đóng GUI; TRELLIS +8 GB, Hunyuan hi 9,8 GB |
| Một việc GPU nặng một lúc | P6 GPU util trung bình 19 % (nghẽn sync CPU) | cơ hội: việc nhẹ song song (slot 2) khi render nghẽn CPU |
| Đĩa | D: 53 GB trống sau dọn SHK (2026-12-01); C: 75 GB (không cho đầu ra dài) | đủ cho benchmark 5 s (≤ 4,8 GB EXR/biến thể) nếu xoá EXR sau khi đo; shot dài ở M5 trở lên mới cần ổ ≥ 250 GB |
| Ổn định driver | 2 BSOD (spconv sm_120), TDR khi job dài | `cuda_check`, `gpu_health`; không chạy extension CUDA < 12.8 |
| Cycles | Vector pass tắt khi motion blur bật; Depth nhiễu với mblur/DOF; light group không qua denoiser chính | chọn pass theo profile; Mist pass cho sương |
| H3 | 711 GPU s / 5,17 s ở 1344×768 7:4, lưới 17k+5 khung | pass Blender không khớp hình học sau H3 |
| Qwen-Edit | ~30 s/ảnh; không nhất quán qua khung | chỉ khung khoá |
| Blender 5.3 Python | OIIO 3.1, OpenEXR 3.4, numpy 2.3, OCIO | backend EXR không cần cài thêm |
| Lưu trữ đám mây | Drive chỉ chữ + gói | media đã duyệt cần đích sao lưu |

## 11. Milestone, nghiệm thu, issue đề xuất
R = nghiên cứu (đầu ra là báo cáo + số đo + khuyến nghị), I = triển khai (đầu ra là mã + test + tài liệu).
M0 và M1 là nền; M2-A/B/C song song theo tài nguyên GPU; M3 cần M2-A (pass) + M2-B (lookdev); M4 cần M2 + critic M2-C; M5 cuối.

```
M0 ──► M1 ──┬─► M2-A ──┬─► M3 ──┐
            ├─► M2-B ──┤        ├─► M4 ──► M5
            └─► M2-C ──┴────────┘
```

### M0 Preserve & Harvest
| Issue đề xuất | Loại | Nghiệm thu |
|---|---|---|
| ~~V2-01 Sao lưu media không thay được~~ | – | BỎ: chủ lab chọn xoá dữ liệu SHK local không sao lưu (2026-12-01) |
| V2-06 Cảnh benchmark `bench-v2` thủ tục CC0 (8.0) | I | cỡ `ci` chạy trong test; cỡ `lab` 120 khung đo đủ preset; không tải gì; cùng seed → cùng byte |
| V2-07 Kiểm dựng lại mốc Chúc Long V1 từ script | R | `demo-chuc-long-v2/*.py` chạy lại được (hoặc danh sách asset thiếu); clip mốc 5 s |
| V2-02 Inventory dữ liệu V1 có phân loại | R | manifest `out/<p>/_inventory/` mỗi thư mục lớn: loại, tạo lại từ đâu, đã duyệt bởi ai/khi nào |
| V2-03 Thu hoạch tri thức: rules, failures, benchmarks, refs | R | `docs/knowledge/` (chung) + `KNOWLEDGE.md` dự án; mỗi mục có nguồn; ≥ 40 failure, ≥ 30 rule |
| V2-04 Danh mục code ứng viên vào lõi, đối chiếu round 4 | R | bảng ứng viên → issue I riêng; không trùng module round 4 |
| V2-05 Nghiệm thu round 4 trên máy thật (#122) | R+I | bench F4/eevee-fast/playblast khớp `measured` ±10 %; motion-check/auto-rig chạy thật; lỗi → issue |

### M1 Production Foundation
| Issue | Loại | Nghiệm thu |
|---|---|---|
| V2-10 GPU guard: bỏ CPU fallback (#115) | I | không GPU → thoát 2, không lấy khoá; `render.json.device` là GPU thật; test giả lập |
| V2-11 Storage guard + `storage.py` (inventory, preflight, lifecycle, không xoá) | I | render ước vượt chỗ trống → từ chối trước khi chạy; đầu ra dài trên C: → từ chối; `plan-clean` chỉ in |
| V2-12 Resume + segment (`tools/jobs/`, #120) | I | tắt ngang ở khung N → `--resume` cho kết quả cùng byte với lần chạy liền; spec/profile lệch → từ chối |
| V2-13 Profile: chốt `render_presets` + `device` + `outputs` | I | mọi preset có `measured` thật; không preset nào chạy CPU |
| V2-14 Test vàng V1 + CI bench nhỏ | I | demo spec cũ → PNG/MP4 cùng byte; cảnh CC0 trong repo |

### M2-A Render & Compositing Research
| Issue | Loại | Nghiệm thu |
|---|---|---|
| V2-20 Bench EXR: codec × pass × thời gian ghi | R | bảng MB/khung, s/khung thêm, trên flycam + một shot sinh vật |
| V2-21 Pass Contract v2 + EXR opt-in + adapter aux (#113) | I | test vàng không đổi; validator kênh; `mist_comp`/`grade_thuymac` chạy trên adapter ra kết quả như cũ |
| V2-22 Màu: linear vs display, premultiplied, OCIO | R | grade linear tái tạo sf v2 trong ngưỡng `styleframes compare` (hoặc kết luận không được, có số) |
| V2-23 Khớp pass: mblur/DOF/upscale F4/Cryptomatte instance/sau Qwen/H3 | R | IoU mặt nạ và lệch biên (px) theo từng trường hợp; luật khi nào dùng được pass |
| V2-24 Compositing API (`comp.json`, backend numpy/blender/oiio) | I | `numpy` = kết quả cũ cùng byte; `blender` lệch ≤ ngưỡng đo được |
| V2-25 Không khí 4 backend (gồm hybrid-local) | R+I | bảng chất lượng/hiệu suất 3 loại shot; mặc định theo loại shot, chủ lab duyệt |
| V2-26 Light groups / view layer FX | R | chi phí mỗi layer; độ nhiễu light group theo spp; luật dùng |

### M2-B Creature & Cinematic Quality Research (benchmark Chúc Long)
| Issue | Loại | Nghiệm thu |
|---|---|---|
| V2-30 Chuẩn bị benchmark Chúc Long (mốc V1, tỉ lệ rig, test card) | R | 10 test card có đầu vào, biến thể, số đo, ngân sách |
| V2-31 Bài 1–4: phôi, topology, PBR/micro-detail, cận cực đại | R | bảng số + ảnh; chủ lab xếp hạng |
| V2-32 Bài 5: groom (tĩnh + động) | R | đếm sợi, s/khung, xuyên; khả thi mô phỏng trên 5.3 |
| V2-33 Bài 6: rig, va chạm, rig mặt tối thiểu | R | motion-check đạt ngưỡng; clip diễn xuất 3 s |
| V2-34 Bài 7: ánh sáng điện ảnh + preset | R | 3 khung, preset đề xuất |
| V2-35 Trôi nhận dạng qua Qwen-Edit/H3 | R | số đo drift (7.3) trên ≥ 3 clip; luật ref/seed/denoise |

### M2-C Visual Intelligence Research
| Issue | Loại | Nghiệm thu |
|---|---|---|
| V2-40 Tập nhãn từ lịch sử duyệt V1 | R | ≥ 30 mẫu duyệt/bác có ảnh + lời chủ lab (dữ liệu dự án) |
| V2-41 `evidence.json` (gom số đo có sẵn) | I | một lệnh cho shot/asset; không GPU |
| V2-42 Agent `film-critic` + `findings.json` | I | chạy trên tập nhãn: báo cáo recall/false-positive; không xuất điểm tổng |
| V2-43 Failure DB + kiểm tra tự động liên kết | I | mỗi failure có `check` hoặc ghi "chỉ mắt" |
| V2-44 Review web hiện findings + chủ lab đánh dấu | I | đánh dấu đúng/sai lưu lại làm dữ liệu hiệu chỉnh |

### M3 Reusable FX & Environment Library
V2-50 FX loại A (bụi, lá gió, tàn lửa) · V2-51 loại B (lá rơi, tàn va chạm) · V2-52 loại C (lửa trại VDB, vải) ·
V2-53 Environment library (DEM, kitbash, scatter, nước, tod, thẻ matte). Nghiệm thu mỗi preset: chạy tất định (cùng seed →
cùng byte), chớp ≤ ngưỡng, VRAM khai báo đúng, ảnh tham chiếu được chủ lab duyệt.

### M4 Production Backend Comparison
V2-60 So sánh A/B/C trên 3 loại shot (sinh vật cận, sinh vật trong bối cảnh rộng, flycam) theo 10 tiêu chí 5.1 → **luật
chọn backend** được chủ lab duyệt, ghi vào knowledge base và `film-pipeline`.

### M5 Cinematic Proof of Concept
V2-70 Hai đến ba shot 5 s ở chất lượng cao nhất đạt được, mỗi shot qua critic + cổng chủ lab, kèm báo cáo giới hạn thật
của từng công cụ (Claude, Blender, TRELLIS, Hunyuan, Qwen, H3).

### Issue có sẵn được gộp
#115 → V2-10 · #120 → V2-12 · #113 → V2-21 · #110 → V2-25 · #119, #118, #121 → M1/M3 (kiểm flycam, hiện/ẩn sinh vật, grade
đêm) · #114 → V2-23/V2-35 · #85 → V2-01 · #99 (còn thư mục lạc `D:` trong checkout) → V2-11 · #122 → V2-05.

## 12. Cần chủ lab duyệt trước khi triển khai
1. **Đích lưu trữ & sao lưu** (không còn chặn giai đoạn nghiên cứu: benchmark 5 s vừa 53 GB; chỉ cần cho shot dài): ổ làm việc mới ≥ 250 GB (lý tưởng NVMe 1 TB) và đích sao lưu cho ~15–20 GB
   không thay được; hoặc giải phóng chỗ (SteamLibrary 177 GB là việc riêng của chủ lab; ~20–25 GB tái tạo được trong `out/`
   chỉ dọn theo danh sách được duyệt).
2. Thay đổi hành vi V1: bỏ lùi về CPU; thêm khoá spec; `render.json` thêm khoá; adapter aux.
3. Ranh giới repo ↔ Drive của knowledge base (3.3).
4. Thứ tự tài nguyên GPU giữa M2-A/B/C (một GPU): đề xuất xen kẽ theo ngày, M2-B ưu tiên khi có lịch duyệt của chủ lab.
5. Tạo các issue V2-01…V2-70 trên GitHub (sau khi duyệt bản này).
6. Âm thanh / lời bình / chữ (thiếu hụt của bản V1 cuối, 1.6): đưa vào V2 hay để sau.
