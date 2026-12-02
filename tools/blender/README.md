# Render 3D tại chỗ bằng Blender (`tools/blender/`)

Dựng shot từ model 3D và render bằng **Blender 5.x chạy nền (headless)** trên máy của chủ dự án: cảnh mô tả trong một
file `shot3d.json` (asset, chuyển động máy, look, ánh sáng) → chuỗi PNG + `beauty.mp4` + các pass điều khiển (depth,
normal, line, mask) + `render.json`. **Miễn phí, local**: không API, không mạng, không tính vào trần ngân sách. Thiết kế:
`docs/superpowers/specs/2026-11-25-local-engines-design.md` §4.3; nghiên cứu: `docs/superpowers/research/2026-11-25-blender-comfyui.md` §B.

| File | Chạy ở đâu | Việc |
|---|---|---|
| `blender.py` | Python ngoài Blender (Windows 3.12–3.14, Linux 3.12; chỉ thư viện chuẩn) | CLI: `find`, `check`, `render`, `still`, `turntable`, `keyframes`, `lookbook`, `mesh-prep`, `mesh-check` |
| `meshcheck.py` | Python ngoài Blender (numpy + Pillow) | đọc GLB, báo cáo lưới (lỗ, cạnh non-manifold, mảnh rời), bóng mesh, IoU với concept, bảng so sánh |
| `meshprep.py` | trong Blender | phôi ảnh → 3D: voxel remesh, xoá mảnh vụn, QuadriFlow/decimate, xuất `_prep.glb` + `.blend` |
| `spec.py` | cả hai phía (Python của Blender là 3.13) | kiểm `shot3d.json` (lỗi dạng `đường dẫn: lý do`), giá trị mặc định, số khung, toán đường máy quay |
| `scene.py` | trong Blender | dựng cảnh từ spec, đặt máy quay từng khung, compositor, render, ghi `render.json` |
| `looks.py` + `looks.json` | trong Blender | vật liệu, world, mặt trời, quản lý màu, nét mực Freestyle theo look |
| `presets.py` | trong Blender | asset thủ tục: `mountains`, `rocks`, `pines`, `water`, `ground`, `giot` |
| `demo/*.json` | | ba shot mẫu nhỏ (xem dưới) |
| `motioncli.py`, `fastcli.py`, `scenecli.py`, `creature.py`, `benchcli.py`, `mcp_session.py` | Python ngoài Blender | module CLI nạp vào `blender.py` (`CLI_MODULES`): các lệnh ở mục "Lệnh của các module CLI" |
| `mcp_session.py`, `mcp_guard.py` | ngoài / trong Blender | phiên Blender MCP nền riêng của từng agent (cổng 9881–9889); guard từ chối render trong phiên |
| `mcp_call.py`, `mcp_setup.py`, `gui_start.py` | ngoài / trong Blender | gọi một công cụ MCP từ script; tìm server + add-on, bản vá stdin Windows; script khởi động của `blender.py gui` |
| `pathguard.py`, `gpudevice.py` | trong Blender | chặn ghi ra ngoài lab / lên C:; chọn thiết bị Cycles (chỉ GPU) |

## Chạy ở đâu

- Chỉ trên **máy Windows của chủ dự án** trong phiên Claude Code local (RTX 5070 Ti). Phiên cloud không có Blender:
  `blender.py find` thoát 1, các test render thật tự bỏ qua.
- Tìm Blender theo thứ tự: `$FILM_BLENDER` (đặt mà sai đường dẫn là lỗi, không tìm tiếp) → `blender` trên PATH → bản mới
  nhất `C:\Program Files\Blender Foundation\Blender */blender.exe` → `/Applications/Blender.app/Contents/MacOS/Blender`
  → `/usr/bin/blender`.
- Blender luôn chạy đúng một kiểu: `blender -b --factory-startup --python-exit-code 1 -P tools/blender/scene.py -- --spec S --out D [...]`
  (`--factory-startup`: không đọc cài đặt người dùng, kết quả lặp lại được; lỗi Python → mã thoát 1).
- **EEVEE** (mặc định) cần GPU trong phiên desktop đang đăng nhập. Nếu EEVEE hỏng sau khi cảnh đã dựng mà chưa ra khung
  nào, `blender.py` tự render lại bằng **Cycles trên GPU** và ghi `fallback` vào `render.json`. `--engine cycles` chọn
  Cycles ngay.
- **Thiết bị: chỉ GPU, không bao giờ CPU** (#115, `gpudevice.py`). `--factory-startup` xoá cài đặt "Compute Device" nên
  mỗi lần chạy `scene.py`, `blendscene.py` (`--scene`), `paintproj.py` (clay, bake) đều đặt **OptiX tường minh**, chỉ bật
  GPU OptiX (ô CPU tắt, không render lai CPU+GPU), ghi dòng `Cycles device OPTIX: <GPU>` vào log và `device` thật vào
  `render.json`. `FILM_BLENDER_DEVICE=CUDA` chọn CUDA; `CPU` hay giá trị khác bị từ chối. Thứ tự kiểm:
  1. `blender.py`, **trước khi lấy khoá GPU**: `FILM_BLENDER_DEVICE` sai/`CPU`, hoặc `nvidia-smi -L` chạy được mà không
     liệt kê GPU nào (driver chết) → mã 2, chưa render, không vé hàng đợi (máy không có `nvidia-smi`: để Blender kiểm);
  2. trong Blender, trước khi dựng cảnh: không có backend/GPU loại đó → in `film-blender: no GPU: …`, thoát 4;
     `blender.py` đổi thành mã 2 ("Blender found no GPU …"), không chạy lại bằng engine khác.
  3. sau render: `render.json` của Cycles phải ghi `device` OPTIX/CUDA (hàm `check_device()` của `blender.py`, cả `fastcli`:
     render nhanh, still, bench), không thì mã 1 (khung giữ lại nhưng không nhận).
  Lỗi GPU/driver: tìm nguyên nhân (`nvidia-smi`, `python tools/gpu_health.py report --hours 2`), không lách bằng CPU.
  `paintproj.py --cpu` bị từ chối (thoát 4). `FILM_BLENDER_FAKE_NO_GPU=1` giả "không có GPU" (chỉ để test đường từ chối).
- **Khử nhiễu Cycles: OIDN trên GPU** (#185, chủ lab duyệt 2026-12-01): `scene.py` và `blendscene.py` (`--scene`, cả file
  `.blend` tự đặt CPU) bật `cycles.denoising_use_gpu` (`DENOISE_ON_GPU`) trước khi áp preset; preset có
  `cycles.denoising_use_gpu` thì preset thắng. Giá trị thật ghi vào `render.json` (`denoising_use_gpu`). Bench-v2: 2,13 →
  0,96 s/khung ở 720p (`docs/knowledge/bench-v2.md`).
- **Việc CPU không giữ khoá**: phần Blender của `mesh-prep` (`meshprep.py`) và `mesh-clean` (`meshclean.py`) chạy ngoài
  khoá GPU; chỉ turntable sau đó lấy khoá. `motion-check`, `auto-rig`, `mesh-regions`, `paintproj.py --mode uv` cũng không
  lấy khoá.
- **Hàng đợi GPU**: `render`, `still`, `turntable`, `keyframes`, `lookbook` giữ khoá GPU chung của lab
  (`tools/gpu_run.py`, `out/_gpu/gpu.lock` của bản checkout chính, mọi worktree dùng chung) trong lúc Blender chạy; job khác
  đang giữ thì chờ và in `waiting for the GPU (held by …)`. `--dry-run`, `check`, `find` không lấy khoá.
  `FILM_GPU_WAIT=<giây>` từ chối (mã 2, chưa render) khi chờ quá; `FILM_GPU_QUEUE=0` tắt hàng đợi. Xem ai giữ:
  `python tools/gpu_run.py status`. Job giữ khoá mà GPU nhàn (< 5 % trong 60 s, `FILM_GPU_IDLE_WARN`) → cảnh báo trong
  log và dòng `WARNING: GPU idle …` dưới người giữ trong `status` (không tự dừng job; thường là đang nạp cảnh lớn, hoặc
  lỗi render CPU).

## Lệnh

```bash
python tools/blender/blender.py find                                    # đường dẫn + phiên bản (thoát 1 khi không có, 3 khi hỏng)
python tools/blender/blender.py check tools/blender/demo/ink-wash-mountains.json   # chỉ kiểm spec, không cần Blender
python tools/blender/blender.py render <shot3d.json> --out <thư mục> --preview      # bản nháp 960 ngang, 12 fps, ít sample
python tools/blender/blender.py render <shot3d.json> --out <thư mục>               # bản cuối theo spec (1920x1080, 24 fps)
python tools/blender/blender.py render <shot3d.json> --out <thư mục> --frames 1:24 --engine cycles --passes depth mask
python tools/blender/blender.py still <shot3d.json> --frame 60 --out <file>.png [--size 1344x768] [--look clay]
python tools/blender/blender.py keyframes <shot3d.json> --out <thư mục> [--size 864x480]   # first.png + last.png + keyframes.json
python tools/blender/blender.py turntable preset:giot --out <thư mục> --look clay [--seconds 4] [--preview]
python tools/blender/blender.py turntable <model>.glb --out <thư mục>
python tools/blender/blender.py turntable <model>.blend#<Collection> --out <thư mục> --look realistic --frames 72 \
    --samples 64 [--fill 0.7] [--front 180] [--stills front,34,side,head] [--hdri <studio>.hdr]   # turntable duyệt G2
python tools/blender/blender.py lookbook --out <thư mục> [--spec S] [--frame N] [--size 960x540]
python tools/blender/blender.py mesh-check <mesh>.glb [--concept <concept>.png] [--view front|side|back] [--sheet s.png] [--json r.json] \
    [--fov 20 [--yaw-search 10:5]] [--porosity] [--vcol] [--fix-vcol <mới>.glb [--vcol-decode auto|1|2]]
python tools/blender/blender.py mesh-prep <c>_raw_v01.glb --out <thư mục> [--concept <concept>.png] [--voxel auto|SIZE|0] \
    [--quad-faces 20000 | --decimate N] [--min-island 0.002] [--keep-zone zones.json [--keep-min-verts 30]] [--no-turntable] \
    [--stills front,34,side] [--frames 72] [--preview]
python tools/blender/blender.py retopo <lưới kín>.glb|.obj|.blend --out <thư mục> [--object TÊN] [--faces 70000] [--adaptivity 1] \
    [--from-obj <đã remesh>.obj] [--labels regions.npz --drop-labels horn_l,horn_r] [--bands 10] [--remesher-timeout 1800]
python tools/blender/blender.py uv <thân>.blend --out <thư mục> [--object TÊN] [--regions uv_regions.json] [--thin-group part_thin] \
    [--px-per-m 200] [--overlap-res 1024] [--check-only]
```

### Lệnh của các module CLI

`blender.py` nạp thêm lệnh từ các module trong `CLI_MODULES`; `python tools/blender/blender.py <lệnh> --help` in cờ đầy đủ,
docstring đầu mỗi module là tài liệu gốc.

| Lệnh | Module | Việc | GPU |
|---|---|---|---|
| `playblast (<shot3d.json> \| --scene F.blend[#Cam]) --out D [--eevee] [--size 960x540] [--frames A:B]` | `fastcli.py` | duyệt chuyển động trong vài phút (Workbench, hoặc EEVEE với `--eevee`) thay cho animatic Cycles | khoá GPU |
| `bench (<shot3d.json> \| --scene F.blend[#Cam]) --out D [--presets a,b] [--reference final]` | `fastcli.py` | một lần mỗi cảnh mới: s/khung, SSIM so với bản tham chiếu, chỉ số chớp, VRAM → `bench.json`, preset nhanh nhất còn đạt | khoá GPU |
| `flicker <thư mục khung \| clip.mp4> [--start N --count M] [--json F]` | `fastcli.py` | chỉ số chớp giữa các khung liên tiếp | không (CPU) |
| `lod-check (<shot3d.json> \| --scene F.blend[#Cam]) --frames A,A+1,B,B+1` | `fastcli.py` | đếm lượt đổi LOD và đổi `random_id` giữa các khung liên tiếp, không render | không |
| `lod-fix <in.blend> --out <new.blend> [--camera-path P.json]` | `fastcli.py` | sửa cảnh một lần: LOD theo cả đường bay + thuộc tính `tint_rand`, lưu thành file mới | không |
| `gui <file>.blend [--frame N] [--camera-view] [--hide-mist] [--port 9876]` | `fastcli.py` | mở GUI với `--online-mode` cho add-on Blender MCP, chờ cổng | GUI |
| `mcp-status [--json]` · `mcp-patch [--yes]` | `fastcli.py` | server `blender-mcp`, add-on, bản vá stdin Windows (`mcp_setup.py`) | không |
| `mcp-session start [F.blend] [--allow-render]` · `call --code-file S.py [--timeout 120]` · `stop` · `list` | `mcp_session.py` | phiên Blender MCP nền riêng của agent, cổng 9881–9889 theo `FILM_AGENT`, không bao giờ 9876; không render (mục dưới) | không (CPU) |
| `scatter <S.npz> --kit <kit.json> --terrain <terrain.npz> --out <dir>/saban_v<NN>.blend [--water]` | `scenecli.py` | dựng scatter theo luật của `tools/env/env.py scatter` vào một `.blend` (Geometry Nodes Instance on Points) | không (CPU) |
| `mesh-clean <raw.glb> --out <dir> [--concept c.png] [--turntable]` | `creature.py` | phôi sinh vật → lưới sạch không làm mờ (bỏ mảnh vụn, gộp đỉnh trùng, vá lỗ) + `clean_report.json` | chỉ `--turntable` |
| `mesh-regions <clean.glb> --out <dir> [--radius 0.075] [--zones zones.json]` | `creature.py` | vùng của lưới theo khoảng cách tới thân lõi (tóc, bờm…), `regions.npz`, `landmarks_guess.json`; không cần Blender | không |
| `auto-rig <clean.blend\|clean.glb> --regions <dir>/regions.npz (--landmarks rig.json \| --landmarks-from bones.json) --out <dir>` | `creature.py` | rig trên lưới đủ chi tiết: sống B-spline, chi IK, chuỗi lò xo, bốn action thử + `rig_report.json` | không (CPU) |
| `motion-check <model>.blend#<Collection> [--json F]` | `motioncli.py` | số đo chuyển động của mọi action (trượt chân, gãy khúc, xuyên thân, key LINEAR, giật, bước quay) | không (CPU) |
| `motion-test <model>.blend#<Collection> --out <dir>` · `rig-demo wing\|leg\|serpent\|spring --out <dir>` | `motioncli.py` | `motion-check` + clip thấp cho mỗi action và góc nhìn; rig mẫu chạy được | `motion-test`: khoá GPU |
| `bench-scene --out <dir> [--size ci\|lab] [--load S\|M\|L] [--seed N]` | `benchcli.py` | cảnh benchmark bench-v2 tất định, không tải gì; đo bằng `bench --scene` | không (CPU) |

Cờ thêm của `render|still|keyframes`: `--preset`, `--camera-path`, `--lod-mode`, `--mist` (`fastcli.py`), `--no-dof`,
`--allow-rotation-jumps` (`motioncli.py`), `--scene FILE.blend[#Camera]` (`scenecli.py`). Quy trình và ngưỡng:
`.claude/skills/film-compose-shot/references/blender-method.md` (mục "Quy trình nhanh 1 cú máy", "Chuẩn chuyển động",
"Lấy nét và rack focus", "Góc quay unwrap", "Blender MCP và script nền").

### Phiên MCP nền của agent (`mcp-session`, #232)

```bash
python tools/blender/blender.py mcp-session start [<file>.blend] [--port N] [--agent A] [--allow-render] [--wait 90] [--dry-run]
python tools/blender/blender.py mcp-session call --code-file <bước>.py [--timeout 120] [--keep-on-timeout]   # script gán result = {...}
python tools/blender/blender.py mcp-session call --code "result = {'n': len(bpy.data.objects)}"
python tools/blender/blender.py mcp-session call get_objects_summary ['{"json": "args"}' | @args.json]
python tools/blender/blender.py mcp-session list [--json]
python tools/blender/blender.py mcp-session stop [--port N | --all] [--force]
```
- Một Blender nền (`--background`, `--online-mode`, add-on `bl_ext.user_default.mcp`, lệnh `blender_mcp --port N`) cho mỗi
  agent, giữ cảnh trong bộ nhớ: `start` 2 s, mỗi `call` 1,1–1,7 s (đo 2026-12-02, Blender 5.3).
- Cổng 9881–9889, khoá bằng file trạng thái tạo độc quyền trong `out/_mcp/sessions/` của checkout chính (`FILM_MCP_DIR`);
  9876 (GUI của chủ lab) và cổng ngoài dải bị từ chối. Sẵn sàng = nối được TCP (Blender nền đệm stdout).
- `pathguard.py` và `mcp_guard.py` chạy trước lệnh MCP: không ghi ra ngoài lab, không render, không bake. `call` từ chối
  trước khi gửi mọi lệnh render/bake/chụp màn hình; `start --allow-render` chỉ cho still Workbench/EEVEE ≤ 960×540.
- `call --timeout` là hạn đồng hồ cả lệnh (tối đa 300 s); hết hạn → phiên bị dừng, mã 124. Mã thoát: 0 · 1 lỗi (công
  cụ hoặc script báo lỗi, phiên chết) · 2 từ chối · 124 hết hạn.
- Chỉ dừng tiến trình mà dòng lệnh chứng minh là phiên đó (`blender_mcp` + `--port N`); phiên của agent khác cần
  `--force`; cổng đang nghe mà không có file trạng thái không bao giờ bị đụng. Sự cố: `docs/RUNBOOK.md` mục "Phiên MCP
  nền của agent".

### Phôi từ ảnh (`mesh-prep`, `mesh-check`)

Mesh ảnh → 3D (`tools/comfy/comfy.py run hunyuan3d`) là "súp tam giác": không kín, mảnh vụn bay rời, không vòng cạnh.
`mesh-prep` biến nó thành **nền điêu khắc** (phần Blender chạy CPU ngoài khoá; chỉ turntable lấy khoá GPU; quy trình: `.claude/skills/film-compose-shot/references/blender-method.md` §8):
1. báo cáo lưới của file gốc (không cần Blender, `meshcheck.py`: numpy + Pillow): tam giác, đỉnh (gộp đỉnh trùng vị trí),
   cạnh hở (một mặt = lỗ), cạnh dùng chung quá hai mặt, số mảnh rời và các mảnh lớn nhất, kín hay không;
2. Blender (`meshprep.py`): nhập GLB, gộp đỉnh trùng rồi **vá mọi vòng cạnh hở** (#189: voxel remesh là level set
   OpenVDB, lưới hở không có "bên trong" nên trả về rỗng hoặc mảnh vụn tuỳ lưới voxel rơi thế nào – hộp thiếu một tam
   giác từng mất hẳn, mảnh vụn được giữ làm model; `prep.json` `holes`), voxel remesh (`--voxel auto` = cạnh dài nhất /
   300, ~1,3 cm trên con 4 m; `0` = bỏ, khi đó không vá) cho một lớp da kín, xoá mảnh rời nhỏ hơn `--min-island` (tỉ lệ số đỉnh, mặc định 0,002), QuadriFlow về
   `--quad-faces` quad (mặc định 20000; QuadriFlow lỗi thì tự giảm mặt và ghi cảnh báo) hoặc `--decimate N` tam giác →
   `<tên>_prep.glb` + `<tên>_prep.blend` (bản gốc ẩn trong collection `source`, làm nguồn bake) + `prep.json`;
   tên bỏ đuôi `_raw` của file vào (`ho-giao_raw_v01.glb` → `ho-giao_v01_prep.glb`);
3. turntable đất sét của bản prep vào `turntable/` (như `turntable`, look `clay` hoặc `--look`; `--no-turntable` để bỏ);
4. bóng của mesh nhìn từ góc concept (glTF: từ +Z; Blender: từ −Y), bỏ mảnh vụn dưới 1 % diện tích mảnh lớn nhất →
   `silhouette_raw.png`, `silhouette_prep.png`; với `--concept`: **IoU** bóng mesh ↔ concept sau khi cắt cả hai theo khung
   bao và đưa cạnh dài về cùng cỡ (thử cả bóng lật gương), độ lệch tỉ lệ ngang/dọc; `compare.png` (concept, bóng, chồng
   hình: cam = chỉ concept, xanh = chỉ mesh, xám = trùng; ảnh đất sét) và `mesh_report.json` (mọi số trên + cảnh báo:
   không kín, mảnh rời, IoU < 0,85, tỉ lệ lệch > 10 %).

`mesh-check` làm bước 1 và 4 cho một GLB bất kỳ, không Blender, không GPU (`--sheet`, `--json` để ghi file; không ghi đè).
Phần chọn thêm (không có cờ thì báo cáo giữ nguyên khoá cũ):
- `--fov ĐỘ [--yaw-search ĐỘ[:BƯỚC]]` (#167): bóng **phối cảnh** qua máy quay lỗ kim (ảnh concept là ảnh phối cảnh; bóng
  trực giao từng chấm 0,57 cho con đúng 0,91), dò góc xoay quanh trục đứng, báo góc tốt nhất (`perspective` trong JSON).
- `--porosity` (#167): độ rỗ của phôi thô: tỉ lệ cạnh hở (cả lưới và theo 5 dải dọc trục dài nhất), lỗ nhìn xuyên của ba
  bóng (front/side/back), một điểm `score` để chọn seed (0 = kín; > 0,05 cảnh báo). Lỗ không xuyên chỉ hiện ở cạnh hở.
- `--vcol` (#146): màu đỉnh `COLOR_0` (glTF quy định tuyến tính) bị mã hoá sRGB một hay hai lần (TRELLIS.2). Không có ảnh
  đối chiếu thì chỉ là **phỏng đoán** theo phân bố giá trị (`suspect_once`/`suspect_twice`: mỗi lần mã hoá nâng vùng
  tối; model trắng/pastel cũng bị nghi) – xem model trước khi sửa. `meshcheck.vcol_encoding(colors, reference=...)`
  cho kết luận chắc khi có màu tuyến tính đúng của cùng các đỉnh.
- `--fix-vcol <mới>.glb [--vcol-decode auto|1|2]`: ghi bản sao chỉ đổi byte của `COLOR_0` (giải mã sRGB 1–2 lần, alpha
  và hình học giữ nguyên, không bake lại); không ghi đè.

`--keep-zone zones.json` (#223, cả `mesh-clean`): mảnh rời nhỏ có tâm nằm trong một vùng của `zones.json` (cùng định
dạng với `mesh-regions --zones`: `box` hoặc `near`) và có ít nhất `--keep-min-verts` đỉnh **không bị xoá**: `mesh-clean`
giữ nó trong lưới, `mesh-prep` đưa nó sang object `<tên>_loose` (collection `loose`, file `<tên>_loose.glb`), ngoài
bước retopo. `mesh-clean` đếm mảnh rời trên lưới đã gộp đỉnh trùng vị trí (GLB có UV tách đỉnh dọc mọi đường nối UV:
trước đây 99 % phôi Chúc Long bị coi là mảnh vụn).

### Thân sản xuất: `retopo` và `uv` (#242, CPU, không khoá GPU)

`retopo`: lưới **kín** (một lớp da; phôi thô phải qua bước remesh solid trước) → `retopo_in.obj` (Blender) → AutoRemesher
CLI đã đăng ký ở `tools` của `tools/comfy/comfy.lock.json` (tìm trong thư mục lab-tools: `FILM_LAB_TOOLS`, không thì cạnh
thư mục model dùng chung của Comfy; **không bao giờ tự tải** – thiếu thì từ chối) với `--target-quads`/`--adaptivity` (mật
độ theo độ cong: đầu dày hơn thân) → dọn (mảnh lớn nhất, mặt trên cạnh dùng chung quá hai mặt, vùng `--drop-labels`,
tách n-gon, vá lỗ, pháp tuyến) → `<tên>_retopo.blend/.glb/.obj` + `retopo.json`: manifold hay không (cạnh hở, cạnh quá
tải, đỉnh nơ bướm, số mảnh), mặt tự cắt (tổng, theo dải, theo nhãn), đỉnh bất thường, cạnh trung vị theo `--bands` dải dọc
trục dài nhất và theo nhãn `--labels` (regions.npz của `mesh-regions`), Hausdorff lấy mẫu so với nguồn. `--from-obj` bỏ
bước remesher (đo một OBJ đã remesh). AutoRemesher không tất định: hai lần chạy lệch ~1 % số mặt.

`uv`: đường cắt (viền vùng của `uv_regions.json`, viền tấm mỏng `--thin-group`, tấm mỏng tách hai mặt, đầu: mặt phẳng
`split` + đường giữa + k-means `chart_m2`, ống: **một** đường bụng + vòng mỗi `seg` mét, chi: một đường mặt sau, mảng còn
quai: cut graph) → SLIM (ABF rồi smart project cho mảng SLIM không giải) → tỉ lệ texel chung cho mỗi nhóm (tính bằng numpy:
`uv.average_islands_scale` của Blender 5.3 kéo rách mặt kề nhóm) → pack **từng nhóm vào một tile UDIM** ở chế độ chọn
MẶT, mọi mặt khác bị ẩn, đếm lại số mặt đã chọn (#212); vùng `kind: head` nhận nhiều tile (`res` 4096, số tile theo
`px_per_m`); pack xong mà hai đảo còn chung texel thì pack lại `CONVEX` rồi `AABB` → `<tên>_uv.blend` + `uv.json`: px/m
(trung vị, p05) và độ giãn (p50, p95 theo diện tích) từng vùng, tỉ lệ mặt SLIM giải được, **texel bị hai đảo cùng phủ**
(`overlap_px`, #220) và texel một đảo tự gấp lên chính nó (`fold_px`), theo tile (`uvcheck.py`, lấy mẫu tâm texel).
`--check-only` chỉ đo lớp UV đang có. Không bake texture (cần Cycles: bước sau, có khoá GPU).
`mesh-prep` từ chối (2) trước khi chạy Blender: file không phải GLB, `--out` không trống, tham số sai.

### Turntable (duyệt model, G2)

Asset **xoay tại chỗ** trước một máy quay cố định (không còn máy bay vòng quanh asset cỡ 2 m): đứng giữa trục xoay trên
z = 0, giữ **kích thước thật** (`--fit M` để co về M mét), máy quay đặt theo **bounding box** cho chiều cao asset chiếm
`--fill` khung (mặc định 0,7; vòng xoay rộng nhất vẫn lọt 90 % bề ngang), ngang ngực, nhìn vào giữa; phía sau là **phông
cyc liền** (sàn uốn cong lên tường, preset `cyc`, `--backdrop none` để bỏ). Một vòng 360° liền mạch: `--frames 72` (24 fps)
hoặc `--seconds 4` (mặc định). `--look realistic` = Cycles + ba đèn studio (key ấm trước-trái, fill lạnh trước-phải, rim
sau) trên trời xám phẳng, hoặc thêm `--hdri <file>.hdr` làm ánh sáng nền mờ; `--samples N` đè số sample của look.
`--front <độ>` xoay mặt trước của model về máy (model nhìn về +Y: `--front 180`).
- Ảnh tĩnh `--stills` (mặc định `front,34,side,head`, `none` để bỏ; có thêm `back`): góc xoay so với mặt trước 0°, 35°, 90°,
  180°; `head` = cận đầu ở góc ba phần tư, ống kính 85 mm, theo xương tên `--head-bone` (mặc định `head`, khớp đúng tên
  rồi tới tên chứa chữ đó) của armature, không có thì lấy phần trên 45 % của asset.
- Đầu ra: `beauty/` + `beauty.mp4` + `still_<view>.png` + `render.json` (mục `turntable`: khoảng cách máy, chiều cao,
  bán kính xoay, cách tìm đầu, giây mỗi ảnh tĩnh) + `turntable.json` (spec đã dựng, có khoá `turntable`).
- Đo 2026-11-26 (RTX 5070 Ti): `preset:giot`, realistic, 960x540, 16 sample, 24 khung + 4 ảnh tĩnh ≈ 1 s/khung, 31 s cả lệnh.

- Mã thoát: **0** xong · **1** không tìm thấy Blender hoặc render lỗi (in 15 dòng cuối của Blender) · **2** bị từ chối
  trước khi render (spec sai, tham số sai, `--out` không trống) — chưa chạy gì · **3** (chỉ `find`) thấy Blender nhưng
  `--version` lỗi hoặc không in phiên bản (bản cài hỏng; `doctor.sh` báo WARN).
- **Không ghi đè**: `--out` phải chưa có hoặc là thư mục trống; `still --out` phải là file chưa có. Bản mới → thư mục/tên
  mới (`_v02`).
- Mọi lệnh render nhận `--engine eevee|cycles`, `--look <id>` (đè look của spec), `--dry-run` (in lệnh Blender, không
  render), `--timeout <giây>`. `render` nhận thêm `--frames A:B` hoặc `A,B,C`, `--passes ...|none`, `--samples N`, `--no-mp4`.
- `--size WxH` (still, keyframes, turntable, lookbook) đổi khung hình mà **giữ nguyên trường nhìn dọc** của spec (đổi
  sensor fit của máy quay, không cắt ảnh sau khi render). `keyframes` mặc định `1344x768` = khung của model video local
  (7:4, 24 fps; bản nháp `864x480`); `keyframes.json` ghi sha256 của spec, kích thước, số khung, thời điểm và độ dài shot.
- `beauty.mp4` (H.264): bằng `ffmpeg` nếu có trên PATH (hoặc `$FILM_FFMPEG`), không thì bằng bộ mã hoá FFmpeg có sẵn trong
  Blender; `--no-mp4` bỏ qua. Chỉ làm khi các khung liền nhau.

## Đầu ra (`--out`)

| Đường dẫn | Nội dung |
|---|---|
| `beauty/0001.png …` | khung đẹp, RGB 8-bit, số khung từ 1 |
| `depth/` | 16-bit xám: `depth_range` cố định của spec, **gần = trắng**, xa và trời = đen; không chuẩn hoá theo từng khung (tránh "thở") |
| `normal/` | 16-bit RGB, không gian máy quay kiểu OpenGL (x phải, y lên, z về phía người xem; `n·0.5+0.5`; trời = (0.5, 0.5, 1)) |
| `line/` | 8-bit xám: nét đen trên nền trắng, tách từ chỗ gãy của normal và chỗ nhảy của log-depth (cùng kiểu cho mọi look) |
| `mask/<asset>/` | 8-bit xám: phần nhìn thấy của từng asset (`"mask": false` để bỏ) |
| `beauty.mp4` | xem trên |
| `render.json` | sha256 spec, phiên bản Blender, engine, thiết bị, look, kích thước, fps, khung, sample, seed, pass, giây/khung |

Pass là dữ liệu thô (không view transform, không đường cong sRGB). Seed và số sample cố định, nhưng **không pass nào
cũng lặp lại từng byte**. Cùng spec + cùng máy + cùng Blender/driver, đo 2026-12-01 (#181, RTX 5070 Ti, Blender 5.3,
`tests/test_golden_v1.py --measure`):

| Đầu ra | Hai lần render | So bằng |
|---|---|---|
| `depth/`, `mask/` (EEVEE và Cycles), `beauty/` EEVEE, lookbook | cùng byte | sha256 |
| `beauty/` Cycles (OIDN trên GPU – mặc định từ #185 – hay CPU đều vậy) | 3–8 % pixel lệch 1 bước 8-bit (golden 960×540); bench-v2 tới 14 bước ở vài pixel; SSIM ≥ 0,9996 | SSIM / lưới trung bình khối |
| `normal/`, `line/` (cả EEVEE) | đôi khi lật vài pixel mép | SSIM / lưới trung bình khối |
| `beauty.mp4` (bộ mã hoá của Blender) | cùng byte khi các khung beauty cùng byte (không ghi thẻ ngày, #180) | sha256 |

Hệ quả: so render (golden, bench, duyệt lại) dùng SSIM/flicker hoặc `digest` cảnh, không dùng sha256 của PNG Cycles,
normal, line. `render --resume` không so byte: nó dựa vào sổ `journal.jsonl` (sha256 của spec, cờ, preset) và giữ các khung
đã xong (từ #176 cả `render --scene FILE.blend [--preset P]` và `render <shot3d.json> --preset P` của `fastcli`: sổ ghi
sha256 của file nguồn, preset + `profile_sha256`, cờ, khung; không dùng cùng `--segment`/`--delete-frames`; mp4 của lần
tiếp tục chỉ mã hoá bằng ffmpeg trên toàn bộ khung), nên khung Cycles của lần chạy trước và lần tiếp tục có thể lệch nhau ở mức nhiễu trên (không thấy bằng mắt).
Cache hay bỏ qua việc theo hash đầu ra chỉ được dựa vào pass cùng byte (depth, mask, beauty EEVEE, mp4 của khung đó);
cache theo đầu vào (spec, cờ, preset, file `.blend`) thì dùng được cho mọi pass. Test `test_blender_render` kiểm still
EEVEE hai lần cùng byte và mp4 hai lần cùng byte.

## `shot3d.json` (version 1)

Toạ độ của Blender: mét, **Z hướng lên**, mặt đất là mặt XY; máy quay ở `y < 0` nhìn về `+y` thấy cảnh từ phía trước.
Góc theo độ. Ví dụ đầy đủ: `tools/blender/demo/ink-wash-mountains.json`.

- Gốc: `version` (= 1), `size` [w, h] (chẵn), `fps`, `seconds`, `seed`, `look`, `engine` (`eevee|cycles`), `world`,
  `assets`, `camera`, `passes` (`depth, normal, line, mask`), `depth_range` [gần, xa], tuỳ chọn `samples`, `title`, `note`,
  `asset_root` (thư mục asset CC0, tương đối với file spec: `hdri/`, `textures/<id>/`, `models/`; vd.
  `out/<project>/assets/`; tải bằng `tools/assets.py`, sổ `ASSETS_MANIFEST.csv`), `materials` (look `realistic`: vai trò preset `mountain, rock, ground, water, trunk, foliage,
  prim` → id bộ texture trong `asset_root/textures/` hoặc thư mục, hoặc `{tex, scale, displace}`: `scale` mét mỗi ô lặp,
  mặc định 4; `displace` mét, Cycles).
- `world`: `paper`, `ink` (màu `#rrggbb`, đè màu của look), `mist` (0–1), `mist_range` [bắt đầu, hết] mét, `sun`
  [độ cao, phương vị] (phương vị 0 = từ phía sau cảnh, 90 = từ bên phải, 180 = từ phía máy quay, 270 = từ bên trái);
  look `realistic`: `hdri` (id trong `asset_root/hdri/` hoặc đường dẫn `.hdr/.exr`; không có = trời vật lý theo `sun`),
  `hdri_strength` (0–20, mặc định 1), `hdri_rot` (độ, xoay trời quanh Z), `sun_strength` (0–50; 0 = không đèn mặt trời).
- `assets[]`: `id`, `src` = `preset:<id>` | `prim:<cube|sphere|ico|cylinder|cone|plane|torus>` | đường dẫn `.glb/.gltf`
  | `<file>.blend` hoặc `<file>.blend#<Collection>` (append mọi object hoặc một collection, giữ vật liệu, modifier,
  geometry nodes, hair curves; tương đối với file spec), `at`, `rot`, `scale`, `fit` (co asset cho cạnh lớn nhất bằng `fit` mét, đặt đứng trên z = 0),
  `color`, `ink` (0–1, độ đậm mực ở look ink-wash), `lines` (false = không nét mực), `mask`, `params` (tham số preset),
  `anim`: `action` (preset: `giot` có `idle, hop, walk, wave`; `pines` có `sway`; `.glb`/`.blend`: tên action trong file; không ghi `action` thì model `.glb` đứng yên),
  `path` [[t, [dx, dy, dz]], …] (độ lệch so với `at`), `ease`, `face_path` (quay mặt theo hướng đi, mặc định bật), `speed`,
  `fps` (chỉ `.blend`: fps action được key; mặc định fps của scene đầu tiên trong file).
  Action của `.glb`/`.blend` chạy theo **giây của shot** ở fps của chính nó (khung đầu của action = t 0; NLA strip có
  `scale` = fps render / (fps action × `speed`)), nên `--preview` 12 fps khớp thời gian bản cuối 24 fps; `render.json`
  ghi mục `actions` (fps, nguồn fps, scale). glTF được nhập ở fps của spec.
- `turntable` (do `blender.py turntable` viết): `asset` (id), `fill`, `stills`, `front`, `backdrop` (`cyc|none`),
  `head_bone`, `lens`, `studio` (ba đèn studio); có khoá này thì asset xoay tại chỗ, máy quay cố định đặt theo bounding box
  (`camera` của spec bị bỏ qua).
- `camera`: `move` (`static, push-in, pull-out, pan, tilt, orbit, dolly, crane, track` — cùng nghĩa với
  `tools/toon/project.js`), `from`, `target` (id asset hoặc [x, y, z]), `aim` (độ lệch điểm nhìn; mặc định nửa chiều cao
  của preset/asset `fit`), `to`, `lens` (mm, sensor 36 mm), `lens_to`, `roll`, `ease` (`linear, in, out, inout, sine`),
  `t` [bắt đầu, hết] giây (mặc định cả shot, kết thúc đúng ở khung cuối), và theo từng move: `amount` (push-in/pull-out,
  mặc định 0.3 quãng đường), `degrees` (pan 20, tilt 10, orbit 30; dương = sang trái / lên / ngược chiều kim đồng hồ),
  `target_to` (pan/tilt), `rise` (crane, mặc định 2 m). `dolly` cần `to`; `track` cần asset có `anim.path` hoặc `to`.

## Look (`looks.json`)

| id | Dùng cho |
|---|---|
| `grey-layout` | khối xám phẳng: bố cục, máy quay, chuyển động — đầu vào cho cầu nối AI (model video local) |
| `clay` | đất nặn có màu của asset, ánh sáng mềm: turntable, duyệt asset (G2) |
| `toon-ink` | tô phẳng ba tông + nét mực đặc trên giấy ấm |
| `ink-wash` | bản 3D của `styles/thuy-mac`: giấy dó `#EFE6D3`, mực phân tầng theo bóng, vệt bút (披麻皴 trên núi, 斧劈皴 trên đá), mép loang, nét mảnh vuốt hai đầu nhạt dần theo xa, sương theo độ sâu và dưới chân núi, vân giấy |
| `realistic` | chân thực (Cycles): trời HDRI (`world.hdri`) hoặc trời vật lý, đèn mặt trời ấm dần khi thấp, AgX Medium High Contrast, adaptive sampling 0,02, motion blur 0,5 khung; **giữ vật liệu của asset** (GLB quét, `.blend` có lông), preset nhận PBR theo `materials`; không nét. Style `chan-thuc-blender` |

EEVEE lấy độ sáng bằng Shader to RGB (có bóng đổ). Cycles không có Shader to RGB nên ở ba look tô phẳng ánh sáng là N·L
của mặt trời (không bóng đổ): bảng màu giữ nguyên, bóng đổ thì không.

## Asset thủ tục (`presets.py`)

`mountains` (`width, depth, height, peaks, sharp, detail, res, seed`: dãy núi dựng đứng kiểu sơn thuỷ, có vai núi chen
quanh đỉnh, nếp gấp toả xuống, chân chìm xuống đất; nét mực chỉ vẽ phần trên chân sương), `rocks` (`count, spread, size,
seed`: đá tảng mặt vát), `pines` (`count, spread, height, seed`: thông thủy mặc, thân cong, tán là các chùm kim xoè),
`water` (`width, depth`), `ground` (`width, depth, relief, seed`), `cyc` (`width, depth, back, height, radius`: phông
studio liền, sàn từ y = -depth uốn cong bán kính `radius` lên tường ở y = back), `giot` (`body, cheek`: linh vật Giọt theo
`tools/toon/demo/giot.json`). Hình học là hàm thuần của tham số + seed.

## Shot mẫu (`demo/`)

- `ink-wash-mountains.json`: ink-wash, push-in về phía Giọt giữa núi xa núi gần, hồ, đá, thông, sương; đủ bốn pass.
- `giot-walk.json`: toon-ink, Giọt đi ngang (action `walk` + `path`), máy `track` theo.
- `lookbook.json`: khung tĩnh có mọi preset, dùng cho `blender.py lookbook`.

Look `realistic` không đổi vật liệu asset mang theo, chỉ thêm các AOV điều khiển (`film_normal`, `film_cover`,
`film_m<k>`) nên pass depth/normal/line/mask vẫn có như mọi look. Đo 2026-11-26: 1920x1080, Cycles OptiX, 256 sample
adaptive, núi + nước + đá quét GLB + thông `.blend` + HDRI ≈ 15 giây/khung.

## Thời gian đo được (RTX 5070 Ti, Blender 5.3, EEVEE)

Shot `ink-wash-mountains`: 1920x1080 ≈ 1.8 giây/khung (cả bốn pass), `--preview` 960x540 ≈ 1.5 giây/khung. Lần render đầu
sau khi đổi shader mất thêm 1–2 phút để EEVEE biên dịch shader (có cache cho các lần sau).

## Test

- `tests/test_blender.py` (WSL, không cần Blender/GPU): kiểm spec, toán máy quay, CLI với Blender giả ghi lại argv.
- `tests/test_blender_mesh.py` (WSL): `meshcheck.py` trên GLB nhỏ tự viết (đọc, nút biến đổi, đỉnh gộp, lỗ, mảnh rời,
  bóng, IoU, lật gương), `mesh-check` và `mesh-prep` với Blender giả. `meshprep.py` (QuadriFlow, voxel) chưa chạy với
  Blender thật trong test.
- `tests/test_retopo_uv.py` (WSL): `meshtopo.py` (OBJ, manifold, nơ bướm, mật độ), `uvcheck.py` (px/m, độ giãn, đảo UV,
  texel chồng và gấp), `retopo`/`uv` với Blender giả và remesher giả (không tải, không khoá GPU). `tests/test_meshcheck_w4.py`:
  bóng phối cảnh, dò yaw, độ rỗ, màu đỉnh sRGB. `tests/test_penetration.py`: đo xuyên trên lưới tự cắt (#216).
  `retopo_bpy.py`, `uv_bpy.py` chưa chạy với Blender thật trong test (đã chạy tay trên Chúc Long, xem `blender-method.md` §8).
- `tests/test_blender_render.py`: render thật 64x36, 3 khung; tự bỏ qua khi không có Blender. Chạy trên Windows:
  `cd tests && python -m unittest test_blender_render -v`. Still Cycles phải ghi `device` OPTIX/CUDA.
- `tests/test_gpu_guard.py` (#115): `gpudevice.py` với cài đặt Cycles giả (OptiX tường minh, ô CPU tắt, không GPU → thoát
  4), không còn mã đặt CPU trong `tools/blender/*.py`, `blender.py` từ chối trước khoá (CPU, `nvidia-smi` không GPU),
  dòng `no GPU` của Blender → mã 2, cảnh báo GPU nhàn của `gpu_run.py`; trên Windows thêm Blender thật với
  `FILM_BLENDER_FAKE_NO_GPU=1`.

## Cảnh `.blend` có sẵn (`--scene`, issue #95)

`render`, `still` và `keyframes` nhận `--scene FILE.blend[#Camera]`. Có spec: Blender mở đúng file đó (`blender -b
--factory-startup FILE.blend -P scene.py -- ... --scene-mode`), `scene.py` không xoá gì, không áp look, world hay
compositor; giữ trời, mặt trời, sương volume, quản lý màu và (khi không ghi `--engine`) engine và sample của cảnh; cỡ
khung, fps, số khung lấy từ spec; asset của shot được thêm vào. Máy quay: camera `#Camera` của cảnh (theo animation của
nó, khung shot f = khung cảnh `frame_start + f − 1`), không ghi thì camera của shot3d (`film_camera`). Không có pass
depth/normal/line/mask (compositor của cảnh được giữ). `--look` cùng `--scene` bị từ chối (thoát 2). `render.json` và
`keyframes.json` có `scene: {file, sha256, camera}`.

```bash
python tools/blender/blender.py keyframes <shot3d.json> --out <thư mục> --scene <cảnh>.blend#Camera
python tools/blender/blender.py still <shot3d.json> --frame 60 --out <file>.png --scene <cảnh>.blend
```

