# bench-v2 – cảnh benchmark chuẩn của lab (issue #127, spec V2 mục 8.0)

Thay cảnh flycam2 v07 đã xoá. Dựng **hoàn toàn bằng mã + thứ có sẵn trong repo và trong Blender**, không tải gì, không
giấy phép phải ghi thêm, tất định theo seed. Mốc V1 ↔ V2 từ nay chỉ so trên cảnh này.

## Dựng cảnh

```bash
python tools/blender/blender.py bench-scene --out <thư mục> [--size ci|lab] [--load S|M|L] [--seed 7] \
    [--without a,b | --only a,b] [--mist final|cheap|compositor|none] [--lod path|camera|off] [--samples 64] [--hdri sunrise] [--dry-run]
```

- CPU, không render, không giữ khoá GPU; ~1 s (S/M) đến 1,5 s (L) trên máy chủ lab. `--out` phải trống (không ghi đè).
- Đầu ra: `bench-v2_<load>_<size>_s<seed>[_no-…][_mist-…].blend` + `.json` cùng tên (manifest: config, số điểm scatter,
  số instance đếm lại từ depsgraph, số sợi tóc, digest từng object, sha256 của .blend) + `config.json` (byte chuẩn của
  config) + `camera_path.json` (định dạng `keyframes` của `lodpath.py`, dùng cho `lod-check --camera-path`).
- Mã: `tools/blender/bench/benchspec.py` (thuần stdlib: config, kiểm, fingerprint, đường máy quay),
  `bench/terrain.py` (numpy: địa hình, điểm scatter bằng hash đếm splitmix64 – không phụ thuộc phiên bản numpy),
  `bench/scene_bpy.py` (trong Blender), `tools/blender/benchcli.py` (lệnh). Test: `tests/test_bench_v2.py`.

| Cỡ | Khung | Kích thước | Dùng |
|---|---|---|---|
| `ci` | 3 (của dòng thời gian 120) | 64×36 | test (dựng thật khi có Blender, tự bỏ qua khi không) |
| `lab` | 120 @ 24 fps (5 s) | 1920×1080 | đo mốc |

| Tải | thông | cỏ | đá vụn | tổng instance |
|---|---|---|---|---|
| `S` | 1 200 | 8 400 | 400 | 10 000 |
| `M` | 9 000 | 88 000 | 3 000 | 100 000 |
| `L` | 24 000 | 268 000 | 8 000 | 300 000 (≈ flycam cũ 286k) |

### Nội dung (mỗi thành phần tắt được bằng `--without`)
- `terrain`: thung lũng sông 900 × 1 720 m (heightfield 320 cột ở `lab`), lòng sông −1,5 m, vách thung lũng ~70–190 m;
  `mountains`: dãy núi xa (`presets.mountains`, rộng 2,6 km, cao 270 m) cuối thung lũng; `water`: mặt nước phẳng z = 0
  (Principled nhám 0,04, bump nhiễu); `rocks`: cụm đá lớn (`presets.rocks`) cạnh sinh vật.
- Scatter GN (`pines`, `grass`, `stones`; bí danh `scatter`): điểm đặt sẵn trong Python (đúng số lượng, trên bờ, trên mặt
  nước ≥ 0,25 m), modifier GN Instance on Points chọn bản `hi`/`lo` theo khoảng cách máy quay (Object Info camera +
  một nút DISTANCE), rồi **đóng băng theo cả đường bay** bằng `lodpath.add_path_lod` khi dựng (`--lod path`, mặc định;
  `camera` = để `blendscene.py` tự đóng băng lúc render; `off` = toàn `hi`). Màu từng instance theo thuộc tính ổn định
  `tint_rand` (Attribute kiểu Instancer), xoay `rot_z`, cỡ `scale`.
- `creature`: rắn `rigs/serpent.py` (24 xương, B-spline + Preserve Volume) ×3 = dài 12 m, action `bench_undulate`
  (sóng chạy đầu → đuôi, chu kỳ 2 s, 120 khung) + trườn 3 m; `hair`: hair curves từ node asset của Blender
  (Generate Hair Curves → Deform Curves on Surface → Frizz → Set Hair Curve Profile), ~6 900 sợi × 8 điểm ở `lab`,
  bám theo da đã skin (rest position + UV dọc thân).
- Máy quay: bay 70 m dọc sông, ease sin, hạ 8,5 → 6 m, zoom 30 → 42 mm, luôn nhắm sinh vật; `dof` (f/2.8, tiêu cự
  key từng khung = khoảng cách tới điểm nhắm), `motion_blur` (màn trập 0,5).
- Đèn (`lights`): `sun` (mặt trời ấm, góc 1,5°), `fill` (mặt trời lạnh yếu, không bóng), `rim` (area 8 kW sau sinh vật,
  ẩn khỏi phản chiếu) – mỗi đèn một light group, trời là group `sky`; `emissive`: quả cầu phát sáng (group `fx`, chỗ cho
  FX loại A); `card`: thẻ matte có alpha thủ tục (kiểm premultiplied alpha).
- Trời: HDRI CC0 `sunrise.exr` trong `datafiles/studiolights/world/` của Blender (Poly Haven, Greg Zaal), **đóng gói vào
  .blend**. Sương: hộp `mist.py` `final` (MIS + nhiễu) 2,6 × 2,1 km × 540 m, mật độ 0,0007, giảm theo độ cao 140 m;
  preset nhanh tự đổi sang `cheap` lúc render; `--mist compositor` = Mist pass.
- File được soạn sẵn là tham chiếu `final` của `blender.py bench`: Cycles, 64 spp, adaptive 0,02, OIDN, AgX Medium High
  Contrast, motion blur, DOF, persistent data.

### Tất định
Cùng tham số → cùng byte `config.json` và cùng `digest` của manifest (đỉnh mesh làm tròn 1e-4, thuộc tính điểm, key
action và máy quay của mọi object). File `.blend` **không** trùng byte giữa hai lần dựng (Blender ghi đường dẫn file và
dữ liệu theo phiên) – so cảnh bằng `digest`, không bằng sha256 của .blend. `digest` phủ hình học, thuộc tính điểm và
animation; vật liệu không nằm trong digest (đổi shader không đổi digest).

## Đo mốc

```bash
set FILM_BLENDER_DEVICE=OPTIX
python tools/blender/blender.py bench --scene <dir>/bench-v2_M_lab_s7.blend --presets cycles-fast,cycles-fast2,eevee-fast --out <bench dir>
python tools/blender/blender.py render --scene <dir>/bench-v2_M_lab_s7.blend --preset cycles-fast --out <render dir>
```

## Số đo mốc V1 trên bench-v2 (2026-12-01)

Máy chủ lab: Windows 11, RTX 5070 Ti 16 GB, Blender 5.3.0, Cycles **OptiX** (`FILM_BLENDER_DEVICE=OPTIX`; mọi
`render.json` ghi `OPTIX: NVIDIA GeForce RTX 5070 Ti`), preset của `render_presets.json` như trên `main` 2026-12-01,
`blender.py bench` mặc định (24 khung rải + 4 khung liên tiếp 59–62 của 120; SSIM, flicker so `final`). Cảnh
`bench-v2_<M|L>_lab_s7` (seed 7, mọi thành phần bật, mist `final`, LOD `path`, 64 spp).

| Tải | Preset | Khung render | s/khung (ổn định) | khung đầu | phút / 120 khung | SSIM | flicker × | MB/khung PNG | kết luận |
|---|---|---|---|---|---|---|---|---|---|
| M 100k | `final` | 1920×1080 | **7,04** | 8,0 | 14,1 | 1 | 1 | 2,36 | tham chiếu |
| M 100k | `cycles-fast` | 1280×720 | **2,05** | 2,9 | 4,1 | 0,950 | 1,39 | 2,77 | trượt (flicker > 1,35) |
| M 100k | `eevee-fast` | 1920×1080 | **0,405** | 1,3 (4,3 lần đầu: biên dịch shader) | 0,8 | 0,893 | 1,06 | 6,23 | đạt → `picked` |
| L 300k | `final` | 1920×1080 | **8,21** | 9,3 | 16,4 | 1 | 1 | 2,48 | tham chiếu |
| L 300k | `cycles-fast` | 1280×720 | **3,21** | 4,2 | 6,4 | 0,940 | 1,36 | 2,77 | trượt (flicker) |
| L 300k | `eevee-fast` | 1920×1080 | **0,94** | 2,4 | 1,9 | 0,843 | 1,20 | 6,23 | trượt (SSIM < 0,85) |

- Lặp lại: bench M chạy hai lần (v01, v02) lệch 2–6 % s/khung, SSIM/flicker trùng tới 3 chữ số.
- VRAM: `bench.json` ghi đỉnh **cả card** (`nvidia-smi memory.used`) 4,5–4,8 GB với nền ~2,3 GB khi rảnh; đếm riêng tiến
  trình (bộ đếm Windows `GPU Process Memory\Dedicated Usage`) Blender đỉnh **2,5 GB** (bench L), 2,3 GB (render M
  `cycles-fast`), 0,5 GB (playblast).
- MB/khung phụ thuộc nén PNG của preset (`final` giữ nén 15 của file; `cycles-fast`/`eevee-fast` nén 1): không phải
  thước đo nội dung.
- Render đủ 120 khung, M, `cycles-fast` (`render --scene … --preset cycles-fast --no-mp4`): **254,8 s** render (2,12 s/khung,
  khung đầu 2,9 s), 261 s cả lệnh, 120 PNG 720p = 332 MB. Máy **không có ffmpeg** trên PATH (cũng không `FILM_FFMPEG`) nên
  `render --preset cycles-fast` có mp4 bị từ chối (cần ffmpeg để Lanczos + unsharp lên 1080p); đo thay bằng bộ mã hoá
  của Blender (`scene.encode_mp4`, H.264): 120 khung 1,5 s (720p), 1,8 s (VSE kéo lên 1080p, không unsharp).
- `playblast` (Workbench, 960×540) M: 0,29 s/khung, 36,7 s render, 43 s cả lệnh, có `beauty.mp4` (bộ mã hoá Blender).
- Dựng cảnh (`bench-scene`, CPU): S 0,9 s · M 1,0 s · L 1,4–1,7 s; `.blend` 7,2 / 9,1 / 13,5 MB (nén, HDRI đóng gói).

### Tranh chấp VRAM (lần đo hỏng, giữ làm bằng chứng)
Lần bench L đầu (v01) chạy lúc một server ComfyUI **rảnh** (không giữ khoá GPU) còn giữ **10,8 GB** model trong VRAM
(+ NVIDIA Overlay 2,9 GB): Blender chỉ được 2,1 GB VRAM riêng, phần còn lại tràn sang bộ nhớ dùng chung →
`final` **53 s/khung** thay vì 8,2 (×6,5), card 14,7/16,3 GB. Đã dừng lần đó (4/28 khung) và đo lại trong một khoá
`gpu_run.py` có `comfy.py free` trước (ComfyUI còn 0,4 GB). Bài học: s/khung chỉ có giá trị khi ghi kèm VRAM rảnh lúc
bắt đầu; khoá GPU không bảo vệ khỏi VRAM bị chiếm bởi tiến trình không giữ khoá.

### So với mốc lịch sử flycam2 v07 (không cùng cảnh: chỉ để định cỡ)
| Preset | flycam2 v07 (286k inst, 1008 khung, 2026-11-30) | bench-v2 L (300k) | bench-v2 M (100k) |
|---|---|---|---|
| `final` (R0) | 15,2 s/khung (sample của file .blend cũ) | 8,21 (64 spp) | 7,04 |
| `cycles-fast` (F4) | 2,56 s/khung, SSIM 0,887, flicker ×1,28 | 3,21, SSIM 0,940, ×1,36 | 2,05, SSIM 0,950, ×1,39 |
| `eevee-fast` | 1,81 s/khung | 0,94 | 0,405 |

Khác nhau đáng kể: flycam có hộp sương 90 km, LOD từng khung (đã sửa sau), heightfield lớn; bench-v2 có sinh vật có lông,
nước phản chiếu, DOF. Từ nay so V1 ↔ V2 chỉ trên bench-v2 với cùng tải và seed.

### Nhận xét cho V2
- Luật chọn của `bench` (SSIM ≥ 0,85, flicker ≤ 1,35×): trên bench-v2 `cycles-fast` trượt vì flicker ở cả M và L
  (8 spp + OIDN trên cỏ/tóc chuyển động), `eevee-fast` đạt ở M nhưng trượt SSIM ở L.
- SSIM toàn khung **không thấy lỗi cục bộ**: bản đầu, tóc sinh vật dùng Principled Hair BSDF render **đen** trong EEVEE
  mà `eevee-fast` vẫn SSIM 0,891 và được chọn (sau sửa: 0,893). Cần SSIM theo vùng/mask chủ thể (critic V2-C).
- `lodpath.py` đổi `transform_space` ORIGINAL → RELATIVE trên `main` (#150) sau các lần đo này: host scatter của
  bench-v2 có biến đổi đơn vị (đặt ở gốc toạ độ) nên LOD đóng băng không đổi; không cần đo lại.

Dữ liệu thô (không commit): `out/_v2-lab/bench/` – `bench_M_v01`, `bench_M_v02`, `bench_L_v02` (`bench.json`, `bench.txt`,
`sheet.png`), `bench_L_v01` (hỏng, tranh chấp VRAM), `render_M_cf_v01`, `playblast_M_v01`, `run_rest_v01.log`,
`PROGRESS.md`.

## Preset V2 trên bench-v2 (agent profiles: #130, #155, #159, #164 – 2026-12-01)

### Hợp đồng preset (#130)
- Mỗi preset của `tools/blender/render_presets.json` có `device` (`optix` | `cuda`, **không có giá trị CPU**;
  `FILM_BLENDER_DEVICE` nếu đặt vẫn thắng để chẩn đoán, `gpudevice.py` vẫn từ chối CPU) và `outputs`
  (`{"beauty": "png8" | "png16"}`; `exr16`/`exr32` để dành cho EXR opt-in sau, `validate` từ chối khi chưa làm).
- `render.json` (blendscene.py và scene.py, cả `--scene-mode`) ghi `profile` + `profile_sha256` (sha256 của preset đã
  gộp `base`, bỏ `note`/`measured`: cùng hash = cùng thiết lập render) và `denoising_use_gpu`.
- `measured` = số `blender.py bench` trên bench-v2 (`{date, machine, scene, "M": {...}, "L": {...}}`); số flycam
  2026-11-30 giữ dưới `measured_v1_flycam`.
- `bench --presets-file F.json` / `blendscene.py --presets-file`: thử preset ngoài file của repo (ablation);
  `render.json` ghi `profile_file`.

### Vì sao `cycles-fast` nhấp nháy trên bench-v2: ablation (M, 28 khung bench, so `final` của `bench_M_v02`)
Mỗi dòng đổi **một** thứ so với `cycles-fast` (dữ liệu: `out/_v2-lab/profiles/abl_M/metrics.json`).

| Biến thể | s/khung | SSIM | SSIM chủ thể | flicker × | flicker chủ thể × |
|---|---|---|---|---|---|
| `cycles-fast` (đối chứng) | 2,13 | 0,950 | 0,903 | **1,389** | 1,36 |
| `use_light_tree: true` | 2,15 | 0,965 | 0,944 | **1,239** | 1,14 |
| 16 spp | 2,35 | 0,963 | 0,909 | 1,303 | 1,37 |
| 32 spp | 2,60 | 0,973 | 0,925 | 1,190 | 1,31 |
| 1080p, không upscale | 4,20 | 0,968 | 0,920 | 1,303 | 1,51 |
| mist `keep` (volume final của file) | 2,16 | 0,954 | 0,904 | 1,356 | 1,47 |
| seed động (`use_animated_seed`) | 2,14 | 0,950 | 0,901 | 1,464 | 1,44 |
| không motion blur | 1,92 | 0,944 | 0,901 | 1,524 | 1,66 |
| bounces mặc định / volume step 1 / adaptive 0,01 / `auto_scrambling_distance` tắt | 2,10–2,26 | 0,950 | 0,903 | 1,389–1,390 | ≈ 1,36 |
| OIDN trên GPU (`denoising_use_gpu`) | **0,96** | 0,950 | 0,903 | 1,385 | 1,37 |
| light tree + 12 spp | 2,23 | 0,971 | 0,954 | 1,194 | 1,02 |
| light tree + 16 spp | 2,33 | 0,975 | 0,961 | 1,168 | 1,03 |
| light tree + OIDN GPU | 0,92 | 0,965 | 0,944 | 1,235 | 1,13 |

- **Nguyên nhân chính: light tree tắt.** Cảnh có mặt trời, đèn fill, area rim 8 kW, quả cầu phát sáng và HDRI: không
  có light tree, 8 spp chọn đèn kém, nhiễu thấp tần OIDN không xoá hết và đổi từng khung trên cỏ/lông. Bật light tree
  không tốn thời gian (2,13 → 2,15 s) mà flicker 1,39 → 1,24, SSIM chủ thể 0,90 → 0,94.
- Thêm mẫu chỉ giúp từng phần (16 spp 1,30; 32 spp 1,19 nhưng +22 % thời gian); 1080p gấp đôi thời gian mà không hơn 16 spp.
- Không phải nguyên nhân: prefilter OIDN (file đã `RGB_ALBEDO_NORMAL` + `ACCURATE`), bounces, bước volume, adaptive,
  scrambling distance (OptiX cho ảnh giống hệt). Seed động và tắt motion blur làm **tệ hơn** (tham chiếu có motion blur,
  seed cố định của file).
- **Khử nhiễu chiếm hơn nửa thời gian khung của `cycles-fast`**: OIDN chạy CPU (`denoising_use_gpu` False trong file
  bench và trong `scene.py`) mất ~1,2 s/khung 720p; trên GPU 2,13 → 0,96 s/khung, số đo ảnh trùng tới 3 chữ số.

### OIDN GPU và tính lặp lại (#159)
Render lại cùng 28 khung hai lần (cùng file, cùng preset, OptiX):

| Khử nhiễu | s/khung | khung trùng byte | pixel khác | sai khác trung bình / tối đa (0–255) |
|---|---|---|---|---|
| OIDN CPU (`cycles-fast`) | 2,13 | 0/28 | 0,08 % | 0,0003 / 9 |
| OIDN GPU | 0,96 | 0/28 | 4,7 % | 0,016 / 14 |
| OIDN GPU + light tree | 0,92 | 0/28 | 4,4 % | 0,015 / 5 |

- Không cách nào lặp lại **byte**: cả OIDN CPU cũng không (render GPU của Cycles có sai khác nhỏ giữa hai lần chạy).
  OIDN GPU khác nhiều pixel hơn nhưng mức sai khác dưới 1/50 mức xám trung bình, SSIM/flicker trùng tới 3 chữ số.
- Kết luận ban đầu: bật OIDN GPU trong preset mới `cycles-fast2`. **Cập nhật 2026-12-01 (#185, chủ lab duyệt):** OIDN GPU
  thành mặc định của `scene.py`/`blendscene.py` cho mọi render Cycles (bench-v2 S 720p: 1,63 → 0,47 s/khung, SSIM 0,9993);
  preset đặt `cycles.denoising_use_gpu` vẫn thắng. `cycles-fast` không đặt khoá này nên nay cũng khử nhiễu GPU – số
  `measured` cũ của nó (OIDN CPU) chậm hơn thực tế. So khớp render dựa trên SSIM/flicker hoặc `digest` cảnh, không dựa trên
  sha256 của PNG.

### Cổng chủ thể của bench (#164)
- `bench --scene` (mặc định `--subject auto`): render tham chiếu thêm một lượt Workbench `mask/NNNN.png` (chủ thể trắng,
  mọi thứ khác – kể cả instance – đen, che khuất giữ nguyên, sương ẩn, không blur; ~6 s cho 28 khung 1080p). `auto` =
  collection `film_subject` / `bench_creature` hoặc object có thuộc tính `film_subject`; không có chủ thể → không cổng.
- Số đo: SSIM trung bình trong mask (nới 2 px ở 640×360) và flicker của các khối 8 px mà mask phủ ≥ 25 %
  (`subject_ssim`, `subject_flicker_ratio`; chủ thể của bench-v2 chỉ ~0,4 % khung ở khung 59–62).
- Cổng mặc định: `--subject-ssim-min 0.80`, `--subject-flicker-max 1.50` (cùng với SSIM ≥ 0,85, flicker ≤ 1,35×).
  shot3d.json: chưa hỗ trợ (`--subject` tên cụ thể bị từ chối; `auto` = không mask).
- Bằng chứng: `eevee-fast` SSIM toàn khung 0,893 (đạt) nhưng **SSIM chủ thể 0,569** – lông vẫn gần đen so với nâu ấm
  của Cycles dù đã có bản EEVEE riêng (`out/_v2-lab/profiles/subject_crops_f104.png`); với vật liệu lông cũ (đen hẳn,
  `scenes/M_blackhair.blend`) 0,891 / 0,493. Các biến thể Cycles: 0,90–0,96.

### Số đo `measured` mới (bench M và L, 2026-12-01, OptiX, cổng chủ thể bật)
`blender.py bench --scene … --presets …` (24 khung rải + 4 liên tiếp 59–62, so `final`); số đã chép vào
`render_presets.json` `measured`. Dữ liệu: `out/_v2-lab/profiles/bench_M_v01`, `bench_L_v01`.

| Tải | Preset | Khung render | s/khung | phút / 120 khung | SSIM | flicker × | SSIM chủ thể | flicker chủ thể × | kết luận |
|---|---|---|---|---|---|---|---|---|---|
| M | `final` | 1920×1080 | 6,98 | 14,0 | 1 | 1 | 1 | 1 | tham chiếu |
| M | `cycles-fast` | 1280×720 | 2,14 | 4,3 | 0,950 | 1,388 | 0,903 | 1,36 | trượt (flicker) |
| M | **`cycles-fast2`** | 1280×720 | **1,08** | **2,2** | 0,975 | 1,165 | 0,961 | 1,04 | **đạt → `picked`** |
| M | `eevee-fast` | 1920×1080 | 0,40 | 0,8 | 0,893 | 1,056 | **0,569** | 0,99 | trượt (chủ thể) |
| M | `playblast-wb` | 1920×1080 | 0,50 | 1,0 | 0,227 | 0,83 | 0,14 | 0,54 | (xem chuyển động, không phải bản cuối) |
| M | `playblast-eevee` | 1920×1080 | 0,36 | 0,7 | 0,826 | 1,363 | 0,537 | 1,04 | (xem chuyển động) |
| M | `cycles-fast-cmist` | 1280×720 | 1,91 | 3,8 | 0,940 | 1,40 | 0,902 | 1,71 | trượt (sương compositor quá mỏng, xem mục 6) |
| L | `final` | 1920×1080 | 8,12 | 16,2 | 1 | 1 | 1 | 1 | tham chiếu |
| L | `cycles-fast` | 1280×720 | 3,12 | 6,2 | 0,940 | 1,364 | 0,892 | 1,64 | trượt |
| L | **`cycles-fast2`** | 1280×720 | **2,17** | **4,3** | 0,972 | 1,144 | 0,955 | 1,07 | **đạt → `picked`** |
| L | `eevee-fast` | 1920×1080 | 0,90 | 1,8 | 0,843 | 1,195 | 0,597 | 1,24 | trượt (SSIM, chủ thể) |

- `cycles-fast` lặp lại số của bench `#127` (M 2,05–2,14 s, flicker 1,39; L 3,12–3,21 s, 1,36): đo ổn định.
- So với mốc flycam lịch sử trong `measured_v1_flycam` (`cycles-fast` 2,56 s/khung, SSIM 0,887, ×1,28): bench-v2 khó hơn
  ở flicker (lông, nước, DOF) nhưng SSIM cao hơn – hai cảnh không so trực tiếp.
- **Khuyến nghị preset mặc định cho shot dài: `cycles-fast2`** – nhanh gấp 2 (M) / 1,4 (L) lần `cycles-fast`, đạt mọi
  cổng ở cả M và L; shot 1008 khung cỡ L ≈ 36 phút (2,17 s × 1008) thay vì ~52 phút.
- `cycles-fast` giữ nguyên (đóng băng), vẫn chọn được; `bench` mặc định nay thử `cycles-fast,cycles-fast2,eevee-fast`.

### #155 (preset với --scene / still / LOD)
- `scene.py --scene-mode` (spec + `--scene`) áp `--preset`: cỡ khung (`render_height`), engine, mẫu, mục `cycles`, sương,
  LOD; `render.json` có `preset`, `render_size`, `spec_size`, `preset_skipped`, `lod`, `mist`, `profile*`.
- `still --preset cycles-fast --size 1920x1080` render 1280×720 rồi kéo lên 1920×1080 như mp4 của `render` (ffmpeg
  Lanczos + unsharp, không có ffmpeg thì Pillow Lanczos + UnsharpMask); `render.json` cạnh ảnh có `output_size`, `upscale`.
- `--lod-mode` mặc định: `auto` khi có `--preset`, `off` khi không (render thường không bị viết lại LOD).

### Danh sách kiểm REVIEW-R4 (mục 1, 4, 5, 6, 7) trên máy chủ lab
| Mục | Kết quả |
|---|---|
| 1 LOD đường bay | `lod-check --lod-mode path` trên bench M (`--lod camera`) và bản dời +100 m: số instance LOD0/LOD1 từng khung **trùng hệt**, 0 swap; render khung 60 hai bản: sai khác trung bình 0,14 mức (nhiễu) → đạt |
| 4 Preset | `still s.json --size 1920x1080 --preset cycles-fast` → PNG 1920×1080; `render s.json --scene M#bench_camera --preset cycles-fast` → `render.json` preset `cycles-fast`, 1280×720, 8 spp → đạt |
| 5 Bench | `bench` M/L ở trên; `flicker` trên mp4 25/30 fps: trước đây tua theo 24 fps lấy sai khung (25 fps: 21..26, 30 fps: 25..30 thay vì 20..25), nay chọn theo số khung → đúng ở mọi fps |
| 6 Mist compositor | đồ thị đúng trên 5.3 (`ShaderNodeMix`/`ShaderNodeMath`, input 6/7 = `A_Color`/`B_Color`, output 2 = `Result_Color`; nay nối theo identifier) và **chạy khi render**: bench S `--mist compositor`, khung 60, compositing bật/tắt khác tới 0,46 (xa mờ sương rõ) → đạt. Lưu ý: `--mist compositor` / `cycles-fast-cmist` trên file có hộp sương volume dùng `depth` mặc định 8 km nên sương gần như mất trên cảnh 2 km (bench M: mờ xa biến mất, flicker chủ thể 1,71) – cần suy `depth` từ mật độ volume bị thay (issue đề xuất) |
| 7 Preset trong Blender | `TestPresetsInBlender` (Windows) 3/3 OK, không `preset_skipped` |

## Đợt 3 (2026-12-02): sửa lỗi preset trên bench-v2 (#187, #183, #184) và một lần bench M sau OIDN GPU

Chủ lab cắt phạm vi giữa đợt: **không đo lại `measured`** (#190 hoãn), không render video dài. Khối `measured` của
`render_presets.json` vì thế **giữ nguyên số 2026-12-01** (Cycles còn là số OIDN CPU, `playblast-wb` và
`cycles-fast-cmist` còn là số trước khi sửa). Bảng dưới là **một** lần `blender.py bench` M đã chạy xong trước khi cắt
(28 khung, OptiX, OIDN GPU mặc định, cảnh M dựng lại sau #184 – `digest` không đổi), chỉ để định hướng; L chưa đo lại
(lần L đầu có đỉnh VRAM cả card 11 GB không rõ nguồn, lần lặp bị dừng theo lệnh – không dùng số nào của L).

| Tải | Preset | s/khung (2026-12-01 → 12-02) | SSIM | flicker × | SSIM chủ thể | flicker chủ thể × | kết luận của bench |
|---|---|---|---|---|---|---|---|
| M | `final` | 6,98 → 4,09 | 1 | 1 | 1 | 1 | tham chiếu |
| M | `cycles-fast` | 2,14 → 0,73 | 0,950 | 1,374 | 0,903 | 1,37 | trượt (flicker) |
| M | `cycles-fast2` | 1,08 → 0,93 | 0,975 | 1,158 | 0,961 | 1,04 | đạt → `picked` |
| M | `eevee-fast` | 0,40 → 0,39 | 0,893 | 1,048 | 0,569 → **0,613** | 0,89 | trượt (chủ thể, #184) |
| M | `playblast-wb` | 0,50 → 0,49 | 0,227 → **0,494** | 1,64 | −0,04 | 1,46 | (xem chuyển động) |
| M | `playblast-eevee` | 0,36 → 0,33 | 0,827 | 1,353 | 0,537 → 0,581 | 1,02 | (xem chuyển động) |
| M | `cycles-fast-cmist` | 1,91 → 0,59 | 0,940 → **0,954** | 1,40 → 1,23 | 0,900 | 1,71 → 1,59 | trượt (flicker chủ thể) |

- **OIDN GPU đổi thứ tự tốc độ:** `cycles-fast` (8 spp) nay nhanh hơn `cycles-fast2` (16 spp) ở M (0,73 so với 0,93 s);
  câu "`cycles-fast2` nhanh gấp 2 `cycles-fast`" ở trên chỉ đúng khi `cycles-fast` còn khử nhiễu CPU. `cycles-fast2` vẫn
  là preset duy nhất qua mọi cổng. Cần một lần đo M + L đầy đủ (#190) trước khi sửa `measured`.
- **#187 `playblast-wb` tối:** Workbench chỉ hiện màu viewport của vật liệu dưới đèn studio ~1; albedo 0,01–0,15 của
  cảnh dựng cho Cycles (mặt trời mạnh + AgX Medium High Contrast) ra gần đen (trung bình khung 16/255). Preset có khoá
  mới `auto_exposure {target 0,09, max_stops 3}`: `blendscene.py` render một khung dò 90 dòng (film trong suốt), đặt
  view Standard + số stop đưa độ chói tuyến tính trung bình về `target` (không bao giờ âm), nền trời xám sáng khi world
  còn mặc định; `render.json` `workbench_view`. bench-v2 M: +2,74 stop. Chỉ luồng `.blend` (`blendscene.py`); luồng
  shot3d.json (`scene.py`, look tự đặt view) không đổi.
- **#183 sương compositor:** `--mist compositor` thay volume bằng Mist pass sâu cố định 8 km, QUADRATIC, 0,6: ở 2 km
  chỉ 4 % sương trong khi volume của bench-v2 che 48 %. Nay `mist.volume_optics()` đọc volume bị thay (mật độ ×
  exp(−z/cao) × 0,5 khi có nhiễu, tại độ cao máy quay; hộp vươn tới đâu) và `fit_compositor()` đặt `depth` =
  min(2/σ, tầm hộp), `strength` = 1 − exp(−σ·depth), LINEAR (σ·depth < 1,5) hoặc INVERSE_QUADRATIC. bench-v2 M:
  σ 3,3e-4 /m, hộp 2 317 m → depth 2 317 m, strength 0,534, LINEAR; 3 khung so `final`: SSIM 0,946/0,946/0,976 →
  0,965/0,967/0,981 (volume `cheap`: 0,973/0,977/0,970). Đồ thị volume lạ → giữ 8 km (`mist.depth_source: default`).
  Còn lại: trời cũng nhận sương tới `strength` (Mist pass = 1 ở nền), flicker chủ thể 1,59 > 1,5 nên
  `cycles-fast-cmist` vẫn chưa qua bench.
- **#184 lông EEVEE:** bản EEVEE của `bench_hair` lấy màu **lông Cycles trông ra sao** (`#94663f`, nhám 0,65) thay vì
  màu sắc tố `#4a3221`; SSIM chủ thể khung 60/104: 0,41/0,58 → 0,47/0,67, bench M 0,569 → 0,613. Translucent/SSS làm
  lông ngả cam hoặc tối hơn (6 biến thể, `out/_v2-lab/w3/render/i184/`). Cổng 0,80 **không đạt** chỉ bằng màu: EEVEE
  không có tán xạ giữa các sợi, bóng đổ cứng giữa sợi, sợi sắc nét trong khi Cycles mờ theo chuyển động.

Dữ liệu thô (không commit): `out/_v2-lab/w3/render/` – `bench_M/`, `before/`, `after/`, `i183/`, `i184/`, `i187/`, `i189/`.
