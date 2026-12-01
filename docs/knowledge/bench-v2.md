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
python tools/blender/blender.py bench --scene <dir>/bench-v2_M_lab_s7.blend --presets cycles-fast,eevee-fast --out <bench dir>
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
