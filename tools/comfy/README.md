# Video AI tại chỗ bằng ComfyUI (`tools/comfy/`)

Tạo clip có tiếng bằng model **MiniMax H3** chạy trong **ComfyUI trên máy của chủ dự án** (Windows, RTX 5070 Ti 16 GB),
**miễn phí**, ghi vào ledger của tập như một request Seedance nhưng **chi phí 0** (không trừ trần nào của
`budget.yaml`). Chỉ dùng được trong **phiên Claude Code local** trên máy đó; phiên cloud không có GPU, không có ComfyUI.
Cũng tạo **ảnh concept** bằng Qwen-Image 2512 (`qwen-t2i`, mục "Tạo ảnh concept"), **sửa ảnh** bằng
Qwen-Image-Edit 2511 (`qwen-edit`, mục "Sửa ảnh") và **phôi 3D** của sinh vật bằng Hunyuan3D 2.1 (`hunyuan3d`, mục
"Tạo phôi 3D"); kiểm kê và tải model có hỏi trước (mục "Quản lý model").

| File | Việc |
|---|---|
| `comfy.py` | CLI (chỉ thư viện chuẩn; Pillow để cắt khung hình): `ping`, `start`, `install`, `models`, `workflows`, `run`, `interrupt` |
| `hybrid.py` | chuỗi shot lai: khung khoá Blender → Qwen-Image-Edit → kiểm bằng mắt → H3 nối khung → ghép (mục "Chuỗi shot lai"); concept: `tools/concept.py` |
| `mesh3d.py` | `run` của workflow ảnh → 3D (`hunyuan3d`): kiểm nền, vuông hoá ảnh vào, tải GLB (Pillow + numpy) |
| `pixal3d.py` | `run pixal3d` / `pixal3d-mv`: một ảnh (FOV từ MoGe-3) hoặc mặt trước + 1–3 góc dựng cùng tỉ lệ (mục "Phôi Pixal3D") |
| `mesh_solid.py` | `run mesh-solid`: lưới vụn → một vỏ kín bằng node lõi `RemeshMesh` (solid) → `FillHoles`, không cần model (mục "Làm kín lưới") |
| `sheet_split.py` | cắt bảng nhiều góc thành ảnh từng góc cho `pixal3d --views` + số đo lọc seed (`split`), kiểm bộ góc theo clay của chính góc đó (`check`); chỉ CPU, không gọi ComfyUI (mục "Bảng nhiều góc") |
| `comfy.lock.json` | ComfyUI portable ghim phiên bản (tuỳ chọn) + tên, thư mục, kích thước các file model theo bộ (`minimax-h3`, `qwen-image`, `qwen-image-edit-2511`, `hunyuan3d-2.1`; sha256 chưa ghim: `null`), nguồn Hugging Face (`hf`) và giấy phép của bộ (`sets`) |
| `workflows/<id>.json` | graph ComfyUI dạng **API** (không subgraph, không node bị bypass), giá trị mặc định do lab đặt |
| `workflows/<id>.meta.json` | bản đồ tham số (node → input), luật khung hình/kích thước, phần tuỳ chọn, ref và guide |

## Cài đặt trên máy chủ dự án

- ComfyUI có sẵn: **Comfy Desktop** (ComfyUI v0.43.1, Python 3.13, torch cu130) ở
  `%LOCALAPPDATA%\Comfy-Desktop\ComfyUI-Installs\ComfyUI` (`ComfyUI\.venv\Scripts\python.exe` + `ComfyUI\main.py`; `standalone-env` chỉ là trình
  thông dịch gốc, không có torch). Đây là
  `FILM_COMFY_HOME` mặc định trên Windows. Bản portable (`python_embeded\python.exe` + `ComfyUI\main.py`) cũng dùng được
  khi trỏ `FILM_COMFY_HOME` vào nó.
- Model dùng chung của Desktop: `%LOCALAPPDATA%\Comfy-Desktop\ComfyUI-Shared\models` (= `FILM_COMFY_MODELS` mặc định).
- `install` **không bao giờ tải model**: chỉ kiểm và in file nào thiếu. `install --portable` tải và giải nén bản portable
  ghim trong lock (kiểm sha256) khi máy chưa có ComfyUI nào.

```bash
python tools/comfy/comfy.py install --dry-run          # ComfyUI ở đâu, layout, phiên bản; model đủ chưa
python tools/comfy/comfy.py models --verify            # có mặt / đúng kích thước / sha256 (chỉ khi lock ghim)
python tools/comfy/comfy.py start                      # chạy ComfyUI không giao diện; không làm gì nếu đã có server
python tools/comfy/comfy.py ping                       # phiên bản, torch, GPU, VRAM, có --offline không
python tools/comfy/comfy.py workflows                  # các workflow, tham số, ràng buộc
```

`start` chạy chính môi trường Python của Desktop, **không đụng tới cài đặt của Desktop**:
`<python> -s <home>\ComfyUI\main.py --listen 127.0.0.1 --port 8188 --disable-auto-launch --offline
--extra-model-paths-config <yaml instance của Desktop> --input/--output/--temp/--user-directory <FILM_COMFY_WORK>\...`,
chạy tách rời, log vào `<FILM_COMFY_WORK>\server.log`, chờ tối đa `--wait` giây. `FILM_COMFY_WORK` mặc định là
`out\_comfy\` của lab (git bỏ qua, trên ổ của lab): ảnh tải lên, clip, file tạm của lab không rơi vào thư mục
`ComfyUI-Shared\input|output` của Desktop (ổ C: ít chỗ, và đó là file riêng của chủ lab). Model vẫn đọc từ thư mục
model chung của Desktop. `--offline` chặn các
**node API trả phí** (partner nodes); nếu bản ComfyUI không có cờ đó thì `start` từ chối. Nếu đã có server trả lời ở
`FILM_COMFY_URL` (ví dụ app Desktop đang mở) thì `start` báo và không làm gì. `start --dry-run` chỉ in lệnh.

## Workflow

| id | ledger `model` | đầu vào | model |
|---|---|---|---|
| `h3-i2v` | `comfy:h3-i2v` | `--image` khung đầu, tuỳ chọn `--last` khung cuối (first-last frame); không `--image` = text-to-video | `minimax_h3_fl2va_pruned_int8_convrot` |
| `h3-r2v` | `comfy:h3-r2v` | `--ref` 1–9 ảnh tham chiếu (`<Picture 1..n>` trong prompt), tuỳ chọn `--guide GIÂY=ẢNH` neo hình theo thời gian | `minimax_h3_ref2va_pruned_int8_convrot` |
| `qwen-t2i` | `comfy:qwen-image` (kind `image`) | chỉ chữ: `--prompt`/`--prompt-file` (file chữ UTF-8), `--negative`, `--size WxH` | `qwen_image_2512_fp8_e4m3fn` (mục "Tạo ảnh concept") |
| `qwen-edit` | `comfy:qwen-edit` (kind `image`) | `--image` ảnh cần sửa, tuỳ chọn `--ref` (tối đa 2), `--prompt`, `--lightning 4` hoặc `8`, `--denoise`, `--size WxH` | `qwen_image_edit_2511_fp8mixed` (mục "Sửa ảnh") |
| `hunyuan3d` | `comfy:hunyuan3d` (kind `image`) | `--image` concept nền trắng, `--octree 256\|512`, `--steps`, `--cfg`, `--seed`, `--allow-bg` | `hunyuan_3d_v2.1` (mục "Tạo phôi 3D") |
| `mesh-solid` | `comfy:mesh-solid` (kind `image`) | `--mesh` GLB thô, `--remesh-res`, `--fill`, `--holes`, `--drop-small`, `--revoxel` | không có (node lõi; mục "Làm kín lưới") |
| `pixal3d` / `pixal3d-mv` | `comfy:pixal3d` / `comfy:pixal3d-mv` (kind `image`) | `--image` (mặt trước) nền trắng, tuỳ chọn `--views TRÁI,SAU,PHẢI` (nền trắng hoặc PNG RGBA đã tách nền), `--fov`, `--steps`, `--cfg`, `--seed`, `--voxel-res`, `--faces`, `--texture-size`, `--allow-bg` | `pixal3d_int8_convrot` / `pixal3d_multiview_int8_convrot` + `dino_v3_L_naf_fp32` (mục "Phôi Pixal3D") |

Cả hai dùng chung text encoder `qwen3vl_32b_minimax_h3_nvfp4_awq` (`CLIPLoader` type `minimax`), VAE hình
`minimax_h3_video_vae_int8_convrot`, VAE tiếng `minimax_h3_audio_vae_fp32`; đầu ra mp4 H.264 có tiếng
(`VAEDecodeAudio` → `CreateVideo` → `SaveVideo`). Graph dựng lại từ template chính thức của ComfyUI
(`video_minimax_h3_i2v`, `video_minimax_h3_r2v`, `video_minimax_h3_multiframe_reference`): chỉ lấy lớp node, tên input và
cách nối; mọi giá trị (prompt, thời lượng, kích thước, seed, số bước, công tắc Lightning) là của lab.

Luật của H3 (comfy.py tự áp dụng):
- **24 fps**, độ dài khung là lưới **17k+5**: `--seconds` được làm tròn **lên** (5 s → 124 khung = 5,17 s; 10 s → 243;
  tối đa 362 khung ≈ 15 s; dưới 124 khung là ngoài khoảng đã huấn luyện, in cảnh báo). Ledger ghi độ dài thật của clip.
- Khung **768p = 1344×768** (khung huấn luyện, mặc định, bản chất lượng) · **480p = 864×480** (bản nháp).
- Node H3 **kéo giãn** khung đầu vào cho vừa khung: comfy.py **cắt giữa** ảnh theo đúng tỉ lệ khung rồi thu phóng
  **Lanczos** về đúng kích thước, vào một file tạm, trước khi tải lên (không bao giờ đụng file gốc, không bao giờ
  nearest-exact). Áp dụng cho `--image`, `--last`, `--guide`; ảnh `--ref` được tải lên nguyên trạng (node tự thu nhỏ theo
  `--ref-size match|max`).
- Checkpoint đã chưng cất CFG: `BasicGuider` (cfg 1), **không có prompt âm** (`--negative` bị từ chối).
- 20 bước mặc định. `--turbo` bật LoRA Lightning (h3-i2v 6 bước, h3-r2v 4 bước): **chỉ cho bản nháp**, không dùng cho
  cảnh có mặt người hay bản chất lượng (in cảnh báo).
- Tốc độ đo trên máy chủ dự án (2026-11-25): clip 5,17 s (124 khung) 1344×768, 20 bước = 713 s GPU, ~34 s mỗi bước
  (model 20 GB chạy từ RAM vì VRAM 16 GB); bản nháp 864×480 ~10 s mỗi bước (log Desktop) ≈ 4 phút cho 5 s.
  `run` in ước lượng theo số này.

### Prompt

`--prompt "..."` (nguyên văn) hoặc `--prompt-file F.json|F.yaml` với đúng các trường, comfy.py ghép thành các khối
`tên_trường:` + nội dung, cách nhau một dòng trống:
- `h3-i2v` có khung đầu: dòng đầu tiên là nguyên văn
  `For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.`
  (comfy.py tự thêm nếu prompt chưa có), một dòng trống, rồi `integrated_multimodal_description`, `overall_soundscape`,
  `non_diegetic_music`.
- text-to-video (`h3-i2v` không `--image`): ba trường trên, không có dòng đầu.
- `h3-r2v`: `subject_definitions`, `summary`, `retention_analysis`, `detailed_description`, `overall_soundscape`,
  `non_diegetic_music`; ảnh tham chiếu gọi là `<Picture 1>`, `<Picture 2>`… theo thứ tự `--ref`.

## Tạo clip

```bash
python tools/comfy/comfy.py run h3-i2v --image clips/ep01_s03_start_v01.png --prompt-file s03.json \
    --seconds 5 --out out/<project>/ep01/clips/ep01_s03_clip_v01.mp4 --ledger out/<project>/ep01/ledger.csv --dry-run
python tools/comfy/comfy.py run h3-i2v --image START.png --last END.png --prompt-file s03.json --res 480p --turbo \
    --out out/<project>/ep01/clips/ep01_s03_draft_v01.mp4 --ledger out/<project>/ep01/ledger.csv
python tools/comfy/comfy.py run h3-r2v --ref hero.png --ref place.png --guide 0=key1.png --guide 4.5=key2.png \
    --prompt-file s07.yaml --seconds 6 --out out/<project>/ep01/clips/ep01_s07_clip_v01.mp4 --ledger out/<project>/ep01/ledger.csv
python tools/comfy/comfy.py interrupt --ledger out/<project>/ep01/ledger.csv      # dừng job của mình đang chạy
python tools/comfy/comfy.py free        # POST /free: ComfyUI trả VRAM (sau lô --keep-models dừng giữa chừng); không chạy gì
```

- `--dry-run`: kiểm hết, in tóm tắt graph (số node, kích thước, khung, seed, cách cắt ảnh, model, prompt đã ghép, ước
  tính thời gian GPU), không liên lạc server, không ghi ledger. Luôn chạy trước.
- Luồng: kiểm tại chỗ → `/system_stats` + `/object_info` (node và model có trên server không) → cắt/thu phóng khung
  → tải ảnh lên (`/upload/image`, tên duy nhất theo request) → dòng ledger `pending` (đã có `task_id` = prompt id) →
  `POST /prompt` → hỏi `/history/<id>` mỗi 2 s, in dòng `step <trạng thái> elapsed <s>s` → tải mp4 qua `/view`, ghi
  nguyên tử → sidecar `<out>.json` → dòng ledger cuối.
- Sidecar `<out>.json`: workflow, sha256 của file workflow và của graph đã điền (graph cũng được lưu), prompt id, seed,
  prompt, kích thước, số khung, fps, bước, turbo, guide, ảnh vào (sha256 gốc và bản đã tải lên), file model, phiên bản
  ComfyUI/torch/GPU, giây GPU (từ mốc `execution_start` → `execution_success`).
- `--keep-frames`: tách thêm khung PNG gốc vào `<clips>/<tên clip không đuôi>/raw/000001.png…` (cần ffmpeg) – đúng chỗ
  `check_episode.py` chấp nhận và `tools/layers/matte_seq.py` đọc khung gốc.
- `--seed` mặc định ngẫu nhiên, luôn in ra và ghi lại; `--timeout` (mặc định 2400 s) quá thì job bị dừng.
- **Hàng đợi GPU**: `run` (trừ `--dry-run`) giữ khoá GPU chung của lab (`tools/gpu_run.py`) từ ngay trước dòng ledger
  `pending` tới khi job xong; Blender hay job khác đang giữ thì chờ (in người giữ). `FILM_GPU_WAIT=<giây>` từ chối
  (mã 2, chưa gửi gì, không dòng ledger) khi chờ quá; `FILM_GPU_QUEUE=0` tắt hàng đợi. Lấy được khoá thì kiểm lại
  đầu ra (lần chạy khác cùng `--out` có thể đã xong trong lúc chờ: mã 2, chưa gửi gì, không dòng ledger); lúc tải về
  không bao giờ ghi đè file vừa xuất hiện.
- **Kiểm đường dẫn và dung lượng trước khoá** (#175): ngay trước khi vào hàng đợi GPU, `--out` phải qua
  `tools/pathsafe.py` (`check_output`: không đường dẫn tương đối từ thư mục ngoài lab, không nằm trên ổ hệ thống ngoài
  lab) và `tools/storage.py` (`preflight`: số khung × cỡ khung, GLB giữ sẵn 150 MB; ổ dữ liệu giữ 5 GB, ổ C: giữ
  40 GB, đầu ra dài không bao giờ lên ổ C:). Không đạt: mã 2, chưa gửi gì, không dòng ledger. In một dòng `storage: …`.
  Khoá được xin với `reclaim=False` tường minh (job comfy cần model của nó).
- **`/free` trước khi chờ** (#168): khi `run` phải chờ sau một job không phải của `comfy.py` (render Blender, bench) và
  ComfyUI đang rảnh (`GET /queue` rỗng), nó gọi `POST /free` trước khi chờ: model do lần `--keep-models` trước để lại
  (~8 GB) không chiếm VRAM của người đang giữ khoá suốt thời gian chờ. Không gọi khi người giữ là một job comfy hay
  ComfyUI đang có job; lỗi chỉ là cảnh báo.
- **Giải phóng VRAM**: hết job (thành công hay lỗi), trước khi nhả khoá, `run` gọi `POST /free`
  (`unload_models`, `free_memory`) để việc kế tiếp (render Blender) có đủ 16 GB. `--keep-models` bỏ bước này khi chạy
  nhiều job comfy liên tiếp (lần sau khỏi nạp lại model 20 GB); job cuối của loạt thì bỏ cờ.
- Mất server khi đang hỏi `/history`: `run` giữ khoá thêm tối đa 10 phút, chờ prompt rời hàng đợi (`/queue`) rồi mới
  nhả; quá hạn thì dòng ledger ghi `MAY STILL RUN` kèm lệnh `comfy.py interrupt --prompt-id <id>`.

## Tạo ảnh concept (`qwen-t2i`)

Qwen-Image 2512 (fp8) chạy local, miễn phí: ảnh concept (sinh vật, đạo cụ, bối cảnh) để người dùng chọn trước khi dựng
3D. Model đã có trên máy chủ lab (bộ `qwen-image` trong `comfy.lock.json`): không tải gì.

```bash
python tools/comfy/comfy.py run qwen-t2i --prompt "..." --size 1664x928 --seed 7 \
    --out out/<project>/<id>/concepts/<id>_phuong-hoang_v01.png --ledger out/<project>/<id>/ledger.csv --dry-run
python tools/comfy/comfy.py run qwen-t2i --prompt-file concept.txt --turbo --seed 7 \
    --out out/<project>/<id>/concepts/<id>_phuong-hoang_draft_v01.png --ledger out/<project>/<id>/ledger.csv
```

- Graph (node lõi của ComfyUI): `UNETLoader` → `ModelSamplingAuraFlow` (shift 3.1) → `KSampler` (euler/simple, 30 bước,
  cfg 2.5); `CLIPLoader` `type: qwen_image` (`qwen_2.5_vl_7b_fp8_scaled`); `EmptySD3LatentImage`; `VAEDecode`
  (`qwen_image_vae`); `SaveImage`. `--turbo` chèn `LoraLoaderModelOnly` (Wuli Turbo LoRA 2 bước, cfg 1): **chỉ nháp**.
- `--size WxH` bội số 16, mỗi cạnh 256–2048 (mặc định 1664x928); ngoài các khung đã huấn luyện (1328x1328, 1664x928,
  928x1664, 1472x1104, 1104x1472, 1584x1056, 1056x1584) thì cảnh báo. `--steps`, `--cfg`, `--negative` đè mặc định.
- Từ chối (2): cờ của video (`--image`, `--last`, `--ref`, `--guide`, `--seconds`, `--res`, `--keep-frames`), `--out`
  không phải `.png` hoặc đã có (tăng `_v<NN>`), size sai; các luật chung (allow list, server, model, ledger) như clip.
  Ngược lại `--size`/`--cfg` với workflow H3 cũng bị từ chối.
- Đầu ra: `<out>.png` + sidecar `<out>.png.json` (prompt, negative, seed, size, bước, cfg, turbo, model, graph, giây GPU).
  Ledger: `kind image`, `model comfy:qwen-image`, `size WxH`, `count 1`, chi phí 0.
- Tiến độ: comfy.py nghe websocket `/ws` của ComfyUI (thư viện chuẩn) và in `step <n>/<tổng>` mỗi bước sampler; không
  mở được websocket thì báo tiến độ theo thời gian ước lượng. `--review BUILD`: build kiểu `image`, mỗi bước sampler
  là một sự kiện tiến độ, ảnh xong là một `step` (không gửi prompt lên trang công khai).
- Tốc độ (chủ lab đo, RTX 5070 Ti, model đã nạp): **~135 s cho 30 bước ở 1664x928**; `run` ước lượng theo
  ~4 s mỗi bước × số điểm ảnh + ~15 s; `--turbo` ~25 s. Lần chạy đầu của phiên thêm thời gian nạp model (20 GB).
- Graph chưa được xác nhận với `/object_info` của server thật (`"verified": false`); bản thử tạm của chủ lab chạy được
  với cùng các node lõi.

## Sửa ảnh (`qwen-edit`)

Qwen-Image-Edit 2511 (fp8mixed) chạy local, miễn phí: vẽ lại **một ảnh** theo prompt (bề mặt, chất liệu, mặt, xoá bộ
phận) mà giữ dáng và bố cục. Dùng cho **ảnh tĩnh và khung khoá** (khung đầu/cuối của clip H3), không cho mọi khung
(`.claude/skills/film-compose-shot/references/local-video.md` §8). Model là bộ `qwen-image-edit-2511` của
`comfy.lock.json` (đã có trên máy chủ lab); bộ mã hoá chữ và VAE dùng chung với `qwen-image`.

```bash
python tools/comfy/comfy.py run qwen-edit --image <render>.png --prompt "..." --lightning 4 --seed 1717 \
    --out out/<project>/<id>/edit/<id>_s21_last_edit_v01.png --ledger out/<project>/<id>/ledger.csv --dry-run
python tools/comfy/comfy.py run qwen-edit --image <render>.png --ref <concept>.png --ref-mode vl --prompt-file p.txt \
    --denoise 0.8 --lightning 8 --out out/<project>/<id>/edit/<id>_s21_first_edit_v01.png --ledger out/<project>/<id>/ledger.csv
```

- `--image` = ảnh 1 (ảnh được sửa); `--ref` = ảnh 2, 3 ("Picture 2/3" trong prompt), tối đa 2 (model đọc tối đa 3 ảnh).
  Ảnh tải lên nguyên trạng; graph thu ảnh 1 về ~1 MP (giữ tỉ lệ, bội 16), làm việc ở đó rồi phóng **Lanczos** về cỡ
  ảnh vào. `--size WxH` đổi cỡ ra (64–4096). Khác tỉ lệ ảnh vào (#197): lệch tới 2 lần thì cắt giữa, có cảnh báo; lệch
  hơn 2 lần thì **từ chối** (ảnh dọc → bảng ngang 2048×768 từng mất gần hết nội dung) cho tới khi chọn `--fit pad`
  (đệm nền trắng quanh ảnh 1 cho đúng tỉ lệ `--size` trong file tạm rồi mới tải lên, không mất gì; sidecar ghi
  `fit`, `inputs.image1.padded`) hoặc `--fit crop` (cắt giữa như cũ). `--fit` không kèm `--size` bị từ chối.
- Mặc định **40 bước, cfg 4** (thật nhất, ~4 phút). `--lightning 4` / `--lightning 8`: LoRA lightx2v, 4 / 8 bước, cfg 1
  (~20 s / ~30 s); 4 bước thường đủ, 8 không hơn rõ. `--steps`, `--cfg` đè mặc định.
- `--denoise` (mặc định 1.0): 1.0 vẽ lại hẳn (sửa được khối, nhưng trôi giữa các khung); 0.6–0.85 giữ dáng của ảnh 1,
  ở cận cảnh gần như chỉ đổi màu.
- `--negative` chỉ khi cfg > 1: ở cfg 1 (mọi `--lightning`) sampler không dùng prompt âm, `comfy.py` **từ chối** (mã 2)
  và nói lý do. Điều cần tránh viết vào prompt ("keep everything else exactly").
- `--ref-mode full` (mặc định, cách nối của mẫu Comfy): mọi ảnh cũng thành latent tham chiếu; `--ref-mode vl`: ảnh tham
  chiếu chỉ vào bộ mã hoá Qwen2.5-VL, latent tham chiếu duy nhất là ảnh 1 (giữ bố cục ảnh 1, mượn màu).
- Graph (node lõi): `UNETLoader` → `ModelSamplingAuraFlow` (3.1) → `CFGNorm` → [`LoraLoaderModelOnly`] → `KSampler`
  (euler/simple); `LoadImage` → `ImageScaleToTotalPixels` → `TextEncodeQwenImageEditPlus` (+/−) và `VAEEncode`;
  `FluxKontextMultiReferenceLatentMethod` (`index_timestep_zero`); `VAEDecode` → `ImageScale` → `SaveImage`.
- Đầu ra, ledger, khoá GPU, `/free`, `--keep-models`, websocket, `--review` như `qwen-t2i`: `<out>.png` + sidecar
  `<out>.png.json` (thêm ảnh vào và sha256, cỡ làm việc, denoise, lightning, ref_mode); ledger `kind image`,
  `model comfy:qwen-edit`, chi phí 0. Chưa xác nhận với `/object_info` của server thật (`"verified": false`); script
  thử của chủ lab chạy được với cùng các node.
- Ngoài allow list, `run` còn đọc `python_module` của từng node trên server (`/object_info`): node từ `comfy_api_nodes`
  (API trả tiền) hay `custom_nodes` bị từ chối trước khi gửi gì; module lạ khác chỉ cảnh báo. Áp dụng cho mọi workflow.

## Quản lý model (`models --inventory`, `--suggest-clean`, `--fetch`)

```bash
python tools/comfy/comfy.py models --inventory                  # mọi file model, họ, workflow nào dùng, ổ trống
python tools/comfy/comfy.py models --suggest-clean              # ứng viên xoá (không bao giờ xoá)
python tools/comfy/comfy.py models --fetch qwen-image-edit-2511 # chỉ in kế hoạch: file, dung lượng, tổng, ổ trống
python tools/comfy/comfy.py models --fetch qwen-image-edit-2511 --yes   # sau khi chủ lab đồng ý
```

- `--inventory` (chỉ đọc): quét thư mục model của ComfyUI (`FILM_COMFY_MODELS` / thư mục chung của Desktop, `base_path`
  của yaml extra_model_paths, `<ComfyUI>/models`), mỗi file một dòng: họ (H3, Qwen-Image, Qwen-Edit, Hunyuan3D, LTX,
  Wan, SeedVR2, Z-Image, other), GB, workflow của lab dùng nó (graph `workflows/*.json` + `workflows` trong lock), bộ
  của lock; cuối là tổng theo họ và dung lượng trống của từng ổ.
  Cột `status` là trạng thái registry của bộ chứa file (`-` = không thuộc bộ nào). Sau bảng: công cụ CLI của lab,
  **trọng số của `tools/geo3d/geo3d.lock.json`** (#143: mỗi bộ có bao nhiêu file, GB; file nhận theo đường dẫn
  `<geo3d>/<org>__<repo>/…`, không theo tên vì tên trùng nhau như `config.json`, `model.ckpt`; họ `geo3d`) và **registry**
  (mục "Registry model" dưới đây).
- `--suggest-clean` (chỉ đọc): thư mục trọng số của `geo3d.lock.json` không bao giờ vào danh sách. Ứng viên: file không workflow nào của lab và không bộ nào của lock dùng, bản trùng (cùng tên, cùng
  cỡ), phần tải dở `.part` / hỏng `.bad` (tên `…_.part`: dấu `\r` từ pipe shell, xem RUNBOOK). File lab dùng không bao
  giờ có trong danh sách (trừ bản trùng). Xoá bằng tay sau khi chủ lab đồng ý.
- `--fetch SET`: **luôn hỏi trước**. Không `--yes` thì chỉ in kế hoạch (không liên lạc mạng): file, có rồi / tải / tải
  tiếp `.part`, GB, tổng, ổ đích còn bao nhiêu. Có `--yes` (chỉ phiên chính; có `FILM_AGENT` thì bị từ chối): đọc danh
  sách repo Hugging Face cho **mọi** file trước (sai đường dẫn, sai cỡ so với lock, sha256 ghim khác LFS oid → dừng, chưa
  tải gì), rồi tải từng file vào `<file>.part` (tải tiếp bằng `Range`), kiểm cỡ + sha256 (ghim trong lock, không thì
  LFS oid của HF), **chỉ đổi tên khi khớp**, không bao giờ ghi đè (file đã có mà sai cỡ → từ chối, dời đi bằng tay);
  sai hash → `<file>.bad`. Thiếu chỗ (giữ lại 2 GB) → từ chối. Tên file chỉ xử lý trong Python; lock có tên chứa ký tự
  điều khiển (`\r`…), khoảng trắng đầu/cuối, `..` hay dấu `/` trong tên file → từ chối. Tên bộ gõ ở dòng lệnh được cắt
  khoảng trắng/xuống dòng (có cảnh báo).
- **Bộ của `tools/geo3d/geo3d.lock.json`** (#235; `hunyuan3d-omni`, `dinov2-large`, `unirig`, `hunyuan3d-part`):
  `models --set <bộ>` liệt kê file của bộ dưới thư mục trọng số geo3d (có / thiếu / sai cỡ, mã thoát 1 khi thiếu) kèm
  giấy phép và dòng registry; `models --fetch <bộ>` **chỉ in kế hoạch** (file, GB, nguồn HF ghi trong lock, ổ trống),
  không liên lạc mạng; `--fetch <bộ> --yes` bị từ chối (mã 2): comfy.py không bao giờ tải trọng số geo3d. Tên bộ có ở
  cả hai lock thì lock của comfy thắng; `--lock L` (lock khác) không đọc lock geo3d.
- Bộ có nguồn HF: `qwen-image-edit-2511` (Comfy-Org/Qwen-Image-Edit_ComfyUI + lightx2v/Qwen-Image-Edit-2511-Lightning;
  cần bộ `qwen-image`), `hunyuan3d-2.1` (Comfy-Org/hunyuan3D_2.1_repackaged; giấy phép Tencent Hunyuan Community, không
  áp dụng EU/UK/Hàn Quốc), `pixal3d` + `pixal3d-mv` (Comfy-Org/Pixal3D, MIT; sha256 ghim = LFS oid; cần bộ `trellis2` cho
  hai VAE và `geometry` cho MoGe-3). Repo/đường dẫn theo tài liệu ComfyUI, chưa kiểm với HF: sai thì `--fetch --yes` dừng ở bước
  đọc danh sách. `minimax-h3`, `qwen-image` chưa có nguồn trong lock (`--fetch` từ chối).

## Tạo phôi 3D (`hunyuan3d`)

Hunyuan3D 2.1 chạy local, miễn phí: **một ảnh concept → một mesh GLB không màu**, phôi để điêu khắc/retopo trong Blender
(`tools/blender/blender.py mesh-prep`; quy trình đủ: `.claude/skills/film-compose-shot/references/blender-method.md` §8).
Model `checkpoints/hunyuan_3d_v2.1.safetensors` (bản đóng gói Comfy-Org, 7,4 GB) đã có trên máy chủ lab.

```bash
python tools/comfy/comfy.py run hunyuan3d --image <concept_trang>.png --seed 7 --dry-run \
    --out out/<project>/characters/<c>/<c>_raw_v01.glb --ledger out/<project>/<id>/ledger.csv
python tools/comfy/comfy.py run hunyuan3d --image <concept_trang>.png --seed 7 --octree 512 --steps 50 \
    --out out/<project>/characters/<c>/<c>_raw_v02.glb --ledger out/<project>/<id>/ledger.csv
```

- Graph (node lõi, dựng lại từ template `3d_hunyuan3d-v2.1` của ComfyUI): `LoadImage` → `CLIPVisionEncode` (cắt giữa) →
  `Hunyuan3Dv2Conditioning`; `ImageOnlyCheckpointLoader` → `ModelSamplingAuraFlow` (shift 1.0) → `KSampler` (euler/normal,
  30 bước, cfg 5, denoise 1) trên `EmptyLatentHunyuan3Dv2` (4096) → `VAEDecodeHunyuan3D` → `VoxelToMesh` (surface net,
  ngưỡng 0,6) → `SaveGLB`.
- **Ảnh vào**: toàn thân trên nền trắng trơn (làm bằng Qwen-Image-Edit). `run` kiểm một viền 2 % quanh ảnh: dưới 98 %
  điểm ảnh trắng (nền màu, thân chạm mép) → từ chối (2); `--allow-bg` vẫn gửi (cảnh báo). Ảnh PNG trong suốt tính
  là nền trắng. Trước khi tải lên: cắt theo khung bao của vật (bỏ đốm lẻ ở mép), đệm thành ảnh vuông trắng 1024×1024, vật
  chiếm 85 % cạnh (`CLIPVisionEncode` cắt giữa: ảnh rộng sẽ mất đầu/đuôi), vào file tạm; file gốc không bị đụng.
- `--octree 256` (mặc định, `num_chunks` 8000, ~40 s với 30 bước) · `512` (`num_chunks` 32000, chi tiết hơn; dùng
  `--steps 50`, ~3 phút). Nên chạy 2–4 seed ở 256 để chọn rồi chạy 512 cho seed được chọn.
- Từ chối (2): cờ của workflow khác (`--prompt`, `--negative`, `--size`, `--turbo`, `--last`, `--ref`, `--guide`,
  `--seconds`, `--res`, `--keep-frames`), thiếu `--image`, `--out` không phải `.glb` hoặc đã có, octree khác 256/512,
  server thiếu node hay checkpoint; ngược lại `--octree`/`--allow-bg` với workflow khác cũng bị từ chối.
- Đầu ra: `<out>.glb` (tải về nguyên tử, không bao giờ thay file có sẵn) + sidecar `<out>.glb.json` (seed, bước, cfg,
  octree, ảnh vào: sha256, khung bao, kết quả kiểm nền; số đỉnh/tam giác của mesh, graph, giây GPU, giấy phép, lệnh
  `mesh-prep` gợi ý). Ledger: `kind image`, `model comfy:hunyuan3d`, `size 1024x1024`, `count 1`, ghi chú
  `req=<hex>; seed=<n>; steps=<n>; octree=<n>`, chi phí 0. `--review BUILD`: build kiểu `model`, mesh xong là một `step`
  có GLB (engine `comfy-hunyuan3d`).
- Mesh ra **không kín**, không vòng cạnh, phần mảnh (vây, tóc, gạc) vỡ: luôn qua `blender.py mesh-prep`. Giấy phép
  trọng số: **Tencent Hunyuan 3D 2.1 Community License – không áp dụng ở EU, Anh, Hàn Quốc** (`THIRD_PARTY.md`,
  `docs/MODELS.md`).
- Graph chưa xác nhận với `/object_info` của server thật (`"verified": false`); script thử của chủ lab chạy được với cùng
  node, cùng giá trị.

## Phôi Pixal3D (`pixal3d`, `pixal3d-mv`)

Pixal3D (TencentARC, MIT, bản int8 của Comfy-Org) là TRELLIS.2 với điều kiện **bám điểm ảnh**: đặc trưng DINOv3 (tăng phân
giải bằng NAF) được chiếu ngược vào lưới voxel qua một camera, nên mesh bám ảnh vào sát hơn TRELLIS.2. Graph = graph
`trellis2` (cấu trúc → hình → nâng phân giải → texture, decimate, làm mượt, unwrap, bake PBR) với `Pixal3DConditioning`
và trọng số Pixal3D; dùng chung hai VAE của TRELLIS.2. Chỉ node lõi (kiểm `python_module` trên `/object_info`).

```bash
python tools/comfy/comfy.py run pixal3d --image <truoc_trang>.png --seed 7 \
    --out out/<project>/characters/<c>/<c>_raw_v01.glb --ledger out/<project>/<id>/ledger.csv
python tools/comfy/comfy.py run pixal3d --image <truoc>.png --views <trai>.png,<sau>.png,<phai>.png --seed 7 \
    --out out/<project>/characters/<c>/<c>_raw_v02.glb --ledger out/<project>/<id>/ledger.csv
```

- **Một ảnh**: kiểm nền trắng, cắt, alpha từ nền trắng như `trellis2`; `ImageCropToMask` đệm ×1,1 (vật chiếm 1/1,1 khung,
  rig của model). FOV ngang của camera do MoGe-3 ước trên ảnh đã cắt (`MoGeGeometryToFOV`, cách của template chính
  thức; ghi vào sidecar) hoặc `--fov ĐỘ` (render biết ống kính: không nạp MoGe).
- **Kiểm clean plate trên ảnh nền trắng** (#193): khi ảnh đã qua kiểm nền trắng, số đo clean plate (`pixal3d`,
  `trellis2`) chỉ lấy trên điểm ảnh của **vật** (tương phản, độ sáng, clipped, độ nét; không đo haze), dòng in ra ghi
  `subject on white`, sidecar ghi `plate.scope = "subject"`. Trang trắng không còn bị báo hazy / bright / clipped. Ảnh
  gửi bằng `--allow-bg` (nền không trắng) vẫn đo cả ảnh như trước.
- **Nhiều góc** (`--views`, hoặc `run pixal3d-mv`): `--image` là mặt **trước**, `--views` là các góc **trái, sau, phải**
  theo thứ tự (ô trống hoặc `_` bỏ một góc: `--views ,sau.png`; ít nhất một), cách nhau 90°, cùng độ cao, nền trắng.
  **PNG RGBA đã tách nền** (#195; chỉ đường nhiều góc): file có kênh alpha thật (có điểm < 255) thì mask lấy từ
  alpha (≥ 128 = vật), không dùng ngưỡng 235 – sinh vật lông trắng, ảnh cắt từ bảng nền tối không còn phải ghép nền
  trắng rồi nén sáng; kiểm viền đổi thành "98 % viền 2 % phải trong suốt"; sidecar ghi `mask: "alpha"` từng góc; có thể
  trộn góc RGBA với góc nền trắng. PNG RGBA không có điểm trong suốt nào vẫn đi đường nền trắng. Đường một ảnh
  (`pixal3d` không `--views`) không đổi: alpha bị dàn lên nền trắng như trước.
  Các góc được dựng **cùng một tỉ lệ** tại chỗ (cạnh = 1,1 × kích thước vật lớn nhất của mọi góc, mỗi góc canh giữa vật
  của nó; template chính thức cắt từng góc riêng nên thân dài bị co khác nhau giữa góc trước và góc bên), ghép lên nền
  đen, 1024 px, rồi `Pixal3DMultiViewConditioning` với `--fov` (mặc định 20°: render rig gần trực giao, đa số model sinh
  nhiều góc). Góc "trái" = camera ở bên trái của vật (vật nhìn về phía camera trước).
- Tham số khác như `trellis2`: `--steps 20`, `--cfg 7.5`, `--voxel-res 1024|1536`, `--faces 200000`, `--texture-size
  1024|2048|4096`, `--allow-bg`. Không remesh, không bake AO/normal (như `trellis2`); mesh ra **không kín**: qua
  `python tools/blender/blender.py mesh-prep` trước khi điêu khắc/rig.
- Đầu ra: `<out>.glb` + `<out>.glb.json` (seed, tham số, `fov` {source, deg}, ảnh vào và các góc: sha256, khung bao, kiểm
  nền; số đỉnh/tam giác, texture, graph, giây GPU). Ledger `kind image`, `model comfy:pixal3d` hoặc `comfy:pixal3d-mv`,
  ghi chú `seed; steps; voxel; faces; texture; fov=moge|<độ>[; views=front+left+...]`, chi phí 0.
- Số đo trên máy chủ lab (RTX 5070 Ti 16 GB, 2026-12-01) và khuyến nghị: `docs/MODELS.md`.

## Bảng nhiều góc (`sheet_split.py`: `split`, `check`)

Chỉ CPU (numpy, Pillow, scipy): không gọi ComfyUI, không GPU, không ghi ledger. Nâng từ script thí nghiệm của lab
(`grid_split.py`, `row_split.py`, `sheet_check.py`, `sheet_consistency.py`; #196, #191).

```bash
python tools/comfy/sheet_split.py split <bang_2x2>.png --out <dir> --slug <slug>            # ô: trước, trái, sau, phải
python tools/comfy/sheet_split.py split <bang>.jpg --out <dir> --slug <slug> --order front,right,back,left \
    --panels "13,123,533,585;545,123,1108,585;13,647,533,1128;545,647,1108,1128" --rgba    # bảng nền tối, có khung
python tools/comfy/sheet_split.py split <hang_clay>.png --out <dir> --slug <slug> --layout 1x3 --order front,left,back \
    --scale common --mirror right=left --bg-thr 170 --shadow 9                              # hàng clay trực giao
python tools/comfy/sheet_split.py check --dir <dir> --slug <slug> --clay-dir <proxy_dir> --out <dir>/<slug>_check_v01.json
```

- `split`: dò ô theo **rãnh trống** của bảng nền trắng (`--layout HÀNGxCỘT`, mặc định `2x2`; không cắt cứng giữa bảng
  nên đuôi dài không bị xén); bảng nền tối hoặc có khung cần `--panels` (hộp trong của từng ô, theo thứ tự đọc; thiếu
  thì từ chối). `--order` = góc của từng ô theo thứ tự đọc (`_` bỏ ô). Tách nền: nền trắng theo màu (xám sáng nối với
  viền, kể cả bóng đổ mềm, và khe trắng kín giữa chân); vật **xám** (render clay) tự chuyển sang tách theo độ sáng
  (`--bg-thr N`, mặc định 228; `--shadow SD` xoá bóng đổ mềm); nền tối theo vùng tối không ngả đỏ.
- Mỗi góc ra một ảnh vuông `--size` (1536), lề ≥ `--margin` (6 %), chân cùng một dòng. `--scale height` (mặc định): mọi
  góc về **một chiều cao** (bảng AI vẽ mỗi ô một tỉ lệ); `--scale common`: một tỉ lệ chung (bảng trực giao). Không
  `--rgba`: ghép nền `#FFFFFF`, điểm trên vật có mọi kênh > `--cap` (225) bị nén về 225 (ngưỡng 235 sẽ đục lỗ);
  `--rgba`: PNG tách nền, màu giữ nguyên, dùng thẳng cho `pixal3d --views`. `--mirror right=left`: góc phải = góc trái
  lật gương. Không bao giờ ghi đè (`--version N`).
- Số đo trong `<slug>_split_v<NN>.json` để **lọc seed**: chênh chiều cao thô giữa các ô, IoU lật gương (trước/sau với
  chính nó, trước ↔ sau lật, trái ↔ phải lật và **không lật**), phía đầu của từng góc, điểm trắng trên vật, lỗ kín, lề,
  viền. `flags` nêu cái lệch (ngưỡng `SEED_LIMITS`): ô vẽ khác tỉ lệ (> 10 %), mặt trước/sau không đối xứng (< 0,60:
  đuôi quét ngang hoặc góc 3/4), ô "phải" là bản sao ô trái, hai ô ngang cùng phía đầu. `--strict`: có cờ thì mã thoát 1.
  `--part TÊN=#RRGGBB[:TOL]` đếm điểm ảnh gần một màu trong từng góc (`--part-views` = góc phải có); chỉ là phép thử
  màu: không tách được hoả châu cam khỏi lửa cam.
- `check` (#191): mỗi góc kiểm **với clay của chính góc đó** (`--clay-dir`: `<slug>_mask_<góc>_v<NN>.png`, không có thì
  `<slug>_clay_<góc>_v<NN>.png`; hoặc `--clay GÓC=FILE`): IoU bóng ≥ 0,85, chiều cao lệch ≤ 2 %, dòng chân lệch ≤ 1 %;
  thêm lề ≥ 5 %, viền 2 % trắng (hoặc trong suốt) ≥ 98 %, không lỗ trắng, không điểm ≥ 235 trên vật. Chênh chiều cao và
  IoU gương **giữa các góc** chỉ được ghi lại, không tự làm trượt: rig phối cảnh FOV 20 cho vật dài lệch 13 % ngay
  trên clay; một cặp chỉ trượt khi gương kém hơn chính cặp clay của nó quá 0,05. Không có clay: chỉ chạy các kiểm ảnh
  từng góc (có ghi chú). Mã thoát 0 đạt, 1 trượt, 2 từ chối.

## Làm kín lưới (`mesh-solid`)

```bash
python tools/comfy/comfy.py run mesh-solid --mesh <slug>_raw_v01.glb --out <slug>_solid_v01.glb --ledger L --dry-run
python tools/comfy/comfy.py run mesh-solid --mesh <slug>_raw_v01.glb --out <slug>_solid_v01.glb --remesh-res 512 --ledger L
```

- Graph (node lõi, không model, #201): `Load3D` → `Get3DComponents` → `RemeshMesh` (`sign_mode solid`, `--fill 20`,
  lưới voxel `--remesh-res 512`: 256 ≈ 100 nghìn mặt, 512 ≈ 1 triệu) → `FillHoles` (`--holes 0.03`) → `GetMeshInfo` →
  `SaveGLB`. Đúng graph thí nghiệm zhulong-geo đã chạy qua API ngày 2026-12-01 (256/512/1024: 2,0/2,0/4,0 s, 1 mảnh,
  0 cạnh hở). Bản nối vào `comfy.py` **chưa chạy trên server thật** (`"verified": false`).
- Kết quả ở 512 còn ~117 cạnh chung hơn 2 mặt (chỗ hai tấm chạm): **chưa manifold**. Thí nghiệm voxel lại trong Blender
  (`python tools/blender/blender.py mesh-prep`); `--revoxel RES` nối thêm một lượt `RemeshMesh` (`sdf`, manifold) sau
  `FillHoles` – lượt này **chưa đo trên máy lab**.
- Texture của lưới vào không còn sau remesh (đầu ra chỉ là hình học). File vào được tải lên `input/3d` của ComfyUI với
  tên riêng từng lần chạy, kèm một PNG trắng 4 px mà `Load3D` đòi. `RemeshMesh` chạy trên GPU: vẫn lấy khoá GPU.
- Đầu ra `<out>.glb` + `<out>.glb.json` (tham số, sha256 và số đỉnh/tam giác của lưới vào, số của lưới ra, dòng
  `GetMeshInfo`, graph, giây GPU, bước tiếp). Ledger `kind image`, `model comfy:mesh-solid`, ghi chú `res; fill; holes;
  drop_small[; revoxel]`, chi phí 0. Job không có seed: `--resume` chạy lại đúng lệnh đã ghi.

## Mã thoát và ledger

- **0** xong · **2** bị từ chối tại chỗ, chưa tải gì lên, chưa xếp hàng, không có dòng ledger (sửa lệnh) · **1** job đã
  vào hàng đợi rồi lỗi / bị dừng / quá giờ (xem dòng ledger), hoặc server không trả lời (`ping`, `interrupt`).
- Từ chối (2): workflow lạ; graph có lớp node ngoài danh sách cho phép (node API trả phí như `Minimax*Node` của
  `comfy_api_nodes` không bao giờ chạy được từ đây); file vào thiếu hoặc không phải ảnh; `--out` (hoặc sidecar) đã tồn
  tại (tăng `_v<NN>`); `--negative`; `--last` không có `--image` hoặc với `h3-r2v`; `--ref`/`--guide` sai workflow; số
  ref ngoài 1–9; guide nằm ngoài clip; clip dài quá 362 khung; server không có node/model; server tắt; thiếu `--ledger`.
  `--no-ledger` chỉ cho thử tay ở phiên chính, bị từ chối khi có `FILM_AGENT`.
- Ledger (bộ ghi và khoá của `tools/ark.py`): `kind video`, `model comfy:<workflow>`, `size WxH`, `seconds` thật của clip,
  `task_id` = prompt id, `usage gpu_s=<n>`, ghi chú `req=<hex>; seed=<n>`, trạng thái cuối `ok | failed | interrupted`.
  `ark.py` tính các dòng `comfy:` (và `blender:`) bằng **0** với mọi trần (`images`, `video_seconds`, `models.*`), nên
  `run` không cần `--budget`.
- Job mồ côi (tiến trình `run` chết giữa chừng): `comfy.py interrupt --prompt-id <task_id>` để dừng trên server, rồi
  `python3 tools/ark.py ledger-close --req <id> --status abandoned --ledger L` để đóng dòng.

## Chuỗi concept (`tools/concept.py`)

Khâu 3a (film-pipeline §2.2), phiên local: mỗi ảnh là một lần `comfy.py run qwen-t2i` (gen) hoặc `comfy.py run qwen-edit`
(edit), có `--keep-models` trừ lần cuối của lô (VRAM trả lại cuối lô). Một lần gọi lỗi là dừng, không thử lại.

```bash
python tools/concept.py gen DESIGN-OPTIONS.md --slug phuong-hoang --out-dir out/<project>/characters/phuong-hoang/concept     --ledger out/<project>/<id>/ledger.csv --n 2 --dry-run          # 3 hướng × 2 seed = 6 ảnh
python tools/concept.py edit out/<project>/characters/phuong-hoang/concept/phuong-hoang_a_s1001_v01.png     --instruction "remove the second horn, keep everything else exactly" --ledger out/<project>/<id>/ledger.csv
python tools/concept.py sheet out/<project>/characters/phuong-hoang/concept       # bảng ghép có nhãn, trước/sau
python3 tools/concept.py approve phuong-hoang out/<project>/characters/phuong-hoang/concept/phuong-hoang_a_s1001_v01_e01.png     --episode projects/<project>/<thư mục tập> --quote "<lời người dùng>"
```

- Tên: `<slug>_<hướng>_s<seed>_v<NN>.png` (vòng mới: `--version 2`), edit `..._e<NN>.png` (ghi trong
  `concept_edits.json` cạnh ảnh: cùng ảnh, lệnh, seed, thiết lập thì bỏ qua; `--redo` làm bản mới), bảng
  `<slug>_sheet_v<NN>.png`. Ảnh đã có thì bỏ qua (chạy lại là tiếp), không ghi đè gì.
- File hướng (DESIGN-OPTIONS.md): mỗi hướng một tiêu đề `### <id>` (`### a`, `### a – Phượng thời Lý`, `### Hướng b: …`),
  trong mục có dòng `Prompt EN: <prompt>` (hoặc nhãn một mình rồi một khối ``` ```), tuỳ chọn `Negative EN:` và
  `Edit EN:` (lệnh sửa cho `edit --options`). Đọc được cả bảng `| Hướng | Dựa trên | Prompt |` của `ICONOGRAPHY.md` §5 và
  file JSON (`{"slug", "seeds", "directions": [{"id", "prompt", "negative", "edit"}]}`). Định dạng đầy đủ:
  `python tools/concept.py --help`.
- `edit` mặc định Lightning 4, denoise 1.0, seed của ảnh gốc (`--seed` lặp lại để thử 2–3 seed). Không dùng concept
  khác làm `--ref` (model chép nguyên ảnh tham chiếu).
- `approve` ghi mục `## Concept đã duyệt` của `characters/<slug>/CHARACTER.md` (của tập nếu tập có, không thì của dự án;
  tạo mới khi chưa có) và ô Concept `duyệt <ngày> <file>` của dòng `<slug>` trong bảng `## Sinh vật của tập`
  (thiếu dòng thì thêm: Chính có, Ảnh sách chờ); không đụng dòng khác; cùng file lần hai không đổi gì; đọc lại bằng
  `check_episode.py` như `status.py --gate G2`.
- `--review <build>` chuyển cho `comfy.py` (build kiểu `concept` khi tên build có chữ concept). `--dry-run` in kế hoạch.
- Bài học SHK Q1·T3: Qwen-Image chỉ chữ hay bỏ sót chi tiết lạ (mặt người trên thú, ba chân, một sừng); cụm từ như
  "water buffalo" kéo theo hai sừng → bỏ cụm gây nhiễu khỏi prompt rồi sửa bằng `edit`; chi tiết đếm được (sừng, chân,
  mắt) dựng thẳng trong 3D, không cố sửa bằng edit.

## Chuỗi shot lai (`hybrid.py`)

`tools/comfy/hybrid.py <bước> <shot3d.json> --media out/<project>/<id> --ledger L`: `blender.py keyframes` (2–3 khung
khoá) → `comfy.py run qwen-edit` mỗi khung khoá → **dừng chờ người dùng kiểm bằng mắt** (`approve k1=k1_e01.png,k2=k2_e01.png`: đúng file đã xem) →
`comfy.py run h3-i2v` khung đầu/cuối giữa hai khung duyệt liền nhau → ffmpeg nối thành `clips/<id>_s<NN>_h3_v<NN>.mp4`.
Bước: `run` (tất cả, dừng ở bước kiểm), `keyframes`, `edit`, `approve`, `animate`, `assemble`, `status`. Khi nào dùng,
giới hạn và bảng kiểm: `.claude/skills/film-compose-shot/references/local-video.md` §9; `python tools/comfy/hybrid.py --help`.

Từ v1.7 (issue #95): `--scene <cảnh>.blend#Camera` render khung khoá từ cảnh `.blend` đã duyệt (trời, mặt trời, sương
của cảnh; `--look` bị từ chối); `--ref-mode vl|full` chuyển xuống `qwen-edit` (mặc định `vl` cho thư mục mới; thư mục cũ
giữ `full` cho tới khi ghi cờ); `--edit-prompt-k k1=F.txt` và `--edit-ref-k k1=a.png|none` là prompt và ref riêng của một
khung khoá. Bảng chọn denoise và ref: `local-video.md` §8.

## Registry model (#226, #134)

Trạng thái kiểm chứng của mọi model/công cụ, và danh sách model đã xem nhưng **không cài**, để phiên sau khỏi tra lại.
Nằm ngay trong hai lock (chỉ thêm trường, trường cũ giữ nguyên); `models --inventory` in ra; bảng đọc nhanh:
`docs/MODELS.md` mục "Registry model local".

| Trường | Ở đâu | Nghĩa |
|---|---|---|
| `status` | `sets.<bộ>`, `tools[]`, `candidates[]` của `comfy.lock.json`; `sets.<bộ>` của `geo3d.lock.json` | `verified_local` (đã chạy/đo trên máy lab) · `official_only` (chỉ có nguồn chính thức, lab chưa chạy) · `community_only` (chỉ có bản cộng đồng) · `research_only` (chỉ nghiên cứu / phi thương mại / giấy phép riêng chưa đọc) · `blocked` (không chạy được ở lab) · `null` = chưa xếp |
| `decision` | như trên | `default` · `fallback` · `keep` · `planned` (dự kiến thử, chưa tải) · `watch` (theo dõi) · `rejected` (đã loại) · `removed` (đã xoá khỏi máy) |
| `commercial` | như trên | `yes` · `no` · `conditional` · `unknown`. Chỉ ghi `yes` khi giấy phép đã được đọc |
| `verified` | như trên | ngày `YYYY-MM-DD` lab chạy/đo hoặc đọc giấy phép; `null` = lời của nguồn ngoài, **lab chưa kiểm** |
| `license_code`, `license_weights` | như trên | một dòng mỗi cái (mã và trọng số hay khác giấy phép); `null` = chưa đọc |
| `sources` | như trên | URL https (repo chính thức, model card): đầu mối để kiểm lại |
| `evidence` | như trên | bằng chứng của lab: báo cáo, issue, `docs/MODELS.md` |
| `reason` | như trên | lý do; **bắt buộc** khi `status` là `blocked` hoặc `decision` là `rejected` / `removed` |

- `candidates` (chỉ `comfy.lock.json`): `{name, title, role, installed: false, …}`. Không có `folder`, `file`, `hf`, `url`,
  `size`, `sha256` (lock từ chối nếu có), nên `models --fetch <tên>` **không thể** tải một ứng viên (mã 2, không liên lạc
  mạng). Muốn cài: đăng ký một bộ trong `models` + `sets` sau khi chủ lab duyệt, rồi `--fetch` in kế hoạch như mọi bộ.
- SAM 3.1 và Marigold IID (#134) nằm ở `candidates` (`decision: planned`): tên file, cỡ, đường dẫn Hugging Face chưa
  được kiểm nên chưa có bộ lock; đăng ký bộ khi tới lượt thí nghiệm.
- Lock sai trường (trạng thái lạ, ngày sai, `blocked` không có `reason`, ứng viên trùng tên một bộ) → mọi lệnh đọc lock
  từ chối (mã 2). `geo3d.lock.json` sai chỉ cảnh báo trong `--inventory` (phần ComfyUI vẫn in).

## Biến môi trường

`FILM_COMFY_URL` (mặc định `http://127.0.0.1:8188`) · `FILM_COMFY_HOME` · `FILM_COMFY_MODELS` · `FILM_COMFY_PYTHON`
(python cho `start`) · `FILM_COMFY_MODEL_PATHS` (yaml extra_model_paths cho `start`; mặc định yaml instance mới nhất trong
`%APPDATA%\Comfy Desktop\instance-model-paths\`) · `FILM_LEDGER` · `FILM_AGENT` · `FILM_HF_URL` (chỉ `models --fetch`:
gốc Hugging Face, mặc định `https://huggingface.co`; test trỏ vào server giả) · `FILM_LAB_TOOLS` (thư mục công cụ CLI
của lab, mặc định `lab-tools` cạnh thư mục model dùng chung: `%LOCALAPPDATA%\Comfy-Desktop\ComfyUI-Shared\lab-tools`;
khoá `tools` của `comfy.lock.json` ghi tên, phiên bản, URL, sha256, giấy phép, `exe`; `models --inventory` liệt kê,
`comfy.py` không bao giờ tải công cụ). Không cần và không đọc khoá nào; comfy.py
chỉ liên lạc `FILM_COMFY_URL` (trừ `install --portable` và `models --fetch --yes`), không qua proxy.

## Kiểm thử

`tests/test_concept.py` và `tests/test_hybrid.py` thay mọi lệnh con (`comfy.py`, `blender.py`, ffmpeg) bằng bản giả và
kiểm danh sách tham số, kế hoạch `--dry-run`, cổng duyệt, chạy tiếp/không ghi đè, bảng ghép, `approve` đọc lại bằng
`check_episode.py`; có ffmpeg thì ghép thật hai clip nhỏ. `tests/test_comfy.py` (và `tests/test_comfy_mesh.py` cho `hunyuan3d`) dựng một server ComfyUI giả (thư viện chuẩn, trong thread, có websocket `/ws` gửi tiến độ sampler) và kiểm mọi đường từ chối, lưới
khung/kích thước, cắt ảnh, dry-run, đường thành công (file + sidecar + ledger, không tốn trần), lỗi thực thi, quá giờ →
`interrupted`, `models --verify`, `install --dry-run`, `start`; `tests/test_comfy_ark.py` kiểm luật chi phí 0 và khoá
ledger khi không có `fcntl` (Windows); `tests/test_comfy_edit.py` kiểm `qwen-edit` (allow list, nối graph theo
image/ref/lightning/denoise/size, từ chối `--negative` ở cfg 1, không ghi đè, ledger, module node trên server);
`tests/test_comfy_pixal3d.py` kiểm `pixal3d`/`pixal3d-mv` (graph, MoGe ↔ `--fov`, `--views`, khung cùng tỉ lệ, góc RGBA,
sidecar, ledger) và schema khoá `tools`; `tests/test_comfy_sheet.py` kiểm `sheet_split.py` trên bảng dựng bằng code
(ô, mask, cờ lọc seed, `check` theo clay); `tests/test_comfy_meshsolid.py` kiểm `mesh-solid` (graph đúng bản đã chạy,
node lõi, tải lên, sidecar, ledger, `--resume`); `tests/test_comfy_models.py` kiểm `--inventory`/`--suggest-clean` và `--fetch` với một server Hugging Face giả (kế hoạch
không liên lạc gì, tải tiếp `Range`, sai hash, không ghi đè, tên có `\r`). Không cần GPU, chạy được trong WSL. Graph thật chỉ được xác nhận khi chạy với
`/object_info` của server thật (`"verified": false` trong meta cho tới lúc đó).
