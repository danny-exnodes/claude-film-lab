# Phương pháp `blender`: model 3D render bằng Blender trên máy của chủ lab

Đọc file này khi `EPISODE.md` của tập ghi `method: blender`. Không gọi model tạo ảnh nào: `budget.yaml` có `images: 0`;
`video_seconds: 0` trừ khi tập ghi `video_engine: seedance` và có shot `ai_motion` (clip Seedance trả tiền). Không
`prompts.csv`, không `plates/`. Mỗi shot là một file `shot3d.json`; Blender render ra chuỗi PNG + mp4 + các lớp điều
khiển (độ sâu, pháp tuyến, nét, mặt nạ). Render miễn phí, chỉ tốn thời gian GPU.

**Chỉ chạy được trong phiên local trên máy của chủ lab** (Windows, RTX, Blender 5.3). Phiên cloud không có GPU, không có
Blender: ở đó chỉ làm việc chữ (kịch bản, shot list, `shots3d/*.json`, `ASSETS.md`) và kiểm tra (`check_episode.py` báo
WARN khi tập `blender` mở trong phiên cloud). `tools/doctor.sh` dòng `blender`: `n/a` ở cloud, `OK` khi tìm thấy Blender.

## 1. Công cụ (`tools/blender/`, chi tiết `tools/blender/README.md`)

```
python tools/blender/blender.py find                                  # đường dẫn + phiên bản (mã 1 = không thấy, 3 = thấy mà hỏng)
python tools/blender/blender.py check <shot3d.json>                   # chỉ kiểm spec, không mở Blender
python tools/blender/blender.py render <shot3d.json> --out <dir> [--preview] [--frames A:B] [--engine eevee|cycles]
python tools/blender/blender.py still <shot3d.json> --frame N --out <png>
python tools/blender/blender.py turntable <asset.glb|preset:id> --out <dir> [--look L]
python tools/blender/blender.py keyframes <shot3d.json> --out <dir>   # khung đầu + khung cuối → clip H3 nối hai khung
python tools/blender/blender.py keyframes <shot3d.json> --out <dir> --scene <cảnh>.blend#Camera   # giữ trời, sương, mặt trời của cảnh .blend đã duyệt
python tools/blender/blender.py lookbook --out <dir>                  # một khung mỗi look
python tools/blender/blender.py mesh-check <mesh.glb> [--concept <concept>.png]   # báo cáo lưới + IoU bóng, không cần Blender
python tools/blender/blender.py mesh-prep <c>_raw_v<NN>.glb --out <dir> --concept <concept>.png   # phôi → nền điêu khắc (§8)
python tools/blender/blender.py mesh-clean | mesh-regions | auto-rig ...   # sinh vật "phôi là chính" (§8)
python tools/blender/blender.py playblast <shot3d.json> --out <dir> [--eevee]             # duyệt chuyển động trong vài phút (mục "Quy trình nhanh")
python tools/blender/blender.py bench <shot3d.json> --out <dir>                           # một lần mỗi cảnh mới: chọn preset
python tools/blender/blender.py render <shot3d.json> --out <dir> --preset cycles-fast2    # preset render đóng băng
python tools/blender/blender.py lod-check | lod-fix | flicker ...                         # LOD theo đường bay, chỉ số chớp
python tools/blender/blender.py gui <file>.blend | mcp-status | mcp-patch                 # Blender MCP (mục "Blender MCP và script nền")
python tools/blender/blender.py mcp-session start | call | stop | list                    # phiên MCP nền riêng của agent, cổng 9881–9889, không render
python tools/blender/blender.py motion-check | motion-test | rig-demo ...                 # số đo chuyển động (mục "Chuẩn chuyển động")
```
- `--out` phải chưa có hoặc rỗng: không ghi đè. Render lại = thư mục mới `_v<NN>` (§3).
- `--preview` = 960×540, 12 hình/s, ít sample: dùng cho shot mẫu G2 và thử bố cục.
- Blender tìm theo `FILM_BLENDER`, rồi PATH, rồi thư mục cài mặc định. Chạy Blender: `-b --factory-startup`, mã thoát
  khác 0 khi script lỗi.
- Một việc GPU một lúc: không render Blender cùng lúc với một clip ComfyUI (16 GB VRAM). `render|still|turntable|keyframes`
  tự giữ khoá GPU của lab (chờ khi agent khác đang giữ; `FILM_GPU_QUEUE=0` tắt); lệnh GPU khác (script Blender tự viết,
  `blender -b … --python`): `python tools/gpu_run.py --label <agent> -- <lệnh>`; xem ai giữ: `python tools/gpu_run.py status`.
- Blender chỉ có trên Windows: gọi bằng Python/Blender của Windows (`python tools/blender/blender.py …` từ PowerShell
  hoặc Git Bash), **không qua `bash` của WSL** (WSL không thấy Blender, không thấy GPU).

## 2. `shot3d.json` (`<tập>/shots3d/s<NN>.json`)

Dữ liệu dự án (chữ, đẩy Drive như `shots.csv`). Schema phiên bản 1, kiểm bằng `tools/blender/spec.py`
(`blender.py check`; `check_episode.py` gọi cùng module khi nó có trong repo). Mẫu: `templates/episode/shot3d.json`.

| Khóa | Ý nghĩa |
|---|---|
| `version`, `size`, `fps`, `seconds`, `seed` | `1`; `[1920, 1080]`; 24; **bằng độ dài shot trong `shots.csv`** (lệch → WARN); seed cố định |
| `look`, `engine` | look của style (`render.look`), `eevee` (mặc định) hoặc `cycles` |
| `world` | `paper` (màu giấy/trời), `mist` (0–1), `sun` `[độ cao, hướng]`; look `realistic`: `hdri`, `hdri_strength`, `hdri_rot`, `sun_strength` |
| `asset_root`, `materials` | look `realistic`: thư mục asset CC0 (`out/<project>/assets/`: `hdri/`, `textures/<id>/`, `models/`) và bộ texture PBR theo vai trò preset (`mountain`, `rock`, `ground`, `water`, `trunk`, `foliage`, `prim`) |
| `assets[]` | `id` (= mã lớp `A-<id>`), `src` (`preset:<id>`, `prim:<cube\|sphere\|...>`, đường dẫn `.glb/.gltf` hoặc `<file>.blend[#Collection]` tính từ file spec; `.blend` giữ hair curves và geometry nodes), `at`, `rot`, `scale`, `anim` (`action`, `path` `[[giây, [x, y, z]], ...]`) |
| `camera` | `move` (**bằng cột `camera` của `shots.csv`**, lệch → WARN), `from`, `to`, `target` (id asset), `lens`, `ease` |
| `camera.dof` | lấy nét: `fstop`, `focus` (id asset, `<asset>.<xương\|object>`, mét hoặc `[x, y, z]`), `blades`, `space` (`diopter` mặc định \| `distance`), `keys` `[{t, focus, fstop?, ease?}]` cho rack focus (`ease` thêm `hold`), `enabled`; mục "Lấy nét và rack focus" |
| `passes`, `depth_range` | `depth`, `normal`, `line`, `mask`; khoảng độ sâu cố định cho cả shot (gần = trắng, không chuẩn hoá từng khung) |

Asset CC0 của `asset_root` (HDRI, bộ texture PBR, model scan Poly Haven/ambientCG) lấy bằng `tools/assets.py`:
`python3 tools/assets.py plan <id> ... --asset-root out/<project>/assets` in danh sách file, dung lượng, tổng; hỏi người
dùng rồi mới `python3 tools/assets.py fetch <id> ... --asset-root out/<project>/assets --use "<shot, dùng cho gì>" --yes`
(tải tiếp được, kiểm md5, không ghi đè, sổ `ASSETS_MANIFEST.csv`). Bố cục thư mục đúng như `spec.py` đọc: `hdri/<file>`,
`textures/<id>/`, `models/<id>/`. Mỗi asset dùng trong tập: một dòng trong bảng CC0 của `ASSETS.md` (shot nào).

Preset thủ tục: `mountains`, `rocks`, `pines`, `water`, `ground`, `giot` (linh vật của lab). Model GLB ghi nguồn và
giấy phép trong `ASSETS.md`; file GLB là media: `out/<project>/characters/<c>/` hoặc `out/<project>/locations/<l>/` (Drive
`02_KinhThu/NhanVat/<c>/`, `02_KinhThu/BoiCanh/<l>/`), `src` trỏ tới nó bằng đường dẫn tương đối từ file spec.

## 3. Đặt tên đầu ra (`out/<project>/<id>/renders3d/`)

| Thư mục | Lệnh |
|---|---|
| `s<NN>/` (render lại: `s<NN>_v02/`…) | `render shots3d/s<NN>.json --out ...` – bản dùng để dựng |
| `s<NN>_preview/` (`_preview_v02/`…) | `render ... --preview` – shot mẫu, thử bố cục |
| `s<NN>_keys/` | `keyframes` – khung đầu/cuối cho clip H3 |
| `turntable-<asset>/` | `turntable` – duyệt model ở G2 |
| `motion-<asset>/` (`_v02/`…) | `motion-test` – clip thử mỗi action (ngang + trước), `motion_check.json`, `motion.json`; G2 |

Phôi sinh vật (§8) nằm cạnh model, không trong `renders3d/`: `out/<project>/characters/<c>/<c>_raw_v<NN>.glb` (+ `.json`)
và `out/<project>/characters/<c>/prep_v<NN>/` (`mesh-prep`).

Trong mỗi thư mục: `beauty/0001.png…`, `depth/`, `normal/`, `line/`, `mask/<asset>/`, `beauty.mp4` (khi có ffmpeg),
`render.json` (mã băm spec, phiên bản Blender, engine, thiết bị, giây mỗi khung). `check_episode.py` WARN khi tên lạ và
ERROR từ khâu 7 khi một shot không dùng lại (`reuse_of` trống) chưa có render bản dùng (`s<NN>/` hay `s<NN>_v<NN>/`).
Lần chạy Blender ghi vào ledger như mọi lần tạo (model `blender:*`, không tính vào trần nào).

**Lưu Drive (gói shot).** `python3 tools/bundle.py out/<project>/<id> --shot s<NN>` gói mọi thư mục
`renders3d/s<NN>[_v<NN>|_preview|_keys]/` của shot, chỉ file cấp đầu: `beauty.mp4` (bản compositor dựng), `render.json`,
và với `_keys`: `first.png`, `last.png`, `keyframes.json`. Thư mục khung PNG (`beauty/`, `depth/`, `normal/`, `line/`,
`mask/`) không vào gói: ~3 MB mỗi khung 1080p, vài trăm MB mỗi shot, compositor chỉ cần `beauty.mp4`, và render lại từ
`shots3d/s<NN>.json` cho cùng khung (cùng spec, cùng máy → cùng byte). Ngoại lệ: render `--no-mp4` thì `beauty/` vào gói
(đó là hình duy nhất); cần đủ khung thì thêm `--with-frames`. Ở G2 thêm `--with-turntables` vào gói của shot mẫu để
kèm `renders3d/turntable-<asset>/`. Khôi phục (container mới, `check_episode` báo thiếu render): kéo gói từ Drive, giải
nén ngay trong `out/<project>/<id>/` → file về đúng `renders3d/<thư mục>/` và shot được tính là đã render.

## 4. Khâu theo phương pháp `blender`

| Khâu | Việc |
|---|---|
| 0 | người dùng chọn `method: blender` và một style `engine: blender` (`thuy-mac-blender`, `toon-3d-blender`, `chan-thuc-blender` cho hình chân thực); có cử động khó thì chọn thêm `video_engine: comfy` (clip H3 local, miễn phí) hoặc `seedance` (trả tiền); `budget.yaml`: `images: 0` |
| 2 | `film-writer` viết `shots.csv` theo §5 |
| 3a | sinh vật chính: cổng thiết kế (`film-pipeline` mục 2.2): ảnh sách của chủ dự án → `film-iconographer` (`ICONOGRAPHY.md`, `DESIGN-OPTIONS.md`; bối cảnh `LOCATION-REFS.md`) → 2–3 concept Qwen-Image local (sửa chi tiết bằng `qwen-edit`) → **người dùng chọn** → `CHARACTER.md` `## Concept đã duyệt`. Chưa duyệt thì không dựng model của sinh vật đó |
| 3 | `film-3d-artist`: model (preset, GLB có giấy phép, hoặc `.blend` tự dựng theo concept đã duyệt; sinh vật: phôi Hunyuan3D theo §8) + `ASSETS.md` + bản nháp `shots3d/s<NN>.json` (`blender.py check` sạch); nhiều nhóm sinh vật: đội song song theo `templates/episode/TEAM-3d.md` |
| 4 | `film-3d-artist`: `turntable` mỗi model chính + `motion-test` mỗi model có action (motion-check không FAIL, mục "Chuẩn chuyển động") + một shot mẫu `render --preview` → **G2** (`status.py --gate G2`: turntable, `motion test <asset>`, shot mẫu, không vượt trần); duyệt xong: `bundle.py … --shot <shot mẫu> --with-turntables` (§3, gói cả `motion-<asset>/`) |
| 5 | `film-3d-artist`: `render` mọi shot không dùng lại (`renders3d/s<NN>/`); Nhật ký ghi phút GPU; mỗi shot duyệt: `bundle.py … --shot s<NN>` (§3) |
| 6 | chỉ khi có `ai_motion`: `video_engine: comfy` → `film-animator` chạy `comfy.py run h3-i2v` với khung `keyframes` (`local-video.md`); shot lai `hybrid.py` lấy khung khoá thẳng từ cảnh style frame đã duyệt bằng `--scene <cảnh>.blend#Camera` (`local-video.md` §9); `seedance` → như tập `seedance`; không có thì bỏ qua (Nhật ký: `khâu 6 bỏ qua`) |
| 7–10 | `film-compositor`: style có khối `grade:` (vd. `chan-thuc-blender`) thì grade mỗi render trước (§7), rồi dùng chuỗi đã grade (hoặc `beauty/`, `beauty.mp4`) như một clip; sương, nắng, chữ bằng compose kit; âm thanh như mọi tập |

## 5. `shots.csv` của tập `blender`

- `layers`: `A-<asset>` (model 3D: preset hoặc GLB, id trong `shot3d.json`), `E-<bối cảnh>`, `FX` hoặc `FX-<hiệu ứng>`,
  `T` (chữ trên hình). Không `L1–L4`/`P`/`C-`.
- `camera`: đúng một tên chuyển động của `shot3d.json`: `static, push-in, pull-out, pan, tilt, orbit, dolly, crane, track`.
- `code_motion`: hiệu ứng compose phủ lên render (`mist-bands`, `embers`, `sun-glow`…); id rig lớp tranh (`cloth`,
  `strip-warp`…) và hành động TOON là WARN.
- `ai_motion`: chỉ khi `EPISODE.md` ghi `video_engine:` (thiếu → ERROR); mô tả **một** cử động mà Blender không làm
  được (con thú bước, quay đầu).

## 6. Kiểm trước G2 và G3 (thêm vào danh sách chung)

- [ ] Mọi sinh vật chính của bảng `## Sinh vật của tập` có concept duyệt (`status.py --gate G2`: `approved concept for
      every main creature`); model khớp concept (silhouette, tỉ lệ, chi), không phải con thú nuôi ngoài đời.
- [ ] `check_episode.py` sạch (kể cả `shots3d/`, `ASSETS.md`); `status.py` FORECAST: 0 ảnh, giây video đúng dự kiến,
      phút GPU local (ước lượng).
- [ ] Model trong turntable đúng `ASSETS.md` (nguồn, giấy phép); tỉ lệ giữa các model hợp lý (linh vật `giot` cao 1.0).
- [ ] Không vật nào xuyên đất, không trượt (model có chân đi bằng `anim.action`; preset không chân chỉ trôi/bay/đứng).
- [ ] Mỗi model có action: `renders3d/motion-<asset>/` mới nhất có đủ action, motion-check không FAIL; `blender.py check
      <shot> --deep` sạch (điểm lấy nét tồn tại, không kênh quay nào nhảy 360°).
- [ ] Mọi shot có render bản dùng; cùng look, cùng engine, cùng `seed` như shot mẫu đã duyệt.
- [ ] Style có `grade:`: mọi shot grade cùng tham số như shot mẫu đã duyệt (cùng `--params`), chủ thể có mask.

## 7. Grade thuỷ mặc hai lớp (`tools/compose/grade.py`, khâu 7–10)

Hình chân thực (`chan-thuc-blender`) thành thuỷ mặc: **cảnh nhạt, sương, hư ảo; chủ thể đậm và tươi hơn để nổi giữa bối
cảnh**, giữ một phần sương và một vành sương mỏng ở mép mask nên vẫn nằm trong không khí. Miễn phí, chạy CPU (numpy +
Pillow, không GPU, không mạng): chạy được cả ở phiên cloud khi đã có render. Khoảng 0,6 s mỗi khung 1080p.

Cần pass: `depth` (sương theo độ sâu) và `mask` (chủ thể). `shot3d.json` ghi `"passes": ["depth", "mask"]` hoặc
`blender.py render … --passes depth mask`; asset là chủ thể giữ `"mask"` mặc định (bật). Không có depth → không sương;
không có mask → chỉ một lớp cảnh (lệnh in `note`).

```
python3 tools/compose/grade.py --check --style styles/chan-thuc-blender [--params <tập>/grade.json]   # chỉ kiểm tham số
python3 tools/compose/grade.py out/<project>/<id>/renders3d/s03 --preview review/grade-s03.png \
    --style styles/chan-thuc-blender --subject <asset> [--frame 60]        # trước | sau, một khung: duyệt trước khi chạy cả shot
python3 tools/compose/grade.py out/<project>/<id>/renders3d/s03 out/<project>/<id>/graded/s03 \
    --style styles/chan-thuc-blender --subject <asset>                     # chuỗi PNG cùng tên (hoặc OUT graded/s03.mp4)
python3 tools/compose/grade.py <clip>.mp4 <clip>_grade.mp4 --style ... --depth <render>/depth --mask <render>/mask/<asset>
python3 tools/compose/grade.py --export-lut review/grade-scene.cube --style ... [--layer subject] [--lut-size 33]
```
- IN là thư mục render (`renders3d/s<NN>/`): khung lấy ở `beauty/`, depth ở `depth/`, `depth_range` và fps ở
  `render.json`; `--subject <asset>` (nhiều asset = hợp các mask) chọn `mask/<asset>/`. IN cũng có thể là một ảnh, thư mục
  PNG hoặc video (ffmpeg); pass truyền bằng `--depth`, `--mask` (file hoặc thư mục, khớp theo tên khung rồi theo thứ tự),
  `--depth-range NEAR FAR` khi không có `render.json`. Clip H3 nối từ render: cùng số khung thì dùng lại pass của render.
- Đầu ra: `out/<project>/<id>/graded/s<NN>[_v<NN>]/` (chuỗi PNG) hoặc `graded/s<NN>[_v<NN>].mp4`, không đặt trong
  `renders3d/` (tên lạ ở đó là WARN). Không vào gói shot: dựng lại được từ render + tham số grade. Không ghi đè: OUT đã có
  (thư mục không rỗng) → mã 2. Đầu ra PNG cùng đầu vào + cùng tham số → cùng byte (vân giấy theo `seed`, cố định trên mọi
  khung). Mã thoát: 0 xong, 1 ffmpeg/đọc file lỗi, 2 từ chối trước khi ghi (tham số sai, OUT đã có).
- Tham số: `style.yaml` khối `grade:` (`docs/CONVENTIONS.md` §3); chỉnh theo tập bằng `--params <tập>/grade.json` (cùng
  dạng, ghi đè từng khóa; dữ liệu dự án, đẩy Drive như `shots.csv`). Khóa sai hay ngoài khoảng → mã 2 với đường dẫn khóa;
  `check_episode.py style` báo ERROR tương tự.
- LUT `.cube` chỉ chứa **phần màu** (bão hoà theo dải màu, kéo màu, đường cong tông, tách tông) của một lớp; sương, lớp
  chủ thể, vân giấy, tối viền là phép theo không gian, trình dựng khác không làm được: bản cuối luôn qua `grade.py`.
- **Grade đã duyệt của tập phải chạy được bằng `grade.py`** (#113). File tham số kiểu "thuỷ mặc v2" của script style
  frame (`global` + `frames` + `subject` + `masks`, vd. grade v2 đã duyệt của một tập) được `--params` nhận thẳng và tự
  chuyển sang schema ở bảng dưới; nó là một grade đầy đủ nên khối `grade:` của `--style` không được trộn vào:
  ```
  python3 tools/compose/grade.py --check --params <grade v2>.json --params-frame sf02          # kiểm, thoát 0
  python3 tools/compose/grade.py <render> <OUT> --params <grade v2>.json --params-frame sf02 --subject <asset>
  python3 tools/compose/grade.py --params <grade v2>.json --params-frame sf02 --convert <tập>/grade.json   # ghi bản đã chuyển
  ```
  `--params-frame <tên>` (hoặc `--frame <tên>` không phải số) lấy `frames.<tên>` đè lên `global` và `frames.<tên>.subject`
  đè lên `subject`; không ghi thì chỉ `global` (lệnh in `note` liệt kê các khung có ghi đè). Ánh xạ: `sat` → `saturation` +
  `keep_red` (`red_keep` → `gain`, `red_min_sat` → `min_sat`, `amount` 1), `fog` → `mist` (`strength`/`d0`/`d1`/`low_boost`
  → `amount`/`start`/`falloff`/`low`), `shadow_amt`/`high`/`high_amt`, `amt` của `hue_pull`, `fibre_amt`, `warm`,
  `fog_keep`/`halo`/`halo_width` → `mist_keep`/`rim`/`rim_width`, `seed` = số trong tên khung + `paper.seed`. Khoá không
  có chỗ tương ứng bị từ chối (mã 2) kèm đường dẫn khoá. Khối `masks` (cách script đó dựng lại mặt nạ trên khung đã qua
  Qwen-Edit) **không** được chuyển: đưa mặt nạ bằng `--subject <asset>` (pass `mask` của Blender) hoặc `--mask <png>`; chỉ
  `feather` của nó thành `subject.layer.edge` (mặt nạ đã làm mềm sẵn thì đặt `edge` 0 trong bản `--convert`).
  Đo 2026-12-02 trên 7 khung chuẩn đã duyệt của SHK Q1·T3 (1920×1080, ảnh edit + depth + mặt nạ v2 đã lưu): sai khác
  trung bình so với ảnh grade đã duyệt 0,20–0,45/255 (ngưỡng 2/255). Chỗ khác script gốc: blur hộp thay Gauss, màu qua LUT
  65 điểm, các `hue_pull` tính từ hue gốc (không dồn lần lượt).

| Khối | Khóa (mặc định = không đổi gì) |
|---|---|
| `seed` | số nguyên, vân giấy |
| `scene.saturation` | `global`, `red`, `orange`, `yellow`, `green`, `cyan`, `blue`, `purple`: hệ số bão hoà 0–3 theo dải màu |
| `scene.keep_red` | `amount` 0–1, `min_sat`, `gain`: đỏ son bão hoà không bị giảm (điểm nhấn) |
| `scene.hue_pull.<tên>` | `to` `#RRGGBB`, `amount` 0–1, `width` (độ, 25), `centre` (độ, mặc định màu của `to`) |
| `scene.tone` | `black` 0–0,5, `white` 0,5–1, `pivot`, `contrast` (< 1 mềm hơn), `gamma` |
| `scene.split` | `shadow`, `shadow_amount`, `highlight`, `highlight_amount`: bóng về màu mực, sáng về màu giấy |
| `scene.mist` | `color`, `amount`, `start` (m), `falloff` (m), `sky` (trời và xa hơn `depth_range`), `max`, `low`/`low_from` (dày hơn về đáy khung) |
| `scene.paper` | `amount`, `fibres` (số sợi ở 1080p), `fibre_amount`, `dark`, `tint`, `color` |
| `scene.vignette` | `amount`, `radius`, `color` |
| `subject.*` | như `scene` trừ `paper`, `vignette` (phủ một lần lên cả hai lớp); khóa thiếu lấy của `scene` |
| `subject.layer` | `opacity`, `mist_keep` (phần sương chủ thể giữ lại), `edge` (px mép mềm ở 1080p), `rim`, `rim_width` (vành sương quanh mép) |

Chủ thể chưa đủ nổi: tăng `subject.saturation.global`/`tone.contrast` hoặc giảm `layer.mist_keep`; mép cứng hay viền
trắng: tăng `layer.edge`, giảm `layer.rim`. Duyệt bằng `--preview` trước, rồi grade cả shot.

## 8. Phôi sinh vật từ concept: phôi là chính (Hunyuan3D 2.1 → Blender)

Mesh AI từ concept đã duyệt bám hình khối và bóng tốt hơn hẳn model dựng bằng script (thử Q1·T3: IoU bóng 0,85–0,99),
nhanh (40 s – 3 phút, miễn phí). Chỉ máy chủ lab, phiên local; chỉ cho sinh vật đã qua cổng 3a (concept duyệt).

**Sinh vật: phôi là chính (#97).** Chủ dự án xem phôi thô và thấy nó đẹp, chi tiết, khớp concept hơn model dựng lại:
voxel remesh 2 cm + opening xoá hết tóc, râu, sừng, lông, rồi script dựng lại các phần đó thì "như robot". Vì vậy với
sinh vật, phôi hi **giữ 100 % chi tiết** làm tượng; chỉ dọn, gắn nhãn vùng và rig thẳng lên nó – không remesh, không làm
mờ, không dựng lại bằng script (chỉ thêm mắt, miệng, ngọc, tóc trong bờm khi cần). Chuỗi lệnh của lab:

```
python tools/blender/blender.py mesh-clean <c>_raw_v<NN>.glb --out <dir>/clean_v01 --concept <concept>.png [--turntable]
python tools/blender/blender.py mesh-regions <dir>/clean_v01/<c>_clean.glb --out <dir>/regions_v01 [--zones zones.json]
python tools/blender/blender.py auto-rig <dir>/clean_v01/<c>_clean.blend --regions <dir>/regions_v01/regions.npz \
    --landmarks rig.json --out <dir>/rig_v01
python tools/comfy/project_paint.py run <dir>/clean_v01/<c>_clean.glb --work <dir>/paint_v01 --ref <concept>.png \
    --prompt-file paint.txt --ledger out/<project>/<id>/ledger.csv
```
- `mesh-clean` (Blender, CPU, ngoài khoá GPU; chỉ `--turntable` lấy khoá): xoá mảnh vụn theo tỉ lệ (`--min-island`), gộp
  đỉnh trùng, vá lỗ (`--hole-sides`, `--no-fill`), pháp tuyến ra ngoài; **không remesh, không làm mờ** →
  `<tên>_clean.glb/.blend`, `clean_report.json` (lưới trước/sau, phần bị bỏ, IoU bóng), `compare.png`.
- `mesh-regions` (numpy + scipy, không Blender, không GPU): khoảng cách mỗi đỉnh tới lõi thân, vùng mỏng (tóc, bờm, râu,
  túm đuôi; `--zones` chia theo hộp), cụm → `regions.npz`, `regions_sheet.png`, `landmarks_guess.json` (bản `rig.json` đầu
  tiên để sửa).
- `auto-rig` (Blender, CPU, không render, không khoá GPU): sống B-spline, đầu/hàm, chân IK, đuôi, chuỗi lò xo cho cụm tóc,
  skin thẳng lên lưới đủ chi tiết, bốn action thử + số đo (`slide_mm`, `max_bend_deg`, `edge_stretch_p99/max`) →
  `<tên>_rig.blend`, `rig_report.json`. Từ chối trước Blender khi có đỉnh không trọng số hay xương dài 0. Chuyển động vẫn
  phải qua `motion-test` (mục "Chuẩn chuyển động"). `--landmarks-from bones.json` nhận khung xương UniRig
  (`tools/geo3d/geo3d.py rig auto`; **chưa chạy trên máy lab**, xem bảng dưới).
- `project_paint.py` (`plan` → `uv` → `clay` → `paint` → `check` → `bake`, mỗi bước chạy riêng được, bước đã có đầu ra thì
  bỏ qua): clay nhiều góc (mặc định 26) → `comfy.py run qwen-edit` sơn từng góc theo concept (`--ref-mode vl`) → chiếu và
  bake vào UV 8k, texel không góc nào thấy lấy từ texel gần nhất. Góc có IoU bóng dưới `--min-iou` bị loại khỏi bake.
  `comfy.py run qwen-edit --lora <file>[:độ mạnh]` (tối đa 3, file phải có trong `comfy.lock.json`) cho LoRA phụ.
- `mesh-prep --kind creature` (tự nhận khi GLB nằm trong thư mục `characters/`) bỏ voxel remesh và QuadriFlow; đạo cụ,
  đá, kiến trúc (`--kind prop`) vẫn theo các bước 3–6 dưới đây.

**Phôi nào cho phần nào** (đo trên máy chủ lab; nguồn và điều kiện: `docs/MODELS.md`, `docs/knowledge/benchmarks-v1.md`):

| Việc | Model | Ghi chú |
|---|---|---|
| Khối thân đặc, chất "nặn" (thú, rồng, núi karst, đá lớn) | Hunyuan3D 2.1 (`comfy.py run hunyuan3d`) | yếu phần mỏng: cánh xoè mất hoặc dính thành tấm, chân mảnh vỡ, đuôi dải lụa không ra; giấy phép Tencent Community |
| Phôi bám đúng tư thế và phối cảnh của concept | Pixal3D (`comfy.py run pixal3d`, 2 góc trước + bên khi có) | ≥ 2 seed (màng mỏng lớn có seed ra rỗ); MIT |
| Phần mỏng và mặt hở: cánh xoè có lớp lông, lá, vải, mái; nhà, kiến trúc, tre | TRELLIS.2 (`comfy.py run trellis2`) | cả con thì trôi dáng (thân thon, đuôi đổi hướng) → dùng cho cánh/chi tiết/màu tham chiếu và kit bối cảnh; MIT |
| Tách bộ phận trên phôi liền khối | `blender.py mesh-regions` (theo khoảng cách tới lõi) | P3-SAM (`geo3d.py parts segment`) **bị chặn** trên máy lab: spconv không có kernel `sm_120` đã gây 2 BSOD (#102); chỉ `--device cpu` |
| Khung xương gợi ý | `auto-rig --landmarks rig.json` (điểm mốc tay) | UniRig (`geo3d.py rig auto`): skeleton không cần spconv, **chưa chạy lại** sau khi viết lại wrapper |
| Ép dáng (cánh xoè) theo khung xương/hộp/điểm | – | Hunyuan3D-Omni (`geo3d.py omni gen`): venv chưa dựng, **chưa chạy** |

Không mở được tượng cánh khép thành cánh xoè bằng biến dạng (đo: 0,6–0,8 m mỗi bên thay vì ~1,7 m, thiếu hình học lông
bay): cánh xoè cần hình học mới (TRELLIS.2). Gập cánh bằng xương thay shape key: méo texture 25 % → 6,7 %.

Các bước 1–2 dưới đây (ảnh vào, phôi) dùng cho mọi phôi; bước 3–6 là đường **đạo cụ / nền điêu khắc** (`mesh-prep`), không
dùng cho sinh vật nữa.

1. **Ảnh vào**: concept đã duyệt → Qwen-Image-Edit làm bản **nền trắng, đủ thân, không cắt mép** (giữ thiết kế; soát
   bằng mắt). Ưu tiên tư thế dễ rig: thân duỗi, chân tách khỏi thân, miệng khép. Đổi tư thế thì kiểm lại thiết kế (Qwen
   dễ trôi). Chỉ dùng ảnh do lab tạo, không đưa ảnh sách tranh có bản quyền vào.
2. **Phôi**: vài seed ở octree 256 (~40 s mỗi cái) → chọn → chạy lại seed đó ở octree 512:
   ```
   python tools/comfy/comfy.py run hunyuan3d --image <concept_trang>.png --seed 7 \
       --out out/<project>/characters/<c>/<c>_raw_v01.glb --ledger out/<project>/<id>/ledger.csv
   python tools/comfy/comfy.py run hunyuan3d --image <concept_trang>.png --seed 7 --octree 512 --steps 50 \
       --out out/<project>/characters/<c>/<c>_raw_v02.glb --ledger out/<project>/<id>/ledger.csv
   ```
   Viền ảnh không trắng (nền màu, thân chạm mép) bị từ chối; `--allow-bg` chỉ để thử. Xem nhanh không cần GPU:
   `python tools/blender/blender.py mesh-check <c>_raw_v01.glb --concept <concept_trang>.png`.
3. **Dọn + retopo** (một lệnh, một lượt GPU):
   `python tools/blender/blender.py mesh-prep <c>_raw_v02.glb --out out/<project>/characters/<c>/prep_v01/ --concept <concept_trang>.png`
   → voxel remesh (`--voxel auto` = cạnh dài / 300) cho kín, xoá mảnh rời nhỏ (`--min-island`), QuadriFlow ~20k quad
   (`--quad-faces`; hoặc `--decimate N`), `<c>_v02_prep.glb` + `.blend` (giữ bản gốc ẩn trong collection `source` làm
   nguồn bake), turntable đất sét (`turntable/`), `compare.png` (concept cạnh bóng mesh, IoU), `mesh_report.json` (tam
   giác, cạnh hở, cạnh non-manifold, số mảnh, IoU, cảnh báo). IoU < 0,85 hoặc tỉ lệ lệch > 10 %: đối chiếu số chân, sừng,
   độ dài cổ với `CHARACTER.md` (chi tiết đếm được theo `CHARACTER.md`, không theo mesh AI).
4. **Chi tiết bằng script/tay**: điêu khắc trên bản prep (Multires, bake normal/displacement từ bản gốc); **dựng lại phần
   mảnh**: màng vây mỏng có tia, tóc/bờm/râu (hair curves), gạc phân nhánh, mắt (nhãn cầu + giác mạc), vảy (shader +
   displacement, không tạc vào lưới), răng khi cần há miệng.
5. **Retopo cho rig** khi cần biểu cảm: vòng cạnh quanh khớp, miệng, mắt (QuadriFlow chỉ cho dòng cạnh đều, chưa có
   vòng cạnh rig); rồi rig (Rigify/xương chuỗi; đuôi cuộn phải duỗi ra trước khi rig).
6. **Màu**: UV từ lưới đã retopo, vẽ hoặc chiếu từ nhiều góc; màu chiếu một góc từ concept **chỉ để duyệt nhanh** (mặt
   khuất bị kéo vệt), không dùng cho shot. Cận mặt: dựng/điêu khắc đầu riêng (mặt của mesh AI chỉ vài nghìn đỉnh).

**Thân sản xuất high → low (V2-B1, #242; CPU, không khoá GPU).** Khi sinh vật cần thân quad kín để rig Rigify, bake và
groom (Chúc Long): phôi thô → remesh solid cho kín (bước ComfyUI `RemeshMesh` + voxel lại, chưa có trong lõi) → rồi hai
lệnh lõi:
```
python tools/blender/blender.py retopo <c>_hero_v<NN>.glb --out <dir>/retopo_v01 [--faces 70000] [--adaptivity 1] \
    [--labels regions.npz --drop-labels horn_l,horn_r]
python tools/blender/blender.py uv <dir>/retopo_v01/<c>_v<NN>_retopo.blend --out <dir>/uv_v01 --regions uv_regions.json
python tools/blender/blender.py uv <thân>.blend --object <TÊN> --regions uv_regions.json --check-only --out <dir>/uvcheck_v01
```
- `retopo` gọi AutoRemesher CLI đã đăng ký trong `tools/comfy/comfy.lock.json` (không tự tải). Đọc `retopo.json`: `manifold`
  phải `true`, mặt tự cắt < 1 %, dải đầu có cạnh trung vị nhỏ hơn thân (Chúc Long: 0,16 m so với 0,31 m), h95 < 0,5 % chiều
  dài (max lớn là phần `--drop-labels` đã bỏ). Số đo chuẩn (hero Chúc Long 1,11 M mặt, 70k, adaptivity 1): 46 884 mặt
  (43 972 quad) manifold 1 mảnh, 209 mặt tự cắt, ~95 s remesher + 15 s Blender; bản thí nghiệm: 46 572 mặt, 196 mặt tự cắt.
- `uv_regions.json` (trục Blender, mét; vùng đầu tiên khớp thắng, vùng không `box` nhận phần còn lại):
  `{"front": "-Y", "regions": [{"name": "legs", "kind": "limb", "box": {"z": [null, 4.2], "y": [null, 12]}}, {"name":
  "head", "kind": "head", "box": {"y": [null, -17]}, "res": 4096, "px_per_m": 200, "chart_m2": 25, "split": {"y": -23.5}},
  {"name": "tail", "kind": "tube", "box": {"y": [9, null]}, "seg": 12}, {"name": "trunk", "kind": "tube", "seg": 12}]}`.
  Đọc `uv.json`: đầu ≥ 200 px/m, `overlap_px` phải 0 (#220: texel hai đảo cùng phủ làm bake ghi đè và Deform Curves on
  Surface không bám mà không báo lỗi), `select_mismatch` rỗng (#212), `fold_px` càng nhỏ càng tốt (mảng tự gấp: tấm mỏng
  chưa tách mặt). Số đo chuẩn: đầu 211 px/m (p05 199), giãn p95 đầu 1,17 · thân 1,38 · chân 1,54 · đuôi 1,61, 0 texel
  chồng, 4 tile 4K cho đầu + 3 tile 2K. Đường bụng lấy theo pháp tuyến hướng xuống (bản thí nghiệm lấy theo màu bake).
- Pack theo nhóm luôn ở chế độ chọn MẶT và ẩn mặt ngoài nhóm; mọi script UV khác phải làm như vậy (#212).
- Bake màu/normal từ lưới nguồn cần Cycles (khoá GPU): bước sau, ngoài hai lệnh này.
- Mảnh rời vùng đầu (râu, lọn bờm) là chi tiết, không phải rác (#223): `mesh-clean|mesh-prep --keep-zone zones.json`. Trên
  phôi Chúc Long: râu mất 7,9 % → 0,9 % diện tích, bờm 5,6 % → 0,2 %, mảnh rời ≥ 100 tam giác giữ 7/17 → 16/17 (bản sạch
  của thí nghiệm: râu 58,5 %, bờm 29,1 %, 6/17). Phần mất do remesh solid (voxel 0,06 m) chưa sửa ở lõi.
- Rigify `limbs.spline_tentacle` (rig Rigify dựng tay, không phải `auto-rig` của lõi – lõi tự dựng xương, không dùng
  Rigify): sau khi generate, đặt mọi thuộc tính `IK_FK` của rig = 1,0 (FK) **trước** khi skin/parent mắt, răng, sừng;
  spline-IK mặc định không trùng tư thế nghỉ (đầu lệch ~4 m trên con 60 m, #206).
- Đo xuyên (lông, lưỡi, râu vào thân) bằng `phoi.penetration_report(points, V, F)` trên collider **đã biến dạng**: voxel
  đặc + distance transform, hoặc `method="winding"`; không dùng tia chẵn/lẻ hay pháp tuyến mặt gần nhất (#216: sai trên
  lưới AI tự cắt).

**Giấy phép:** trọng số Hunyuan3D 2.1 theo *Tencent Hunyuan 3D 2.1 Community License* – **không áp dụng ở EU, Anh, Hàn
Quốc**, thương mại có điều kiện. Mọi model dựng từ phôi ghi một dòng `ASSETS.md`: nguồn `hunyuan3d` (file phôi + seed),
giấy phép `Tencent Hunyuan 3D 2.1 Community` (`docs/MODELS.md`, `THIRD_PARTY.md`).

**Giới hạn đã biết:** lưới "súp tam giác" 137k–1M, 18k–56k cạnh non-manifold, 119–473 cạnh hở; vây là tấm dày, tóc/bờm vỡ
thành ~100 mảnh bay, gạc mất nhánh; tỉ lệ trôi 10–15 % với con nhiều chi; không có vảy nổi. QuadriFlow lỗi thì
`mesh-prep` tự giảm mặt (decimate) và ghi vào cảnh báo.

## Quy trình nhanh 1 cú máy (#108)

Một cú flycam 42 s (1008 khung 1080p, ~286 nghìn instance) từng mất ~10 giờ từ đường bay tới video (animatic Cycles ~2 h,
A/B ~1,5 h, render cuối ~4,3 h). Quy trình đóng băng, mục tiêu ≤ 2 giờ mỗi cú: **đường bay → playblast → (bench một lần
mỗi cảnh) → preset → mã hoá theo đoạn → publish**. Không render animatic Cycles, không A/B theo shot.

```
python tools/blender/blender.py playblast --scene <cảnh>.blend#Camera --out <dir>/playblast_v01 [--eevee] [--review <build>]
python tools/blender/blender.py bench --scene <cảnh>.blend#Camera --out <dir>/bench_v01
python tools/storage.py preflight --out <dir>/render_v01 --frames 1008 --preset cycles-fast2
python tools/blender/blender.py render --scene <cảnh>.blend#Camera --out <dir>/render_v01 --preset cycles-fast2 [--segment 240 --delete-frames]
python tools/jobs/jobs.py plan <job> --scene <cảnh>.blend --every 30 -- --preset cycles-fast2      # cú dài: theo đoạn, dừng/chạy tiếp được
python tools/jobs/jobs.py run <job> --encode
```
1. **Playblast** (Workbench 960×540; `--eevee` có ánh sáng và sương): vài phút, có `beauty.mp4`; hoặc mở cảnh trong GUI
   qua Blender MCP. Đo: Workbench toàn tuyến 2 814 khung 4,7 phút (~0,1 s/khung); bench-v2 M 0,29 s/khung.
2. **Bench một lần cho mỗi cảnh mới** (`bench`: 24 khung rải đều + 4 khung liền nhau, so với `final`): s/khung, SSIM,
   chỉ số chớp, cổng chủ thể (`--subject`), VRAM → `bench.json` + `sheet.png`, chọn preset nhanh nhất đạt ngưỡng (SSIM ≥
   0,85, chớp ≤ 1,35×; chủ thể 0,80 / 1,50×). Trước khi đo: ComfyUI rảnh không được giữ VRAM (`comfy.py free`).
3. **Preset đóng băng** (`tools/blender/render_presets.json`; `--preset`):

   | Preset | Thiết lập | bench-v2 M / L (s/khung, 2026-12-01) | Dùng |
   |---|---|---|---|
   | `final` | như file/spec (tham chiếu) | 6,98 / 8,12 | khung chuẩn, still |
   | `cycles-fast` (F4) | Cycles 1280×720, 8 spp, adaptive 0,06, bounces ngắn, sương `cheap`, motion blur, phóng Lanczos + unsharp | 2,14 / 3,12 (trượt cổng chớp trên bench-v2) | giữ nguyên để so; flycam 1008 khung 2026-11-30: **43 phút** (2,56 s/khung) so với ~4 h 15 |
   | **`cycles-fast2`** | `cycles-fast` + light tree bật, 16 spp, OIDN trên GPU | **1,08 / 2,17**, đạt mọi cổng | **mặc định cho cú dài** (1008 khung cỡ L ≈ 36 phút) |
   | `eevee-fast` | EEVEE 1080p TAA 8 | 0,40 / 0,90; SSIM chủ thể 0,57 (lông gần đen) | chỉ cảnh không có chủ thể lông; mép nước xem ghi chú dưới |
   | `playblast-wb`, `playblast-eevee` | xem chuyển động | 0,50 / – ; 0,36 / – | không phải bản cuối |
   | `cycles-fast-cmist` | `cycles-fast` + sương compositor | 1,91 / – (trượt) | chỉ khi `--bench <bench.json>` cho thấy nó đạt |

   Sàn cố định: đồng bộ depsgraph ~286 nghìn instance 1,1 s/khung (không blur) – 1,7 s (có blur) ở mọi engine và độ phân
   giải → 15 phút cho cú cỡ đó không đạt được. `render.json` ghi `profile`, `profile_sha256` (cùng hash = cùng thiết lập).
4. **Chỗ trống và mã hoá theo đoạn**: PNG 1080p của Blender ~8,3 MB/khung (1008 khung ≈ 8,4 GB). `blender.py` chạy
   `tools/storage.py preflight` trước khi lấy khoá GPU (thiếu chỗ → mã 2, chưa render); `--segment N` mã hoá mỗi N khung
   trong lúc render, ghép và **giải mã lại đếm đủ khung** ở cuối; `--delete-frames` chỉ xoá PNG của đoạn đã giải mã đủ.
   Cú nhiều phút: `tools/jobs/jobs.py` (`plan`, `run`, `redo`, `check`, `encode`, `concat`; file `STOP`, `journal.jsonl`).
   Phóng 720p → 1080p và `--segment` cần ffmpeg của Windows (`docs/setup-local-windows.md` §5).
5. **EEVEE** (`eevee-fast`): motion blur bằng vòng `frame_set` + render từng khung (+0,33 s/khung; `--anim` có blur mất
   6–13 s/khung). Phản xạ màn hình không thấy rừng sau hàng cây đầu → tia trượt ra trời chân trời sáng → dải đốm trắng ở
   mép nước bờ xa: làm tối dải chân trời của world chỉ cho tia không phải camera (Light Path), alpha nhị phân (Greater
   Than 0,5) cho lá/cỏ, nước đục có màu theo độ sâu; planar probe làm tệ hơn. Rừng sáng hơn Cycles.
6. Chưa đo (không dùng khi chưa thử): render 12 fps + nội suy RIFE; nội suy CPU `minterpolate` đo được SSIM 0,907 trên
   đoạn rung dưới tán.

Số đo và điều kiện đầy đủ: `docs/knowledge/bench-v2.md` (mốc trên cảnh chuẩn) và `docs/knowledge/benchmarks-v1.md`.

### Scatter: LOD theo cả đường bay, mã ngẫu nhiên ổn định (#109)

Phim offline: instance **tĩnh trong một cú máy**. Đổi LOD theo khoảng cách máy quay ở từng khung (kiểu game) làm thứ tự
instance xê dịch → `Object Info › Random` của mỗi instance đổi → lá chớp màu (đo: 16–22 lượt đổi LOD mỗi khung, ~86–98
nghìn instance đổi màu), Cycles báo `Topology differs`, mất motion blur, Persistent Data dựng lại.

- LOD chọn **một lần** theo khoảng cách tới cả đường bay (lưới `film_lodpath` từ mọi vị trí máy quay, Geometry Proximity):
  `--lod-mode path`. Mặc định `auto` khi có `--preset` (`path` khi máy quay chuyển động), `off` khi render không preset;
  `--camera-path <path>.json` cho cảnh `--scene` không có spec.
- Mọi biến thể ngẫu nhiên (màu `tint_rand`, cỡ, hue) là **thuộc tính lưu sẵn** từ hash ổn định, shader đọc bằng node
  Attribute kiểu Instancer. **Cấm `Object Info › Random` trên instance có LOD.**
- Kiểm và sửa: `blender.py check --scene <cảnh>.blend [--strict]` (cảnh báo host LOD theo khung, shader đọc Object Info
  Random), `blender.py lod-check --scene <cảnh>.blend --frames 59,60,61,62` (lượt đổi LOD và đổi mã ngẫu nhiên giữa các
  khung liền nhau, không render), `blender.py lod-fix <cảnh>.blend --out <cảnh>_lod.blend` (LOD đường bay + `tint_rand` +
  Attribute Instancer, file gốc không đổi), `blender.py flicker <thư mục PNG|mp4>` (chỉ số chớp, CPU).
- Đo A/B 24 khung 1080p, 286 076 instance (2026-11-29): LOD theo máy quay 18,1–19,9 s/khung, 16,3 lượt đổi mỗi khung; LOD
  đóng băng 11,4–14,2 s/khung, 0 lượt đổi, hết cảnh báo topology.
- Không gộp cỏ/bụi thành lưới theo ô (129 667 instance → 83,5 triệu tam giác: hết VRAM trong EEVEE, 3/8 khung đen); giữ
  instance.

### Sương thể tích: công thức rẻ (#110)

Hộp sương lớn (90 km × 600 m, Principled Volume + noise) chiếm ~68 % thời gian khung Cycles (12,9 → 4,1 s khi bỏ);
`volume_step_rate` một mình không đổi gì. Đo trên cùng khung, Cycles 1080p 28 spp, RTX 5070 Ti (2026-11-30):

| Biến thể | s/khung | SSIM so với gốc |
|---|---|---|
| gốc (90 km, noise, MIS) | 12,9 | 1 |
| khối 90 → 20 km | 11,6 | 0,994 |
| **`cheap`**: lấy mẫu DISTANCE + khối 20 km + bỏ noise + step 4 / 128 bước | **8,3** | **0,986** |
| DISTANCE + bỏ noise + step 2 / 256 | 8,5 | 0,987 |
| mật độ hằng (không marching) | 5,8 | 0,938 |
| DISTANCE mà còn noise (bỏ MIS) | 232 | – (**tránh**) |
| không sương | 4,1 | – |

- `--mist cheap|final|keep|compositor|hide` của `render` (mặc định: của preset, không thì `keep`); `shot3d.json`:
  `world.mist_volume`. `cheap` bó hộp sương theo vùng máy quay thấy dọc đường bay, không phủ cả bản đồ; `final` = MIS +
  noise, step 1 / 1024. Mã (`tools/blender/mist.py`) từ chối DISTANCE kèm noise.
- Sương compositor (pass Mist) rẻ nhất nhưng đổi hình: chỉ sau khi `bench` so SSIM. Trên bench-v2 M `cycles-fast-cmist`
  trượt (độ sâu mặc định 8 km làm sương gần như mất trên cảnh 2 km).
- EEVEE: sương froxel giới hạn 3 km cho hình gần giống, gần như không tốn.
- Viewport xám khi hộp sương bao kín góc nhìn: `blender.py gui … --hide-mist` (ẩn trong viewport, render giữ sương).

## Chuẩn chuyển động (#86)

Mọi model có action phải qua số đo trước khi render (khâu 4, trước khâu 5). Mã: `tools/blender/motion.py` (toán, ngưỡng),
`motion_probe.py` (lấy mẫu trong Blender), `motioncli.py` (lệnh), thư viện rig `tools/blender/rigs/`.

```
python tools/blender/blender.py motion-check <model>.blend#<Collection> [--action TÊN ...] [--json <tên>_motion.json]
python tools/blender/blender.py motion-test <model>.blend#<Collection> --out out/<project>/<id>/renders3d/motion-<asset>/
python tools/blender/blender.py rig-demo wing|leg|serpent|spring --out <dir> [--broken BIẾN_THỂ]
```
- `motion-check`: Blender nền trên CPU, không khoá GPU, không render gì; đo mọi action. Mã thoát 0 = mọi số trong
  ngưỡng · 1 = có số vượt ngưỡng (hoặc Blender lỗi) · 2 = từ chối.
- `motion-test`: `motion-check` (`motion_check.json`) + một clip độ phân giải thấp cho mỗi action và mỗi góc nhìn
  (`<action>_<view>.mp4`, mặc định `--views side,front`, `--size 640x360`, sàn có vạch để thấy trượt chân) + `motion.json`,
  trong một lượt GPU. Số đo FAIL vẫn ra clip (để nhìn thấy lỗi) nhưng lệnh thoát 1.
- `rig-demo`: rig mẫu chạy được (action `flap`, `walk`, `undulate`, `follow`) trong một `.blend` mới + `rig.json`: điểm
  bắt đầu của script rig và là fixture của test. `--broken` dựng biến thể cố ý sai để thấy số đo bắt lỗi: `wing` có
  `hinge`, `penetrate`, `wrap`; `leg` có `slide`, `wrap`; `serpent` có `kink`, `wrap`; `spring` có `linear`, `wrap`.

| Số đo (`motion_check.json`) | Nghĩa | Ngưỡng | Cờ đổi ngưỡng |
|---|---|---|---|
| `slide_mm` | bàn chân trôi trong lúc đang chạm đất (mm) | 5 | `--max-slide-mm` |
| `kink_deg` | đường tâm thân gập tại một điểm thay vì cong đều ("gãy khúc", độ) | 6 | `--max-kink-deg` |
| `pop_deg` | độ cong của đường tâm nhảy giữa hai khung (độ/khung) | 6 | `--max-pop-deg` |
| `penetration` | cặp mặt xuyên nhau mới so với tư thế nghỉ | 0 | `--max-penetration` (`--no-penetration` bỏ đo) |
| `linear_ratio` | tỉ lệ key `LINEAR`/`CONSTANT` trên các đường cong transform thưa key | 0,05 | `--max-linear` |
| `jerk_ratio` | sai phân bậc ba lớn nhất của đường đi xương chính so với mức điển hình của chính nó (lần trung vị) | 12 | `--max-jerk-ratio` |
| `rot_step_deg` | bước quay lớn nhất của một kênh quay (độ/khung; lỗi kiểu mục "Góc quay unwrap") | 90 | `--max-rot-step` |

Ngưỡng được cân trên bộ `rig-demo`: rig đúng qua có dư, biến thể `--broken` phải trượt. Đổi ngưỡng bằng cờ chỉ khi đạo
diễn cho phép và ghi lý do vào báo cáo.

Luật dựng rig (`tools/blender/rigs/build.py`):
- thân dài skin bằng trọng số **B-spline trên 3–4 xương + Preserve Volume**, không bao giờ một hai xương mỗi đỉnh;
- bake action bằng key **Bezier** (hoặc key ở mọi khung), không để `LINEAR`;
- mọi góc lấy từ `atan2` phải unwrap trước khi ghi key (mục "Góc quay unwrap");
- ghi tên xương chạm đất, xương sống và xương chính vào thuộc tính của armature `film_feet`, `film_spine`, `film_main`
  để `motion-check` tự tìm (không có thì chỉ ra bằng `--feet`, `--spine`); mỗi action có `label_vi`.

Số đo FAIL thì sửa rig hoặc keyframe rồi đo lại; không render, không nhờ clip AI che.

## Lấy nét và rack focus (#79)

Khối `camera.dof` của `shot3d.json` (kiểm bằng `tools/blender/spec.py`, áp từng khung bằng `scene.py`):

| Khóa | Nghĩa | Mặc định, khoảng |
|---|---|---|
| `enabled` | bật DOF | `true` |
| `fstop` | khẩu độ | 2,8; 0,5–128 |
| `focus` | đích nét: id asset · `<asset>.<xương\|object>` · số mét · `[x, y, z]` | bắt buộc khi không có `keys` |
| `blades`, `rotation`, `ratio` | số lá khẩu (0 = tròn, hoặc 3–16), góc xoay lá (−180…180), tỉ lệ bokeh (0,25–4) | 0, 0, 1 |
| `space` | rack chạy đều theo `diopter` (1/d, như vặn vòng nét) hay `distance` (mét) | `diopter` |
| `ease` | ease mặc định giữa các key | `ease` của camera |
| `keys` | rack focus: `[{t, focus, fstop?, ease?}]`, `t` tính bằng giây, nằm trong shot và tăng dần | không có = nét cố định |

- Khoảng nét đo lại **ở mỗi khung**: đích đang di chuyển vẫn nét; giữa hai key, rack đi từ khoảng cách hiện tại của đích
  này sang của đích kia. Trước key đầu và sau key cuối giữ nguyên.
- `ease` của một key định hình đoạn tới key kế tiếp; `hold` giữ nét của key đó tới key sau rồi nhảy (snap).
  `fstop` giữa hai key đổi theo stop (nội suy log).
- Khoảng nét là độ sâu dọc trục nhìn của máy quay (mặt phẳng nét qua đích). Đích nằm ngang hoặc sau máy quay: nét đặt ở
  0,05 m và khung đó ghi `behind` trong `pose.json`.
- Đích là id asset không kèm xương: ngoài Blender tính tại vị trí asset + nửa chiều cao danh định; trong Blender, xương
  hay object được đọc từ cảnh đã đặt tư thế.
- Kiểm trước khi render: `python tools/blender/blender.py check <shot3d.json> --deep` (đặt tư thế mọi khung, không render,
  ghi `pose.json` với nét từng khung). Đích nét gọi tên một xương/object mà asset không có là lỗi, dừng trước mọi khung.
- `render.json` ghi khối `dof` (nhật ký nét từng khung: `distance_m`, `fstop`, `target`). `--no-dof` của
  `render|still|keyframes` render sắc nét, không áp `camera.dof`: dùng cho khung khoá đưa sang clip H3 / Qwen-Edit (làm
  nhoè sau).

## Góc quay unwrap (#111)

Góc lấy từ `atan2` nhảy từ −π sang +π giữa hai khung; Blender nội suy thành một vòng 360° trong một khung và motion blur
kéo nhoè cả vật. Luật:

- Unwrap trước khi ghi key: `motion.unwrap(values)` cho cả chuỗi, `motion.unwrap_to(prev, value)` khi ghi từng khung
  (`tools/blender/motion.py`; `period=360` khi làm việc bằng độ; trong Blender `Euler.make_compatible` làm cùng việc).
  Hướng đi theo đường (`anim.path` với `face_path`) đã được `spec.py` unwrap sẵn.
- Phép kiểm (`motion.rotation_jumps`) xét từng kênh Euler. **ERROR**: một bước > 90°/khung mà đồng thời là gai (> 10 lần
  bước trung vị của kênh) hoặc là số nguyên vòng (360·k ± 20°). **WARN**: bước > 90°/khung khác (quay nhanh có key mọi
  khung: nguy cơ hiệu ứng bánh xe), hoặc gai > 20°/khung trong chuyển động chậm. Quaternion đổi dấu giữa hai key (tích vô
  hướng âm) cũng là ERROR.
- Nơi chạy: `render|still|keyframes` dừng trước khi render khi có ERROR; `--allow-rotation-jumps` hạ thành cảnh báo (chỉ
  khi đạo diễn cho phép) và `render.json` vẫn ghi `checks.rotation` + `rotation_jumps_allowed`. `check <shot3d.json>
  --deep` báo cùng phép kiểm mà không render; `motion-check` đo `rot_step_deg` của từng action.

## Blender MCP và script nền (#112, #232)

| Việc | Công cụ |
|---|---|
| Dựng và sửa model lặp nhanh (lưới, UV, rig, node, đặt bộ phận), mỗi agent một Blender riêng | **Phiên MCP nền của agent**: `blender.py mcp-session start|call|stop|list` (cổng 9881–9889, CPU, không render). Đo 2026-12-02: `start` 2 s, mỗi `call` 1,1–1,7 s, cảnh giữ trong bộ nhớ giữa các lệnh |
| Soi cảnh, chỉnh look/vật liệu/ánh sáng, đặt và thử máy quay, soi lỗi, chụp viewport, khởi động một việc | **Blender MCP** trong GUI (`mcp__blender__*` của phiên chính, hoặc `python tools/blender/mcp_call.py <tool>` giữa phiên và trong subagent). Đo: ~2 s mỗi lệnh nhỏ, still Workbench ~1,3 s, EEVEE 960×540 1–5 s |
| Render dài, turntable, khung khoá, bench, mọi thứ ra file của tập | **Script nền**: `blender.py …` (tự lấy khoá GPU, kiểm chỗ trống, ledger, không ghi đè). Một lệnh MCP chờ tối đa 300 s và không qua khoá GPU → không render sản phẩm qua MCP |

**Phiên MCP nền của agent** (`tools/blender/mcp_session.py`; subagent không có công cụ `mcp__blender__*` nên đây là
đường lặp nhanh của nó):
```
python tools/blender/blender.py mcp-session start [<file>.blend] [--allow-render]     # FILM_AGENT=<tên agent> chọn cổng
python tools/blender/blender.py mcp-session call --code-file <bước>.py [--timeout 120] # script gán result = {...}
python tools/blender/blender.py mcp-session call get_objects_summary                  # công cụ MCP khác
python tools/blender/blender.py mcp-session list
python tools/blender/blender.py mcp-session stop
```
- Cổng 9881–9889, mỗi agent (`--agent`, không có thì `FILM_AGENT`, không có nữa thì `main`) giữ **một** phiên; cổng khoá
  bằng file trạng thái trong `out/_mcp/sessions/` của checkout chính (mọi worktree dùng chung; `FILM_MCP_DIR` để đổi).
  **Cổng 9876 là GUI của chủ lab: bị từ chối.**
- `start` mở `blender --background` với `tools/blender/pathguard.py` (không ghi ra ngoài lab/C:) và
  `tools/blender/mcp_guard.py`; Blender nền đệm stdout nên "sẵn sàng" = nối được TCP vào cổng (`--wait`, mặc định 90 s).
- **Không render trong phiên**: lệnh có `bpy.ops.render.*`, `bpy.ops.object.bake`, công cụ `render_*` và chụp màn hình
  bị từ chối trước khi gửi (mã 2); render khởi động bằng đường khác thì `mcp_guard.py` kết thúc phiên (cảnh chưa lưu
  mất). `start --allow-render` chỉ cho still Workbench/EEVEE ≤ 960×540; Cycles, bake và mọi bản ra file của tập luôn đi
  qua `blender.py` dưới khoá GPU.
- `call --timeout` là hạn đồng hồ của cả lệnh (mặc định 120 s, tối đa 300 s). Hết hạn: Blender không ngắt được nên
  **phiên bị dừng** (mã 124; `--keep-on-timeout` để giữ) → lưu `.blend` vào `out/` sau mỗi mốc, chia việc dài thành nhiều
  lệnh, việc dài hơn 300 s chạy bằng script.
- Kết quả chỉ là biến `result` (dict); `print` vào log `session_<cổng>.log`. Script ném lỗi → mã 1.
- `stop` khi xong việc (không để phiên mồ côi). Phiên mà Blender đã chết tự được dọn; `start` dừng phiên không dùng quá
  6 giờ (`FILM_MCP_IDLE_MAX_H`). Một tiến trình chỉ bị dừng khi dòng lệnh của nó chứng minh nó là phiên đó; cổng trong
  dải đang nghe mà không có file trạng thái (không do `mcp-session` mở) không bao giờ bị đụng.

**GUI của chủ lab (cổng 9876):**
- Mở GUI có MCP: `python tools/blender/blender.py gui <file>.blend [--frame N] [--camera-view] [--hide-mist]` (Blender
  `--online-mode`, chờ cổng 9876). Trạng thái: `blender.py mcp-status`; bản vá stdin Windows: `blender.py mcp-patch`.
- Kết quả của `execute_blender_code` trả qua biến `result` (dict); `print` không về.
- Không factory-reset, không đóng GUI của chủ lab; model/rig mới được **append vào một scene mới** trong GUI để chủ lab
  xem. Agent không dùng cổng 9876 trừ khi đạo diễn giao.
- Sự cố: `docs/RUNBOOK.md` mục "Blender MCP".

## Sa bàn: địa hình trần, kit, scatter theo luật, hành lang chi tiết (#101)

Hướng của chủ dự án (2026-11-27): không dựng sa bàn 3D từ một ảnh phức tạp có sẵn cây. Dựng **địa hình trần** trước (độ
mấp mô, lòng sông; DEM thật qua `tools/georef.py` – mục dưới – hoặc ảnh clay/heightmap qua `tools/env/env.py saban`), rồi
bồi chi tiết bằng model chuyên cho từng loại vật:

| Vật | Nguồn |
|---|---|
| Núi karst, đá lớn | Hunyuan3D 2.1 (phôi đặc) |
| Nhà, kiến trúc, tre, vật có phần mỏng | TRELLIS.2 (`comfy.py run trellis2`, GLB có PBR) |
| Cây | Modular Tree 5.6 (extension Blender đã cài trên máy chủ lab, GPL-3; preset mặc định ra lưới rất nặng), cây CC0 |
| Đá nhỏ | scan CC0 (`tools/assets.py`) |
| Ruộng, đất | PBR CC0 |
| Nước | shader (lòng sông + hấp thụ theo độ sâu) |

```
python tools/env/env.py plate-check <ảnh>.png                                  # ảnh cho hình học phải rõ, sáng, không thời tiết
python tools/env/env.py saban <ảnh clay|heightmap>.png --out <dir> [--kind moge|heightmap] [--size-m 3000] [--regions <bản đồ vùng>.png]
python tools/env/env.py kit add <kit> --id <id> --kind <loại> --lod0 <x>.glb --height-m <H> --source <nguồn> --licence "<giấy phép>"
python tools/env/env.py kit lod <kit> --id <id>
python tools/env/env.py kit check <kit>
python tools/env/env.py kit index <kit>                                        # kit.json + KIT-INDEX.md
python tools/env/env.py scatter --terrain <dir>/terrain.npz --kit <kit>/kit.json --rules rules.json --out <dir>/S_v01.npz --flight flight.json
python tools/env/env.py corridor --flight flight.json --terrain <dir>/terrain.npz --scatter <dir>/S_v01.npz --out <dir>/corridor.json
python tools/blender/blender.py scatter <dir>/S_v01.npz --kit <kit>/kit.json --terrain <dir>/terrain.npz --out <dir>/saban_v01.blend [--water]
python tools/env/env.py demo --out <dir> [--blend]                             # sa bàn mẫu không GPU, không tải: 3 loại asset, luật, đường bay, corridor PASS
```
- **Kit** (`out/<project>/assets/kit/`): mỗi asset có LOD0 + LOD1 (`kit lod` tạo khi thiếu), tỉ lệ mét, nguồn, giấy phép;
  nhà mà máy quay bay xuyên qua phải có nội thất (`--interior`).
- **Scatter theo luật** (độ dốc, độ cao, vùng của bản đồ vùng, bố cục làng/đường): với `--flight`, LOD của mỗi instance
  chọn một lần theo khoảng cách tới đường bay (`--near`, `--mid`, `--far`) – cùng luật với mục LOD ở trên.
- **Hành lang chi tiết** (`corridor`): trong `--near` mét quanh đường bay không có instance LOD nhẹ, lỗ lưới hay địa hình
  không tin được; máy quay cao hơn mặt đất ít nhất `--clear`; báo cáo theo từng giây, thoát 1 khi FAIL.
- Chưa có: sa bàn thật của một tập dựng bằng chuỗi này trên GPU (mới có `demo` tổng hợp), bộ sinh nhà có nội thất,
  đánh giá HunyuanWorld 1.0 (`docs/BACKLOG.md`).

## Bối cảnh từ style frame

Bài học Q1·T3 (2026-11-27, #94): đội dựng lại bối cảnh từ đầu cho ba cảnh và kết quả kém hơn chính cảnh Blender thô của
style frame đã duyệt – vách đỏ Đan Hà thành "trụ hồng", dãy núi răng cưa thành hình nón Phú Sĩ, vách đá như tháp gạch, vòm
hang là một thẻ phẳng – trong khi cảnh gốc của style frame vẫn còn nguyên. Vì vậy:

1. **Điểm xuất phát là cảnh của style frame:** `out/<project>/locations/<slug>/<slug>_style.blend` + script đã dựng nó
   (cột "Cách làm" của `STYLE-FRAMES.md`). Mở, lưu thành `<slug>_v<NN>.blend`; `_style.blend` chỉ đọc.
2. **Mở rộng ra camera các shot** dùng bối cảnh (`E-<slug>` trong `shots.csv`, `shots3d/s<NN>.json`): thêm phần cảnh
   máy quay thấy, giữ nguyên bố cục và ánh sáng đã duyệt.
3. **Nâng chi tiết sau cùng:** khe nứt, vật liệu scan CC0 (`tools/assets.py`), matte cho chân trời xa. Dựng từ đầu chỉ khi
   bối cảnh không có style frame (ghi lý do vào `NOTES.md` và cột Lý do của bảng đối chiếu).
4. **Cổng tự kiểm trước khi trình:** render ở camera của style frame,
   `python3 tools/styleframes.py compare <tập>/review/styleframes/<khung sf>.png <render>.png --board <tập>/review/styleframes/<id>_<slug>_vs-sf_v<NN>.png --label <slug>`,
   một dòng trong bảng `## Bối cảnh đối chiếu` của `STYLE-FRAMES.md` (mẫu `templates/episode/STYLE-FRAMES.md`). `DRIFT`
   = lệch độ nhạt, tương phản, bão hoà hay bảng màu: ghi lý do (cố ý) hoặc sửa rồi so lại; không nộp ảnh `DRIFT` không lý
   do. Số đo không thay mắt: chủ dự án vẫn duyệt bằng ảnh, bảng so chỉ đặt cạnh.

Lỗi đã gặp, soi trước khi nộp:

| Lỗi | Dấu hiệu | Cách tránh |
|---|---|---|
| Lưới Hunyuan đè máy quay | khối đá chắn ống kính, mặt trong lộ ra ở shot gần | đặt phôi theo camera của shot, cắt phần trong frustum gần |
| Chân khối cắt phẳng | đường cắt thẳng ở chân vách, khối "đặt lên" mặt đất | chôn chân khối xuống nền, phủ đá vụn/cỏ, sương chân núi |
| Đá mịn như đất nặn | bề mặt không vân, bóng đều | displacement + vật liệu scan, khe nứt theo hướng phân lớp |
| Thẻ matte lặp | cùng một dải núi xa lặp lại, mép thẻ thấy được | nhiều thẻ khác nhau, xoay/lật, sương che mép, một thẻ một độ xa |
| Sai hình thể địa chất | "trụ hồng" thay vách Đan Hà, nón Phú Sĩ thay dãy răng cưa | so silhouette với style frame và ảnh tham chiếu (`LOCATION-REFS.md`) trước khi tô |

Ví dụ trong dự án (dữ liệu dự án, không nằm trong repo): công thức bối cảnh đàn tế, file LOCATION-RECIPE.md trong thư mục
film3d-blender/dan-te của tập Q1·T3 – thứ tự dựng, camera, vật liệu, matte, số đo so với style frame.

## Bố cục từ địa lý thật (`tools/georef.py`)

Sa bàn (bối cảnh rộng: dãy trùng điệp, sông, ruộng, làng) có thể lấy **bố cục** từ một vùng có thật bằng dữ liệu mở
(#104), thay cho dựng tay từ đầu. Dữ liệu quyết định bố cục (dãy, thung lũng, lòng sông, làng, đường); công cụ của lab
quyết định **hình vách và đỉnh**: DEM 30 m quá mềm (thử nghiệm 2026-11-28: 11–18 % diện tích dốc hơn 45° so với 31 % ở sa
bàn dựng tay) nên `build` dựng vách bằng `--steep`, `--cliff`, chi tiết ridged, lọc xói mòn `--erosion`, rồi Hunyuan cho
khối đá chính khi cần.

1. `python3 tools/georef.py plan --center <lat>,<lon> --size-km 6 --out out/<project>/georef/<slug>` – không gọi mạng: ô
   DEM/WorldCover, cửa sổ, dung lượng ước lượng, dòng credit. Báo chủ lab dung lượng, **hỏi trước khi tải**.
2. `python3 tools/georef.py fetch … --yes` chỉ sau khi chủ lab đồng ý (đọc cửa sổ bằng range request: vài MB mỗi lớp).
   Ô DEM đã có trên máy: `--dem-file <tile.tif>` (không tải, không cần `--yes` cho lớp đó).
3. `python3 tools/georef.py build --out out/<project>/georef/<slug> --grid 1280 --cliff 0.85 --erosion 12 --preview` →
   `build_v<NN>/terrain.npz` (khoá như `k3_terrain.npz`: `height` float32, hàng 0 = bắc, `size_m`, `river`,
   `water_level`), `region/region.npz` (`cls` 0 rừng · 1 ruộng lúa · 2 làng · 3 sông · 4 bãi cát · 5 đá · 6 cỏ, `names`),
   `region/layout.json` (làng, đường, nhà từ OSM), `vectors.json`, `s2_rgb.png` + `palette.json` (màu tham chiếu),
   `georef.json` (gốc toạ độ = tâm, x đông, y bắc, cùng hệ với `route.json` của flycam). Mỏ đá / khu công nghiệp gần vách
   (WorldCover xây dựng/đất trống cạnh dốc > 35°) được thay bằng đá/rừng (`--keep-quarries` để giữ).
4. Ghi credit vào `ASSETS.md`: `python3 tools/georef.py credits --out out/<project>/georef/<slug> --markdown`.

**Ảnh Google Maps/Earth, Bing, Esri, Mapbox không bao giờ là đầu vào dựng** (điều khoản cấm thu thập tự động và tạo nội
dung từ ảnh của họ): chỉ làm tham chiếu tinh thần cho người xem, như ảnh sách của chủ dự án. Nguồn, giấy phép, định dạng:
`tools/geo/README.md`.
