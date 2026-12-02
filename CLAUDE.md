# AI Film Lab – quy trình chuẩn cho Claude

Repo này chứa **lõi dùng lại** (mã, skill, agent, style pack, mẫu, quy trình) cho các phiên Claude Code cloud làm phim AI
(BytePlus ModelArk: Seedream cho ảnh, Seedance cho video; skill `cinecode` để dựng phim bằng code).
Dữ liệu từng dự án phim nằm trên Google Drive, không nằm trong repo.

## Quy tắc bắt buộc
- **Không bao giờ in, ghi log, đọc hay tìm API key** (Ark, AWS, Google). Trong phiên cloud, proxy tự chèn
  khóa Ark cho `ark.ap-southeast.bytepluses.com`; `tools/ark.py` chỉ gửi giá trị giả.
- Không yêu cầu người dùng dán khóa vào chat. Khóa cho Lambda do người dùng tự nhập ở AWS Console.
- Tạo ảnh/video là có tính phí: không gen thử ngoài yêu cầu; kiểm tra miễn phí trước (`tools/doctor.sh`).
- Request bị proxy cắt (502 sau ~30 s) **có thể vẫn bị tính phí** → không tự thử lại.
- **Dữ liệu dự án không bao giờ commit vào repo** (kinh thư, nhân vật, bối cảnh, nghiên cứu, kịch bản, shot list,
  `EPISODE.md`, ngân sách, prompt, tiến độ, tài liệu gốc, media). Nó chỉ nằm trên Drive và trong bản làm việc
  `projects/<project>/` + `out/<project>/` (git bỏ qua).

## Dự án trên Drive
- Gốc lab: Drive `ClaudeFilmLab` (ID `19yQarw7ATu90uzXjboGP4sy5FzlQhd0y`), mỗi dự án một thư mục `<ProjectName>/`
  (vd. `SonHaiKinh/`): `00_QuanLy · 01_TaiLieuGoc · 02_KinhThu · 03_KichBan · 04_SanXuat · 05_ThanhPham · 99_LuuTru`.
  Cấu trúc, `PROJECT.md`, ánh xạ đường dẫn, quy tắc đặt tên: `docs/CONVENTIONS.md` §11. Mẫu: `templates/project/`.
- **Kéo** đầu phiên, trước mọi việc, bằng connector Google Drive (không có CLI), mỗi file tải xong ghi bằng `drive_sync.py save`: đọc `00_QuanLy/PROJECT.md` trước (ID mọi
  thư mục), luôn tải `SERIES.md`, `EPISODE.md`, `budget.yaml` và mọi bản `ledger.csv` về `projects/<project>/` và
  `out/<project>/ep<NN>/`; file khác kéo theo khâu sắp chạy (film-pipeline mục 0).
- **Đẩy** file chữ đã đổi sau mỗi khâu và trước khi dừng phiên (container bị thu hồi khi rảnh); cập nhật
  `TienDo_SanXuat`. Bản mới = file mới; bản cũ chuyển vào `99_LuuTru/` (§11.6). Không xoá gì trên Drive.

## Làm phim
- Mọi việc làm tập phim đi qua skill `film-pipeline` (phiên chính là đạo diễn): đọc `EPISODE.md` của tập trước,
  không dựa vào lịch sử chat; giao việc cho agent trong `.claude/agents/`; cổng duyệt G1–G4 chỉ do người dùng qua.
- Hợp đồng chung (cấu trúc, đặt tên, schema): `docs/CONVENTIONS.md`. Quy trình: `docs/WORKFLOW.md`.
- Mỗi tập một phương pháp dựng, ghi trong `EPISODE.md`: `method: layers` (chỉ ảnh + chuyển động bằng code, tạo theo lô bằng
  `ark.py image-batch`, không Seedance: `ai_motion` trống, `video_seconds: 0`, bỏ khâu 6) hoặc `method: seedance` (clip cho
  cử động lớn) hoặc `method: code` (nhân vật và cảnh vẽ hoàn toàn bằng code với bộ `tools/toon/`, style `engine: code`,
  `images: 0`, `video_seconds: 0`, bỏ khâu 5–6; `.claude/skills/film-compose-shot/references/code-method.md`) hoặc `method: blender` (model 3D render bằng Blender trên máy
  chủ lab, style `engine: blender`, `images: 0`, `shots3d/s<NN>.json` mỗi shot, khâu 3–5 do `film-3d-artist`;
  `.claude/skills/film-compose-shot/references/blender-method.md`). Thiếu khóa = `seedance` (WARN).
  Khâu 6 của `seedance`/`blender` có thể dùng `video_engine: comfy` (clip MiniMax H3 local, miễn phí;
  `.claude/skills/film-compose-shot/references/local-video.md`); tập `blender` có `ai_motion` phải ghi `video_engine`.
  Người dùng chọn ở khâu 0 (với `code`: cho xem `python3 tools/toon/toon.py lookbook`); không trộn trong một tập, sau G1 không tự đổi.
  Quy tắc dàn cảnh của `layers` (không trượt, không xoay thân, không bộ phận rời):
  `.claude/skills/film-compose-shot/references/layers-method.md` và `layers-character.md`. Người nhỏ trong cảnh rộng
  (≤ 25 % chiều cao khung: đứng trên sống núi, đi dọc đường, đám đông ở xa) vẽ bằng code, không mua tranh:
  `COMPOSE.figure.draw` (id `figure`), `references/layers-figure.md`.
- Trạng thái tập là `EPISODE.md`, **không bao giờ** `STATE.md` (tên đó thuộc cinecode).
- Mọi lệnh tạo ảnh/video cho một tập phải có `--budget <tập>/budget.yaml --ledger out/<project>/ep<NN>/ledger.csv`
  và `FILM_AGENT=<tên agent>` khi chạy trong agent. Ngoại lệ, engine local miễn phí: `tools/comfy/comfy.py run` chỉ cần
  `--ledger` (không có cờ `--budget`, đừng thêm), `tools/blender/blender.py` không nhận cờ nào trong hai cờ đó; dòng ledger
  `comfy:*`/`blender:*` tính 0 và không vào trần nào.
- Trước mỗi cổng duyệt: `python3 tools/check_episode.py episode <thư mục tập> --out review/check-v<N>.txt` (thêm `--probe`
  từ G3) không còn ERROR, và `python3 tools/status.py <thư mục tập> --gate <G>` in `READY`. `budget.yaml` thiếu hoặc sai
  khóa, và `stage` vượt cổng chưa có ngày, đều là ERROR.
- Khâu 2b: agent `film-dop` viết `CAMERA-BIBLE.md` và cột máy quay của `shots.csv` trước G1. Tập `blender`/`code`: khâu 3a `film-iconographer`
  (`ICONOGRAPHY.md`, `DESIGN-OPTIONS.md`, `LOCATION-REFS.md`; mẫu `templates/research/`) rồi concept bằng
  `tools/concept.py`; khâu 3b style frame (`STYLE-FRAMES.md`, khung chuẩn `không khí` + mỗi sinh vật chính) trước G2
  (`film-pipeline` mục 2.2–2.4). Style có khối `grade:` (vd. `chan-thuc-blender`): grade mọi render bằng
  `tools/compose/grade.py` (pass `depth` + `mask`), đầu ra `out/<project>/<id>/graded/` (`blender-method.md` §7).
- Ảnh tham chiếu chỉ tải bằng `tools/refs_fetch.py` (giấy phép tự do, `_credits.jsonl`). Asset CC0: `tools/assets.py plan`
  và hỏi người dùng dung lượng trước khi `fetch --yes`. Bước kiểm bằng mắt của shot lai (`hybrid.py approve`) chỉ do
  người dùng qua, như cổng duyệt.

## Engine local (Blender, ComfyUI)
- Chỉ chạy trong **phiên local trên máy của chủ lab** (Windows, RTX). Phiên cloud không có GPU: không render Blender
  (`blender.py render|still|turntable|keyframes|lookbook|mesh-prep`), không `comfy.py start|run`, `concept.py gen|edit`, `hybrid.py`; tập `blender`/`comfy` ở cloud chỉ làm phần chữ và
  kiểm tra. `tools/doctor.sh` dòng `blender`/`comfy` = `n/a` ở cloud.
- ComfyUI chỉ chạy offline: `comfy.py start` (Python của Comfy Desktop, không giao diện, `127.0.0.1:8188`, `--offline`)
  hoặc server của ứng dụng Comfy Desktop qua `FILM_COMFY_URL` (localhost). **Không bao giờ dùng node API trả tiền** (bản
  cài có node MiniMax trả tiền trong `comfy_api_nodes/`); `comfy.py run` từ chối workflow có node ngoài danh sách cho phép.
- Lần chạy local vẫn ghi ledger của tập (`--ledger`, `FILM_AGENT` trong agent); dòng `comfy:*`/`blender:*` không tính trần.
- Một việc GPU NẶNG một lúc (16 GB VRAM): khoá `tools/gpu_run.py`, lệnh GPU ngoài `blender.py`/`comfy.py run` thì chạy qua nó. Việc nhẹ (clip/still thử, turntable, TRELLIS, Qwen-Edit; ≤ 8 GB) khai `--light --vram <GB>` (hoặc `FILM_GPU_LIGHT=<GB>`) được chạy song song tối đa 2 khi qua đủ cổng: chủ khe 1 cũng nhẹ, VRAM trống ≥ khai báo + 3 GB, GPU < 83 °C; việc nặng luôn chạy một mình. Cycles chỉ chạy GPU (`tools/blender/gpudevice.py`: OptiX tường minh, CUDA khi `FILM_BLENDER_DEVICE=CUDA`; `CPU` bị từ chối, không GPU → `blender.py` thoát 2 trước khoá, #115); `gpu_run.py status` cảnh báo khi người giữ khoá để GPU nhàn > 60 s; việc nặng lấy khoá mà VRAM trống < 8 GB thì ComfyUI rảnh bị `POST /free` (`FILM_GPU_RECLAIM=0` để tắt); Blender chạy nền có `tools/blender/pathguard.py` (không ghi ra ngoài lab/C:), `--timeout` giết cả cây tiến trình (mã 124); render dài: preset `cycles-fast2` (bench-v2: preset duy nhất qua mọi cổng; từ khi OIDN chạy GPU `cycles-fast` nhanh hơn nhưng trượt cổng nhấp nháy; số `measured` chờ đo lại, #190) và `tools/jobs/jobs.py`; việc CPU (bake sim, skin, encode) làm ngoài khoá. ffmpeg Windows của máy chủ lab: `%LOCALAPPDATA%\Microsoft\WinGet\Links\ffmpeg.exe` (PATH của shell mới hoặc `FILM_FFMPEG`, `docs/setup-local-windows.md` §5). Ổ C: của máy chủ lab còn ít chỗ: đầu ra và thư mục tạm của lần chạy dài không để trên C:
  (`comfy.py start` đặt input/output/temp/user của ComfyUI vào `out/_comfy/` của lab, đổi bằng `FILM_COMFY_WORK`).
- **Không tải app hay model nào khi chưa hỏi.** Trước hết tìm cái đã cài trên máy (Blender ở `C:\Program Files\Blender
  Foundation\`, Comfy Desktop và model ở `%LOCALAPPDATA%\Comfy-Desktop\`), báo chủ lab, nêu dung lượng, chỉ tải khi được
  đồng ý. `comfy.py install` không bao giờ tải model, chỉ in cái còn thiếu.
- Tải model chỉ bằng `comfy.py models --fetch <bộ> --yes` sau khi chủ lab đồng ý với kế hoạch in ra (không `--yes` = chỉ
  in); không ghép tên file qua pipe shell (`\r` dính tên). Kiểm kê: `comfy.py models --inventory --suggest-clean` (chỉ đọc).
- Phôi sinh vật Hunyuan3D 2.1 (`blender-method.md` §8) chỉ từ concept đã duyệt, nền trắng đủ thân; trọng số theo Tencent
  Hunyuan 3D 2.1 Community License (không áp dụng EU/Anh/Hàn Quốc): ghi vào `ASSETS.md` mọi model dựng từ phôi.
  TRELLIS.2 (int8) và Pixal3D đã cài (`comfy.lock.json`). Model mới: chỉ vào thư mục model dùng chung của Comfy, đăng ký bộ trong
  `comfy.lock.json`, tải bằng `comfy.py models --fetch` sau khi chủ lab duyệt kế hoạch (spec V2-B1 mục 5.1).

## Khởi động phiên
Hook `.claude/hooks/session-start.sh` tự chạy: cài font CJK + `rembg`, trỏ `/opt/byteplus/ark.py` vào
`tools/ark.py`, in báo cáo `doctor --quick`. Nếu báo cáo có FAIL → xử lý theo `docs/RUNBOOK.md` trước khi làm việc.
Kiểm tra đầy đủ: `tools/doctor.sh` – gửi thêm đúng một request video với độ phân giải sai, Ark từ chối trước khi tạo task nên
không bị tính phí; nếu doctor báo `unexpected task <id> created` thì huỷ task đó trong Ark Console. Trong git worktree hook
không đổi `/opt/byteplus/ark.py`. Hook luôn in báo cáo doctor, kể cả khi pip lỗi (`film-lab: pip install failed`).

## Công cụ
```
python3 tools/ark.py ping
python3 tools/status.py projects/<project>/ep<NN>-<slug> [--gate G2]   # chỉ đọc: khâu, phương pháp, cổng, ngân sách, request dở, lớp tranh, dự báo chi phí, điều kiện cổng
python3 tools/ark.py image "<prompt>" <file>.png --size 2K [--fast] [--ref a.png] --budget B --ledger L   # lite 2K ~25 s · flash 1024² ~11 s
python3 tools/ark.py image-batch <jobs.csv> --budget B --ledger L [--parallel 3] [--dry-run] [--only ID ...] [--fast]   # cả lô lớp tranh: kiểm hết trước khi gửi, bỏ qua file đã có
python3 tools/ark.py video "<prompt>" <file>.mp4 --image <khung đầu>.png --duration 5 [--resolution 720p] [--no-audio] --budget B --ledger L
python3 tools/ark.py video --resume-pending --ledger L                     # tải tiếp mọi task video đang mở
python3 tools/ark.py ledger-close --req <id> --ledger L --status abandoned  # request mồ côi không bao giờ xong: đóng, vẫn tính vào trần
python3 tools/layers/matte.py IN.png [OUT.png] --style styles/<id> --layer L2 --preview check.png   # bỏ OUT → plates/matte/<cùng tên>.png
python3 tools/compose/keyframe.py --check <khung đầu>.png --key "#RRGGBB"                # miễn phí, trước mỗi clip tính phí
python3 tools/layers/matte_seq.py <clip>.mp4 --start-frame <khung đầu>.png --strict      # tách nền cả clip + số đo nhấp nháy
python3 tools/tts/vieneu_tts.py --script <tập>/script.md --pron projects/<project>/pronunciation.csv --out <media>/vo --dry-run --strict
python3 tools/tts/vieneu_tts.py --script <tập>/script.md --pron ... --out <media>/vo --voice "<giọng>" --strict --require-watermark [--check]
python3 tools/audio/score.py <tập>/score.json --dry-run | --out <media>/audio [--stems] [--seed N]   # nhạc dây gảy + tiếng động theo sự kiện, local, miễn phí
python3 tools/check_episode.py episode projects/<project>/ep<NN>-<slug> [--probe] --out review/check-v<N>.txt
python3 tools/drive_sync.py save projects/<project> --id <fileId> --to <path> --size <fileSize> [--from-file <blob>] [--id …] [--transcript GLOB]   # ngay sau mỗi download_file_content; không chép base64 tay
python3 tools/drive_sync.py snapshot|pulled|plan|record projects/<project> [--include-out out/<project>] [--only <file…>]
python3 tools/toon/toon.py still|turntable|clip|lookbook ... [--creature mac-loc]   # method: code, miễn phí: xem style vẽ bằng code, linh vật giot, dị thú 3D
python3 tools/compose/inline.py <film>/film.html --init --toon         # film.html cho tập method: code (bộ TOON + mẫu shot)
python tools/blender/blender.py find | check <shot3d.json> | render <shot3d.json> --out <dir> [--preview]   # method: blender, chỉ máy chủ lab
python tools/blender/blender.py render --scene <cảnh>.blend [--preset P] --out <thư mục render dở> --resume   # chỉ render khung còn thiếu theo journal.jsonl, không xoá gì; chưa nghiệm thu trên GPU (#176)
python tools/blender/blender.py turntable <asset.glb|preset:id> --out <dir> | keyframes <shot3d.json> --out <dir>
python tools/blender/blender.py turntable <model>.blend#<Collection> --out <dir> --look realistic --frames 72 [--samples N] [--fill 0.7] [--front 180]   # turntable duyệt G2: phông cyc, still_front|34|side|head.png
python tools/comfy/comfy.py ping | start | workflows | interrupt                              # ComfyUI local (MiniMax H3), chỉ máy chủ lab
python tools/comfy/comfy.py run h3-i2v --image <start>.png [--last <end>.png] --prompt "..." --out <clips>/<id>_s<NN>_h3_v<NN>.mp4 --ledger L [--dry-run]
python tools/comfy/comfy.py run qwen-t2i --prompt "..." [--size 1664x928] [--seed N] [--turbo] --out <concepts>/<id>_v<NN>.png --ledger L [--dry-run]   # ảnh concept Qwen-Image local, ~135 s/ảnh
python tools/comfy/comfy.py run qwen-edit --image <in>.png [--ref <r>.png] --prompt "..." [--lightning 4|8] [--denoise 0.8] [--size WxH [--fit pad|crop]] --out <dir>/<id>_v<NN>.png --ledger L [--dry-run]   # sửa ảnh/khung khoá, local, miễn phí
python tools/comfy/comfy.py run hunyuan3d --image <concept nền trắng>.png --out <c>_raw_v<NN>.glb [--octree 256|512] [--steps 30] [--seed N] --ledger L   # phôi 3D sinh vật (Hunyuan3D 2.1)
python tools/comfy/comfy.py run pixal3d --image <trước>.png [--views TRÁI,SAU,PHẢI (nền trắng hoặc PNG RGBA)] [--fov ĐỘ] --out <c>_raw_v<NN>.glb --ledger L [--dry-run]   # phôi bám concept (Pixal3D, MIT); ≥ 2 seed; nhiều góc khi có trước + bên cùng tỉ lệ; TRELLIS.2 dự phòng cho màng mỏng
python tools/comfy/sheet_split.py split <bảng>.png --out <dir> --slug <slug> [--layout 2x2|1x3] [--order front,left,back,right] [--panels X0,Y0,X1,Y1;...] [--rgba] | check --dir <dir> --slug <slug> [--clay-dir <proxy>]   # cắt bảng nhiều góc + số đo lọc seed; check theo clay của chính góc đó; CPU, không ComfyUI (#196, #191)
python tools/comfy/comfy.py run mesh-solid --mesh <c>_raw_v<NN>.glb --out <c>_solid_v<NN>.glb [--remesh-res 512] [--fill 20] [--holes 0.03] [--revoxel RES] --ledger L [--dry-run]   # lưới vụn → một vỏ kín (node lõi, không model); chưa chạy thật trên máy lab (#201)
python tools/blender/blender.py bench-scene --out <dir> [--size ci|lab] [--load S|M|L] [--seed N] [--without a,b] [--mist final|cheap|compositor|none]   # cảnh benchmark bench-v2 (CPU, tất định, không tải); đo: blender.py bench --scene <dir>/<stem>.blend
python tools/jobs/jobs.py plan <job> --scene <cảnh>.blend|--spec <shot3d.json> --every 30|--cuts A,B -- --preset cycles-fast2 | run <job> [--encode] | redo <job> s02 | check <job> | encode <job> [--scale 1920x1080] [--lut F.cube] | concat <job> | compare <job> <ref>   # video dài theo đoạn: STOP/STOP-DISK, journal.jsonl, _v<NN>, đếm khung giải mã (#120)
python tools/storage.py status | inventory <dir> | preflight --out <dir> --frames N [--preset P] | plan-clean <dir>   # dung lượng: plan-clean chỉ in kế hoạch, không bao giờ xoá (#129)
python tools/evidence.py <thư mục shot|asset> [--kind shot|asset] --out <thư mục>/evidence.json [--ledger L] [--also F…] [--strict]   # gom số đo có sẵn, không GPU; thiếu = missing, không có điểm tổng (#240)
python tools/knowledge.py check | stats [--markdown|--write-readme]   # failure DB: mỗi lỗi có check / eye-only / none; chạy trong ci.sh (#241)
python tools/geo3d/geo3d.py models [--migrate [--yes]]   # model geo3d ở ComfyUI-Shared/models/geo3d; --yes chỉ phiên chính sau khi chủ lab duyệt (#143)
python tools/cuda_check.py check --python <venv python> [--scan <checkout>]   # quét mọi extension CUDA; thiếu sm_120/compute_120 → từ chối (#102, #152)
python tools/comfy/comfy.py models --inventory [--suggest-clean] | --fetch <bộ> [--yes]   # kiểm kê (chỉ đọc) cả trọng số geo3d và registry (status/decision); tải model: không --yes chỉ in kế hoạch
python tools/comfy/comfy.py free   # chỉ POST /free: trả VRAM sau lô --keep-models dừng giữa chừng; không chạy gì
python tools/concept.py gen <DESIGN-OPTIONS.md|jobs.json> --slug S --out-dir out/<project>/characters/<slug>/concept --ledger L [--n 2] [--dry-run] | edit <ảnh> --instruction "..." --ledger L | sheet <thư mục>   # concept khâu 3a
python3 tools/concept.py approve <slug> <ảnh> --episode projects/<project>/<thư mục tập> [--quote "..."]   # ghi CHARACTER.md + bảng Sinh vật của tập
python tools/comfy/hybrid.py run|keyframes|edit|animate|assemble <shots3d/s<NN>.json> --media out/<project>/<id> --ledger L --edit-prompt-file F --motion-prompt-file F.json [--keys 3] [--dry-run]   # shot lai, dừng ở bước kiểm bằng mắt
python tools/comfy/hybrid.py approve <shots3d/s<NN>.json> k1=k1_e01.png,k2=k2_e01.png --media out/<project>/<id>   # chỉ sau khi người dùng duyệt đúng các file edit này
python tools/blender/blender.py mesh-prep <c>_raw_v<NN>.glb --out <dir> [--concept <concept>.png] [--keep-zone zones.json] [--quad-faces 20000 | --decimate N]   # phôi → nền điêu khắc: báo cáo lưới, remesh, turntable đất sét, IoU bóng
python tools/blender/blender.py mesh-check <mesh>.glb [--concept <concept>.png] [--sheet s.png]   # báo cáo lưới + IoU bóng, không Blender
python tools/blender/blender.py mesh-check <mesh>.glb --concept C.png --fov 20 [--yaw-search 10:5] [--porosity] [--vcol] [--fix-vcol <mới>.glb]   # IoU phối cảnh, độ rỗ, màu đỉnh sRGB hai lần; --fix-vcol không ghi đè (#167, #146)
python tools/blender/blender.py retopo <lưới kín>.glb|.obj|.blend --out <dir> [--faces 70000] [--adaptivity 1] [--from-obj F.obj] [--labels regions.npz --drop-labels a,b]   # AutoRemesher CLI trong comfy.lock.json (kiểm exe_sha256, không tự tải), CPU, không khoá GPU (#242)
python tools/blender/blender.py uv <thân>.blend --out <dir> [--regions uv_regions.json] [--check-only]   # SLIM + UDIM theo nhóm (chọn MẶT), px/m, độ giãn, texel chồng phải = 0, texel tự gấp được báo; không bake (#242, #212, #220)
python tools/blender/blender.py mcp-session start [<file>.blend] | call --code-file <bước>.py [--timeout 120] | stop | list   # phiên Blender MCP nền riêng của agent: cổng 9881–9889 theo FILM_AGENT, không bao giờ 9876, CPU, không render/bake, không tool *_for_cli; stop khi xong (#232)
python tools/gpu_run.py [--label L] [--wait SEC] -- <lệnh ...> | status   # khoá GPU chung mọi worktree; render Blender, comfy.py run tự lấy khoá
python tools/review/review.py up [--no-ngrok | --tunnel ngrok|tailscale|cloudflared] | down | url [--file <build>/<file> [--local] [--inline]] | status   # web app xem trực tiếp (Docker + tunnel), chỉ máy chủ lab; url --file in link tải ?dl=1
python tools/review/review.py monitor [--stop|--restart] [--comfy-log PATH]  # monitor.py: số đo máy + tiến độ ComfyUI lên bảng theo dõi (chỉ nhãn job, không dòng lệnh)
python tools/review/review.py watch <project> [--episode q01t03] [--stop|--restart|--once]  # watch.py: ảnh WIP, mp4, .blend→GLB của out/<project>/ lên bảng
python tools/review/review.py publish-video <clip>.mp4 --build <id> --label L [--link] | publish-model <model>.glb --build <id>   # --link: hard link cùng ổ, không chép file vài GB
python3 tools/compose/inline.py <film>/film.html --preflight          # chạy thử mọi shot bằng node trước khi render: khoá sai, thiếu neo, L1 lộ mép, figure >25 %; thoát 1 khi có ERROR
python3 tools/compose/grade.py <renders3d/s<NN>|ảnh|thư mục PNG|clip.mp4> <OUT> --style styles/<id> [--subject <asset>] [--params <tập>/grade.json]   # grade thuỷ mặc hai lớp; --preview P.png, --export-lut F.cube, --check
python3 tools/styleframes.py sheet <khung|thư mục> --out <tập>/review/styleframes/<id>_contact_v01.png [--palette-out <...>_palette_v01.png] | compare <khung chuẩn>.png <khung shot>.png   # style frame khâu 3b
python3 tools/refs_fetch.py search "<từ khoá>" [--limit 20] [--free-only] | fetch <File:…|link> --out out/<project>/assets/refs/<slug>/iconography --name <tên>   # ảnh Commons có giấy phép, ≤ 1600 px, _credits.jsonl
python3 tools/assets.py search --type hdri|texture|model [--tag T] | plan <id> ... --asset-root out/<project>/assets | fetch <id> ... --asset-root ... --yes   # asset CC0 (Poly Haven, ambientCG); hỏi trước khi fetch
bash tools/doctor.sh [--quick] [--episode projects/<project>/ep<NN>-<slug>]   # --episode: thiếu watermark lời bình sau G3 là FAIL
bash tools/ci.sh [--install] [-- test_x ...]   # bộ test miễn phí (python ≥ 3.10, bash -n, lint compose, unit test); --install cài requirements-ci.txt
```
- Mã thoát của `ark.py image|video|lambda-job prepare`: **2** = từ chối tại chỗ, chưa gửi gì → sửa lệnh; **3** = vượt trần;
  **1** = request đã rời máy, xem dòng ledger. File đầu ra đã tồn tại bị từ chối (tăng `_v<NN>`; `--overwrite` chỉ cho thử
  tay); `budget.yaml` chỉ nhận `images / video_seconds / models / ledger_required`; `matte.py` và `upscale.py` không ghi đè
  ảnh gốc. `ark.py video` mặc định 720p, chỉ nhận `480p|720p|1080p`.
- `matte.py --method rembg` dùng model `u2net` (đổi bằng `--rembg-model` / `FILM_REMBG_MODEL`); model chưa tải sẵn thì bị từ
  chối, không tự tải (`--allow-download`).
- Khung đầu của clip luôn do `tools/compose/keyframe.py` tạo (`clips/..._start_v<NN>.png`, không lấy file trong `plates/`);
  khung clip tách nền bằng `tools/layers/matte_seq.py`, không chạy `matte.py` từng khung.
- Âm thanh bằng code: `tools/audio/score.py` (cổ cầm, tỳ bà, koto, cồng, trống khung, drone, bộ tiếng động;
  `tools/audio/README.md`). Chỉ viết phần `music` khi người dùng đã chọn nhạc code; `foley` dùng được với mọi lựa chọn.
  `score.json` là dữ liệu dự án (không commit). Chất âm chưa có người nghe duyệt.
- Xem trực tiếp (`tools/review/README.md`): `blender.py render|turntable|keyframes` và `comfy.py run` nhận `--review <build>`
  (hoặc `FILM_REVIEW_BUILD`), tắt mặc định, không có server vẫn chạy bình thường. Review chỉ publish file nằm trong
  `out/_review/media/`; URL công khai không đăng nhập = ai có link cũng thấy mọi thứ đã publish (lựa chọn của chủ lab):
  không publish dữ liệu không muốn lộ, `review.py down` khi không dùng. Không đọc/in cấu hình hay token của tunnel.
  Thư mục media là `out/_review/media` của checkout chính (cả từ worktree) hoặc `FILM_REVIEW_MEDIA`. Build mang chip
  `tags` theo `tools/review/tags.json` (`kind`, `engine`, `look`, `project`, `episode`, `subject`, `shot`, `stage`).
- Lời bình: chỉ `tools/tts/vieneu_tts.py` (agent `film-narrator`; cài sẵn bởi setup script theo `requirements-tts.txt`,
  máy chủ lab: venv trên D: qua `FILM_TTS_PYTHON`, `docs/setup-local-windows.md`;
  bản cuối luôn `--require-watermark`); không dùng `tts.py`/`keys.py` của cinecode (chúng tìm khóa).
- Chọn model và giới hạn: `docs/MODELS.md`.
- Ảnh **pro** hoặc **4K** vượt giới hạn 30 s của proxy → dùng Lambda (`lambda/README.md`), không dùng `--force`.
  Mọi job Lambda đi qua `ark.py lambda-job prepare` (kiểm trần, ghi `pending`, in payload) và `lambda-job finish`
  (dòng cuối; worker chết quá `deadline` → `--give-up`); không có ledger thì không gọi Lambda. Trạng thái đóng của ledger thêm
  `abandoned` (vẫn tính) và `failed-unsent` (không tính). Agent (`FILM_AGENT`) không được dùng `--no-budget`/`--force`.
- Hai bản `ledger.csv` của một tập (hai phiên, hai file trên Drive) → `ark.py ledger-merge`, không lấy bản mới nhất.
- Video chạy dạng task bất đồng bộ, không bị giới hạn 30 s; một video 5 s mất ~2–3 phút → chạy Bash với timeout dài
  hoặc `run_in_background`.

## Quy ước file
- Media gen ra để trong `out/<project>/ep<NN>/{plates,clips,renders}/` (git bỏ qua), đặt tên theo
  `docs/CONVENTIONS.md` §2. Không commit ảnh/video.
- Sau khi người dùng duyệt shot: `python3 tools/bundle.py out/<project>/ep<NN> --shot s<NN>` (tập trên 99 shot: `s<NNN>`) rồi tải zip lên Drive
  `ClaudeFilmLab/<ProjectName>/04_SanXuat/ep<NN>-<slug>/<YYYY-MM-DD>/` bằng connector Google Drive (`create_file` với
  tham chiếu file `sha256:<hash>:<đường dẫn>` mà bundle.py in ra; người dùng duyệt mỗi lần tải). Bản dựng đã nằm trong
  `_ChuaDuyet/`: duyệt xong chuyển (bản cuối vào `05_ThanhPham/ep<NN>-<slug>/`).
- Container bị thu hồi khi phiên rảnh: thay đổi mã/quy trình (lõi) phải commit + push; dữ liệu dự án phải đẩy lên Drive
  trước khi kết thúc. Render, lời bình (`vo/`), âm thanh (`audio/`) đẩy **ngay khi tạo xong**, chưa duyệt, vào
  `04_SanXuat/<tập>/_ChuaDuyet/`; còn `!!! UNSAVED MEDIA` (`drive_sync.py plan`) / `UNSAVED media` (`status.py`) thì chưa dừng phiên.

## Khi cải tiến repo
- Sửa `tools/ark.py` → cập nhật `docs/MODELS.md` nếu đổi model, chạy `tools/doctor.sh`.
- Gặp lỗi mới → thêm vào `docs/RUNBOOK.md` (triệu chứng, nguyên nhân, cách xử lý).
- Trước khi commit: `bash tools/ci.sh`. Tài liệu nhắc lệnh, cờ hay đường dẫn mới thì `tests/test_docs.py` phải qua.
- Sửa `lambda/ark_image_worker.py` → triển khai lại theo `lambda/README.md` (mục "Triển khai lại"); `build_deploy.py --check`
  in hai mã băm phải khớp với function đang chạy.
- Sửa `tools/toon/*.js` → tăng `T.VERSION` trong `rig.js`, chạy `tests/test_toon.py` (node + trình duyệt) và
  `tests/test_method_code.py`; look/hậu kỳ mới → thêm vào `looks.json` và `TOON.LOOKS`/`TOON.POSTS` (`toon.js`).
  Đổi phiên bản three.js: `tools/toon/three.lock` + `docs/setup-script.sh` (`THREE_VER`), `docs/RUNBOOK.md` ("three.js").
- Sửa `tools/compose/*.js` → tăng `C.VERSION` trong `core.js`, chạy test (`tests/test_compose_js.py`,
  `tests/test_compose_character.py`, `tests/test_compose_figure.py` cần node) và `python3 tools/compose/inline.py --lint`. Module mới → thêm vào `ORDER`
  của `inline.py` và `motions.json` (trừ `preflight.js`: công cụ kiểm, không nhúng vào film).
- Mã phỏng theo dự án khác → ghi nguồn ở đầu file và thêm một dòng vào `THIRD_PARTY.md`.
- Lỗi đã biết nhưng chưa sửa và việc hoãn lại: `docs/BACKLOG.md`.
- Sửa render Blender (`scene.py`, `looks.*`, `presets.py`, `render_presets.*`) → chạy `tests/test_golden_v1.py` trên máy lab; đổi golden chỉ theo
  docstring của test. Render GPU không lặp lại byte (beauty Cycles – OIDN chạy GPU mặc định, #185 –, normal, line): so bằng SSIM, chỉ
  depth/mask/beauty EEVEE/beauty.mp4 EEVEE so hash.
- Tri thức kỹ thuật V1 (luật, lỗi đã gặp, số đo): `docs/knowledge/` – tra `rules.md` và `failures.jsonl` trước khi giao việc cho agent;
  lỗi mới ghi vào đó (phần chung; dòng mới của `failures.jsonl` phải có `check`, rồi `python tools/knowledge.py stats --write-readme`) hoặc `projects/<project>/KNOWLEDGE.md` (phần dự án).
- cinecode được ghim ở `tools/compose/cinecode.ref` (= `CINECODE_REF` trong `docs/setup-script.sh`); đổi ghim theo
  `docs/RUNBOOK.md` ("cinecode đổi template"), không `git pull` trong thư mục skill.
- Phát hành: `docs/RELEASING.md`. Claude chỉ sửa `CHANGELOG.md` và mở PR; **không** `git tag`, không push tag, không gọi
  API release (phiên cloud bị chặn 403 – đúng như dự kiến, không thử lại). Tag và GitHub Release do người dùng tạo tay
  (ngoại lệ duy nhất: phiên local khi chủ dự án yêu cầu trực tiếp, `docs/RELEASING.md` mục 2).
