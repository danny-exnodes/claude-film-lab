# Model BytePlus Ark – đối chiếu và lựa chọn

Kiểm tra ngày 2026-11-10 trên tài khoản Ark của Film Lab. Model trong Console phải ở trạng thái **Activated**.

## Model đã kích hoạt

| Tên trên Console | ID trong API | Dùng cho | Đo được (qua proxy cloud) |
|---|---|---|---|
| Dola-Seedream-5.0-lite | `seedream-5-0-lite-260128` | **Ảnh mặc định** (`tools/ark.py image`), chỉ khi **không** `--ref` | 2K: ~25–26 s ✅ · 2K + `--ref`: 502 ở 31 s ❌ · 4K: bị cắt ở 30 s ❌ |
| Dola-Seedream-5.0-flash | `dola-seedream-5-0-flash-260915` | **Lớp tranh sản xuất** (`--fast`), nhất là có `--ref` | 1024²: ~11 s ✅ · 2K/2560x1440 + `--ref`: ~75 ảnh, 0 lần 502 ✅ |
| Dola-Seedream-5.0-pro | `dola-seedream-5-0-pro-260628` | Ảnh chất lượng cao – **chỉ qua Lambda** (`ark.py lambda-job`, `lambda/README.md`) | 1024² và 2K: luôn > 30 s → 502 ❌ · qua Lambda 2K: **77,3 s** ✅ (2026-11-10, 1 ảnh, trả 1664×2496: `2K` không cố định tỉ lệ, luôn truyền `WxH`) · 4K: chưa đo |
| ByteDance-Seedream-4.5 | `seedream-4-5-251128` | Ảnh dự phòng | 2K ✅ |
| ByteDance-Seedream-4.0 | `seedream-4-0-250828`, `seedream-4-0-20260415` | Ảnh dự phòng | 1024²: 7–9 s ✅ |
| Dreamina-Seedance-2.5 | `dreamina-seedance-2-5-260628` | **Video mặc định** | 5 s 720p: ~2,5 phút ✅ (task bất đồng bộ); `ark.py video` mặc định `--resolution 720p` (1080p chưa đo) |

## Lưu ý
- `seedream-5-0-lite-260128` hoạt động nhưng **không xuất hiện** trong `GET /models`.
- `seedream-5-0-260128` và `dreamina-seedance-2-0-*` (mặc định cũ của ark.py) **không có** trong danh sách kích hoạt được
  → lỗi `ModelNotOpen`.
- Không có model LLM/VLM nào được kích hoạt (deepseek, glm, seed-2-x đều `ModelNotOpen`).
- Seedream trả ảnh JPEG; `ark.py` tự chuyển sang PNG khi tên file đuôi `.png`.
- Seedance 2.5 tự thêm âm thanh; `--no-audio` gửi `generate_audio=false` (đã xác minh).
- **Seedance 2.5 image-to-video từ chối `ratio`** (HTTP 400 khi có ảnh khung đầu; ảnh quyết định tỉ lệ, đã xác minh
  khi sản xuất q01t01). Từ nay `ark.py video --image` **không gửi** `ratio`; truyền `--ratio` cùng `--image` chỉ in
  cảnh báo và gửi đúng giá trị đó (API có thể trả 400). Muốn clip 16:9 thì tự làm khung đầu 16:9 (vd. 1280x720,
  `tools/compose/keyframe.py` ra 1920x1080); ảnh vuông cho clip vuông (720p → 960×960). Không có `--image` → `ratio=16:9`.
- Seedance 2.5 `duration`: API nhận **4–30 s** (API kiểm tham số, xác minh 2026-11-10); clip dài hơn 5–8 s chưa thử thực tế.
- Seedream có `--ref` chậm hơn: `seedream-5-0-lite` ở 2K **kèm `--ref`** vượt mốc cắt 30 s của proxy (502 ở 31 s, có thể
  vẫn tính phí); `dola-seedream-5-0-flash` ở 2K/2560x1440 kèm `--ref` chạy ~75 ảnh không một lần 502.
  → **Lớp tranh sản xuất dùng flash (`--fast`)**; lite chỉ dùng khi không có `--ref`.
- Link video (`*.tos-ap-southeast-1.volces.com`) có hạn dùng → tải về ngay (ark.py đã làm).
- `ark.py image-batch` gửi N request `image` đồng bộ thông thường (tối đa 4 cùng lúc), **giá từng ảnh như cũ**: nó giảm
  chi phí nhờ không tạo lại ảnh đã có và chặn cả lô trước khi vượt trần, không nhờ giá lô. **Chưa xác minh** (issue #28,
  cần request trả tiền để thử, nên chưa làm): Batch API bất đồng bộ của Ark (giá lô) và chế độ tạo chuỗi ảnh
  (sequential / group image generation) của Seedream. Giới hạn tốc độ (HTTP 429) khi chạy 3–4 request song song cũng
  chưa đo; gặp 429 thì chạy lại với `--parallel 1`.

## Kiểm tra miễn phí
- Video: gửi tham số sai (vd. `resolution: "9999p"`) → `InvalidParameter` = đã kích hoạt, `ModelNotOpen` = chưa.
- Ảnh: **không kiểm miễn phí được** – API ảnh kiểm tham số trước khi kiểm kích hoạt; muốn chắc phải gen 1 ảnh nhỏ.

## Model local (máy chủ lab, ComfyUI) – miễn phí, chỉ phiên local

Chạy bằng `tools/comfy/comfy.py` trên Comfy Desktop của chủ lab (RTX 5070 Ti 16 GB); model đã có sẵn trên máy; tải
thêm chỉ bằng `python tools/comfy/comfy.py models --fetch <bộ>` **sau khi chủ lab đồng ý** (không `--yes` thì chỉ in kế
hoạch). Kiểm kê, ổ trống, gợi ý dọn: `models --inventory --suggest-clean` (chỉ đọc). Dòng ledger `comfy:<workflow>` không
tính vào trần nào. Cách dùng:
`.claude/skills/film-compose-shot/references/local-video.md`.

| Model | File (bản đóng gói Comfy-Org/MiniMax-H3) | Workflow | Dùng cho | Đo được |
|---|---|---|---|---|
| MiniMax H3 – image/first-last-frame to video | `minimax_h3_fl2va_pruned_int8_convrot` | `h3-i2v` | clip từ khung đầu, tuỳ chọn khung cuối (nối hai khung Blender) | 20 bước ~34 s mỗi bước ở 1344×768: ≈ 12 phút cho clip 5 s (đo 2026-11-25: 713 s); nháp 864×480 ≈ 4 phút |
| MiniMax H3 – reference to video | `minimax_h3_ref2va_pruned_int8_convrot` | `h3-r2v` | tối đa 9 ảnh tham chiếu + mốc "Add Guide" | chưa đo |
| Bộ mã hoá chữ | `qwen3vl_32b_minimax_h3_nvfp4_awq` | cả hai | | |
| VAE hình / âm thanh | `minimax_h3_video_vae_int8_convrot`, `minimax_h3_audio_vae_fp32` | cả hai | clip có âm thanh tự sinh | |
| LoRA Turbo | `minimax_h3_fl2v_turbo_8step_v1.0`, `minimax_h3_ref2v_turbo_4step_v0.1` | nháp | **chỉ bản nháp**, không cho bản dùng hay mặt nhân vật | |
| Qwen-Image 2512 – text to image | `qwen_image_2512_fp8_e4m3fn` + bộ mã hoá `qwen_2.5_vl_7b_fp8_scaled` + VAE `qwen_image_vae` | `qwen-t2i` | ảnh concept (sinh vật, đạo cụ, bối cảnh) để người dùng chọn trước khi dựng 3D; ledger `comfy:qwen-image`, kind `image` | 30 bước ở 1664×928 ≈ **135 s** mỗi ảnh (chủ lab đo, model đã nạp); lần đầu của phiên thêm thời gian nạp model |
| LoRA Turbo Qwen | `Wuli-Qwen-Image-2512-Turbo-LoRA-2steps-V1.0-bf16` | `qwen-t2i --turbo` | 2 bước, cfg 1: **chỉ nháp**, không phải ảnh người dùng duyệt | ước lượng ~25 s |
| Qwen-Image-Edit 2511 – sửa ảnh | `qwen_image_edit_2511_fp8mixed` (+ bộ mã hoá, VAE của Qwen-Image) | `qwen-edit` | vẽ lại bề mặt/mặt/chất liệu của **ảnh tĩnh và khung khoá** (render Blender, khung đầu/cuối của clip H3); ledger `comfy:qwen-edit`, kind `image` | 1 MP, 40 bước cfg 4: **240–250 s** (chủ lab đo 2026-11-26) |
| LoRA Lightning Qwen-Edit | `Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16`, `…-8steps-…` (lightx2v) | `qwen-edit --lightning 4\|8` | 4/8 bước, cfg 1: dùng được cho bản duyệt (4 thường đủ) | 4 bước **17–22 s**, 8 bước 27–34 s |
| Hunyuan3D 2.1 – image to 3D | `hunyuan_3d_v2.1` (`checkpoints/`, bản đóng gói Comfy-Org, 7,4 GB) | `hunyuan3d` | **phôi** điêu khắc (mesh không màu) của sinh vật từ concept đã duyệt, nền trắng, toàn thân; ledger `comfy:hunyuan3d`, kind `image` | octree 256 + 30 bước ≈ **40 s** mỗi mesh (đỉnh VRAM cả card ~8,8 GB); octree 512 + 50 bước ≈ **3 phút** (~9,8 GB); chủ lab đo 2026-11-26 |
| TRELLIS.2 – image to 3D (PBR) | `trellis_2_int8_convrot` + 2 VAE `trellis_2_{shape,texture}_vae_bf16` + `dino_v3_vit_l` (8,5 GB) | `trellis2` | kit bối cảnh (mái, lá, phần mỏng), GLB có texture PBR; ledger `comfy:trellis2` | 79–122 s GPU (lần đầu có nạp model), đỉnh VRAM cả card 12,8–13,8 GiB (ComfyUI chiếm phần trống); đo 2026-12-01 |
| Pixal3D – image(s) to 3D (PBR) | `pixal3d_int8_convrot` (1 ảnh) / `pixal3d_multiview_int8_convrot` (2–4 góc) + `dino_v3_L_naf_fp32` + 2 VAE của TRELLIS.2 (+ MoGe-3 cho FOV) | `pixal3d`, `pixal3d --views` (`pixal3d-mv`) | **phôi sinh vật** bám concept (bám điểm ảnh); ledger `comfy:pixal3d`, `comfy:pixal3d-mv` | 1 ảnh 48–83 s GPU, 2–4 góc 61–69 s; đỉnh VRAM cả card 13,3–15,1 GiB, không OOM; đo 2026-12-01 (`out/_v2-lab/b1/pixal3d/REPORT.md`) |

- H3: 24 hình/s, số khung theo lưới `17k + 5`, bản dùng 1344×768 (7:4), nháp 864×480 (≈ 1 phút cho 5 s, ước lượng);
  không negative prompt (cfg 1); prompt tiếng Anh theo trường.
- Qwen-Image (`qwen-t2i`): KSampler euler/simple, 30 bước, cfg 2.5, shift 3.1 (ModelSamplingAuraFlow); `--size` bội số 16,
  khung đã huấn luyện 1328×1328, 1664×928, 928×1664, 1472×1104, 1104×1472, 1584×1056, 1056×1584; có `--negative`.
  `python tools/comfy/comfy.py run qwen-t2i --prompt "..." --size 1664x928 --seed N --out <concepts>/<id>_v<NN>.png --ledger L`.
- Chuỗi dùng các model này (chỉ gọi `comfy.py`/`blender.py`, không model riêng): `tools/concept.py` (concept sinh vật
  khâu 3a: Qwen-Image → Qwen-Image-Edit → bảng ghép → duyệt; `tools/comfy/README.md` mục "Chuỗi concept") và
  `tools/comfy/hybrid.py` (shot lai: khung khoá Blender → Qwen-Image-Edit → kiểm bằng mắt → H3 nối khung →
  ghép; `.claude/skills/film-compose-shot/references/local-video.md` §9). Bài học: Qwen-Image chỉ chữ hay bỏ chi tiết lạ,
  cụm từ gây nhiễu kéo theo giải phẫu riêng ("water buffalo" → hai sừng); số sừng/chân/mắt sửa trong 3D, không bằng edit.
- Qwen-Edit (`qwen-edit`): `--image` ảnh 1 (ảnh được sửa), `--ref` tối đa 2 ảnh ("Picture 2/3"), cỡ ra = cỡ ảnh vào
  (`--size` đổi; khác tỉ lệ hơn 2 lần phải chọn `--fit pad` – đệm nền trắng – hoặc `--fit crop`, #197), `--denoise` mặc định 1.0. **Không** đổi được số lượng (thêm/dời chân, sừng: có khi mọc thêm); denoise
  1.0 mỗi khung một con khác, 0.75 giữ dáng nhưng chỉ đổi màu → chỉ cho ảnh đơn và khung khoá; ảnh concept làm `--ref`
  thì model chép nguyên concept, bỏ ảnh 1; `--negative` vô tác dụng ở cfg 1 (`comfy.py` từ chối).
  `python tools/comfy/comfy.py run qwen-edit --image <in>.png --prompt "..." --lightning 4 --out <dir>/<id>_v<NN>.png --ledger L`.
- Hunyuan3D 2.1 (`hunyuan3d`): `ImageOnlyCheckpointLoader` → `ModelSamplingAuraFlow` (shift 1.0) → `KSampler` (euler/normal,
  cfg 5); `CLIPVisionEncode` (cắt giữa) → `Hunyuan3Dv2Conditioning`; `EmptyLatentHunyuan3Dv2` (4096) →
  `VAEDecodeHunyuan3D` (octree 256/512) → `VoxelToMesh` (surface net, 0,6) → `SaveGLB`. Mesh 137k–1M tam giác, **không
  kín** (hàng chục nghìn cạnh non-manifold, vài trăm cạnh hở), không vòng cạnh: luôn qua
  `python tools/blender/blender.py mesh-prep` trước khi điêu khắc/rig. Phần mảnh (vây, tóc, gạc) vỡ. Độ trùng bóng với
  concept (IoU) 0,85–0,99.
  **Giấy phép: Tencent Hunyuan 3D 2.1 Community License – không áp dụng ở EU, Anh, Hàn Quốc**; thương mại có điều kiện
  (ngưỡng người dùng hằng tháng, ghi nguồn): ghi vào `ASSETS.md` mọi model dựng từ mesh này, đọc bản giấy phép đi kèm
  model trước khi phát hành. Cách dùng: `.claude/skills/film-compose-shot/references/blender-method.md` §8.
- Pixal3D (`pixal3d`, TencentARC, MIT; bản int8 Comfy-Org): TRELLIS.2 với điều kiện bám điểm ảnh (đặc trưng DINOv3 + NAF
  chiếu ngược vào voxel qua camera). Một ảnh: FOV camera do MoGe-3 ước (hoặc `--fov`); mesh giữ **đúng tư thế và phối
  cảnh của ảnh** (TRELLIS.2 xoay vật về tư thế chuẩn của nó). Nhiều góc (`--views TRÁI,SAU,PHẢI`, cùng độ cao, cách 90°; nền trắng
  hoặc PNG RGBA đã tách nền – mask lấy từ alpha, #195; cắt bảng nhiều góc: `python tools/comfy/sheet_split.py split`):
  các góc dựng cùng tỉ lệ tại chỗ, `--fov` mặc định 20°. Thử 2026-12-01 trên giot (có lưới gốc) và hai sinh vật Qwen:
  sai số Chamfer giot (% đường chéo khung bao) TRELLIS.2 0,79 · Pixal3D 1 ảnh 0,47 · Pixal3D 4 góc **0,25**; IoU bóng
  phối cảnh của qilin: TRELLIS.2 0,75 (sau khi xoay tìm góc) · Pixal3D 0,91 (không xoay); 2 góc (trước + bên) đã bằng 4
  góc. Giới hạn: phần màng mỏng lớn (cánh dơi của wyrm) có seed ra **rỗ** (màng như ren, thân thủng lỗ chỗ) mà IoU bóng
  không bắt được; TRELLIS.2 liền mặt hơn ở vật đó → chạy ≥ 2 seed, giữ TRELLIS.2 làm dự phòng. Mesh vẫn **không kín** như
  TRELLIS.2 (qua `blender.py mesh-prep`). Khuyến nghị và giới hạn: `out/_v2-lab/b1/pixal3d/REPORT.md`; cách chạy:
  `tools/comfy/README.md` mục "Phôi Pixal3D". Trang HF gốc chặn tải từ EU (giấy phép MIT không giới hạn vùng);
  `dino_v3_L_naf_fp32`: giấy phép DINOv3 của Meta + NAF Apache-2.0.
- **Giấy phép:** Hunyuan3D 2.1: *Tencent Hunyuan 3D 2.1 Community License*, **không áp dụng ở EU, Anh, Hàn Quốc**, dùng
  thương mại có điều kiện, ghi nguồn (`comfy.lock.json` → `sets`). Qwen-Image-Edit 2511 và LoRA Lightning: Apache-2.0
  theo model card (chưa xác minh trong repo). Các model khác: open weights; điều khoản chưa được xác minh trong repo →
  **đọc model card trước khi dùng thương mại** (kênh có kiếm tiền) và ghi kết quả vào đây.
- Bản cài ComfyUI có node API **trả tiền** của MiniMax (`comfy_api_nodes/`): không dùng; `comfy.py` chỉ cho node trong
  danh sách cho phép, server chạy `--offline`.
- Có trên máy, **chưa nối** vào lab (không workflow, không công cụ): SeedVR2 3B (phóng video). LTX-2.3, Wan Animate 2,
  Z-Image Turbo đã xoá khỏi máy chủ lab (2026-11-26, chủ lab duyệt bảng kiểm kê, #75). Wan 2.2 và LTX-2.5 không dùng. TRELLIS.2
  (`trellis2`, 8,5 GB, cài 2026-11-27) và Pixal3D (`pixal3d`, `pixal3d-mv`, 12,4 GB, cài 2026-12-01) đã nối vào lab.
- Mọi job GPU local (Blender, ComfyUI) đi qua khoá GPU chung của lab `tools/gpu_run.py` (`out/_gpu/gpu.lock` của bản
  checkout chính, một khoá cho mọi worktree): `blender.py` và `comfy.py run` tự lấy khoá; lệnh GPU khác chạy qua
  `python tools/gpu_run.py --label <việc> -- <lệnh>`.

## Model 3D ngoài ComfyUI (`tools/geo3d/`, #98)

Ba model chủ lab duyệt tải 2026-11-27 để thử; không có node trong ComfyUI core nên chạy bằng `tools/geo3d/geo3d.py`, mỗi
model một venv và một checkout riêng, trọng số theo `tools/geo3d/geo3d.lock.json`. Mọi lần chạy GPU qua khoá
`tools/gpu_run.py` và `tools/cuda_check.py` (từ chối env có extension CUDA không hợp GPU, #102); ledger `local:*`, 0 đ.
**Chưa model nào trong ba model có kết quả dùng được trên máy chủ lab** – bảng ghi đúng trạng thái đó:

| Model | Lệnh | Việc | Dung lượng / VRAM | Giấy phép | Trạng thái trên máy chủ lab (RTX 5070 Ti, sm_120) |
|---|---|---|---|---|---|
| Hunyuan3D-Part: P3-SAM | `geo3d.py parts segment <mesh>.glb` | tách bộ phận (cánh, chân, đuôi, mào) trên phôi liền khối | 0,45 GB | Tencent Hunyuan 3D Community (không áp dụng EU, Anh, Hàn Quốc) | **Không an toàn**: 2 BSOD ngày 2026-11-27 (spconv-cu126 không có kernel `sm_120`, DLL CUDA 12 cạnh torch cu130). `cuda_check` chặn venv đó; chỉ `--device cpu` (chưa đo thời gian). Thay bằng `blender.py mesh-regions` |
| Hunyuan3D-Part: X-Part | `geo3d.py parts complete <mesh>.glb --aabb …` | dựng lại phần bị che của từng bộ phận | ~9 GB | như trên | chưa chạy |
| UniRig (VAST-AI) | `geo3d.py rig auto <mesh>.glb [--skin]` | khung xương (+ skin) gợi ý cho chim, thú, sinh vật thần thoại → `bones.json` cho `blender.py auto-rig --landmarks-from` | ~5,8 GB, GPU ≥ 8 GB (theo model card) | MIT | 2026-11-27: ra skeleton trên phôi đã bỏ đế, chưa skin. Bước skeleton không dùng spconv (skin thì có); venv cũ có spconv-cu126 bị chặn, wrapper viết lại 2026-12-01 **chưa chạy lại** |
| Hunyuan3D-Omni | `geo3d.py omni gen --image … (--skeleton \| --bbox \| --points)` | phôi theo khung xương / hộp bao / điểm (ép cánh xoè đúng dáng) | ~13,5 GB, ~10 GB VRAM (theo model card) + DINOv2-large (Apache-2.0) | Tencent Hunyuan 3D Community | chưa chạy; venv chưa dựng (cần `open3d`, `pymeshlab`: hỏi chủ lab trước khi cài) |

So với model trong ComfyUI (bảng trên): phần mỏng và cánh xoè đã có TRELLIS.2 (thuần torch, 15–53 s mỗi con, 12 job trên
sm_120 không sự cố driver), phôi bám concept có Pixal3D, tách vùng và rig có `blender.py mesh-regions` / `auto-rig` (CPU).
Vì vậy ba model này là **dự phòng**, không nằm trên đường chính của quy trình "phôi là chính"
(`.claude/skills/film-compose-shot/references/blender-method.md` §8). Điều kiện để thử tiếp: spconv có build CUDA ≥ 12.8
(hoặc shim thuần torch), `geo3d.py <job> … --smoke-only --watched` do chủ lab chạy lần đầu (`docs/RUNBOOK.md` mục "Máy
BSOD khi chạy model mới"). Lỗi phụ đã xử lý trong wrapper: `auto_mask.py` in chữ Trung làm hỏng stdout cp1252
(`PYTHONIOENCODING=utf-8`).

## Registry model local: trạng thái kiểm chứng và model đã loại (#226, #134)

Nguồn chuẩn là hai lock: `tools/comfy/comfy.lock.json` (`sets`, `tools`, `candidates`) và `tools/geo3d/geo3d.lock.json`
(`sets`); bảng dưới chép từ đó (2026-12-02). In lại bất cứ lúc nào: `python tools/comfy/comfy.py models --inventory`
(chỉ đọc). Nghĩa của từng trường: `tools/comfy/README.md` mục "Registry model".

- `status`: `verified_local` đã chạy/đo trên máy lab · `official_only` chỉ có nguồn chính thức, lab chưa chạy ·
  `community_only` · `research_only` chỉ nghiên cứu / phi thương mại / giấy phép riêng chưa đọc · `blocked` không chạy
  được ở lab · "chưa xếp" = `null`.
- `verified` = ngày lab chạy/đo hoặc đọc giấy phép. **"chưa kiểm" = lời của nguồn ngoài** (nghiên cứu ngoài
  ngày 2026-12-02 về hệ model local cho V2, chưa kiểm chứng: `docs/superpowers/research/2026-12-02-v2-local-model-research.md`; hoặc issue): coi là đầu
  mối, kiểm lại repo, model card và giấy phép của đúng revision trước khi dựa vào.
- `commercial`: chỉ ghi `yes` khi giấy phép đã được đọc; `unknown` = **đọc model card trước khi dùng thương mại**.
- Ứng viên (`candidates`) không có file hay nguồn tải trong lock: `models --fetch <tên>` từ chối, không tải gì. SAM 3.1
  và Marigold IID là ứng viên `planned`: **chưa cài, chưa tải**; bộ lock chỉ đăng ký khi tới lượt thí nghiệm và chủ lab
  duyệt kế hoạch tải.

Bộ model của ComfyUI (`comfy.lock.json` → `sets`):

| Tên | status | decision | commercial | verified | Lý do / bằng chứng |
|---|---|---|---|---|---|
| `geometry` | verified_local | keep | unknown | 2026-11-27 | cài và chạy thử trên máy lab 2026-11-27 (note của bộ) |
| `hunyuan3d-2.1` | verified_local | fallback | conditional | 2026-11-26 | docs/MODELS.md: octree 256 + 30 bước ~40 s, đỉnh VRAM ~8,8 GB (chủ lab đo 2026-11-26) |
| `minimax-h3` | verified_local | keep | unknown | 2026-11-25 | docs/MODELS.md: 1344x768 124 khung 20 bước 713 s (đo 2026-11-25) |
| `pixal3d` | verified_local | default | conditional | 2026-12-01 | out/_v2-lab/b1/pixal3d/REPORT.md (2026-12-01): Chamfer thấp hơn TRELLIS.2 40 % (1 ảnh), nhanh ~1,5 lần |
| `pixal3d-mv` | verified_local | default | conditional | 2026-12-01 | out/_v2-lab/b1/pixal3d/REPORT.md (2026-12-01): Chamfer thấp hơn TRELLIS.2 68 % (từ 2 góc), 2 góc đã bằng 4 góc |
| `qwen-edit-loras` | verified_local | keep | unknown | chưa kiểm | thử P2 Phượng hoàng: LoRA Multiple Angles không xoay được góc nhìn con chim (note của bộ); không ghi ngày |
| `qwen-image` | verified_local | keep | unknown | chưa kiểm | docs/MODELS.md: 30 bước 1664x928 ~135 s mỗi ảnh (chủ lab đo, không ghi ngày) |
| `qwen-image-edit-2511` | verified_local | keep | unknown | 2026-11-26 | docs/MODELS.md: 1 MP 40 bước 240-250 s, Lightning 4 bước 17-22 s (chủ lab đo 2026-11-26) |
| `trellis2` | verified_local | fallback | conditional | 2026-12-01 | out/_v2-lab/b1/pixal3d/REPORT.md (2026-12-01): 79-122 s GPU, đỉnh VRAM 12,8-13,8 GiB; dự phòng cho màng mỏng lớn |

Công cụ CLI (`comfy.lock.json` → `tools`):

| Tên | status | decision | commercial | verified | Lý do / bằng chứng |
|---|---|---|---|---|---|
| `instant-meshes` | verified_local | fallback | yes | 2026-12-01 | V2-B1 R01 (#202): cài và chạy trên máy lab 2026-12-01 |
| `quadwild-bimdf` | verified_local | rejected | conditional | 2026-12-01 | bị loại cho vòng cạnh mặt (mắt/miệng): kết quả tệ hơn (#211); GPL-3.0, chỉ chạy như chương trình riêng |
| `autoremesher` | verified_local | default | yes | 2026-12-01 | V2-B1 R01 (#202): thắng bài retopo thích nghi trên máy lab 2026-12-01 |
| `ftetwild` | official_only | planned | unknown | chưa kiểm | chưa chọn bản, chưa tải, chưa chạy |

Model 3D ngoài ComfyUI (`geo3d.lock.json` → `sets`):

| Tên | status | decision | commercial | verified | Lý do / bằng chứng |
|---|---|---|---|---|---|
| `dinov2-large` | official_only | planned | unknown | chưa kiểm | chỉ Hunyuan3D-Omni đọc; chưa chạy |
| `hunyuan3d-omni` | official_only | planned | conditional | chưa kiểm | trọng số có trên máy (cỡ đọc 2026-11-30); chưa chạy, venv omni chưa dựng |
| `hunyuan3d-part` | blocked | rejected | conditional | 2026-11-27 | cần spconv: spconv-cu126 không có kernel sm_120 cho RTX 5070 Ti, đã gây 2 BSOD với P3-SAM ngày 2026-11-27 (#102); bị chặn tới khi tools/cuda_check.py đạt cho venv này (#152) |
| `unirig` | blocked | watch | unknown | 2026-12-01 | cần spconv: spconv-cu126 không có kernel sm_120 cho RTX 5070 Ti, đã gây 2 BSOD với P3-SAM ngày 2026-11-27 (#102); bị chặn tới khi tools/cuda_check.py đạt cho venv này (#152) |

Ứng viên không cài (`comfy.lock.json` → `candidates`): đã loại, theo dõi, dự kiến thử, đã xoá.

| Tên | Model | status | decision | commercial | verified | Lý do |
|---|---|---|---|---|---|---|
| `sam-3.1` | SAM 3 / 3.1 (Meta; bản Comfy-Org sam3.1_multiplex_fp16, ~1,75 GB theo #114) | research_only | planned | unknown | chưa kiểm | SAM License riêng: đọc trước khi dùng (#114); chưa tải, chưa cài, chưa chạy |
| `marigold-iid` | Marigold IID Appearance v1-1 (prs-eth) | official_only | planned | unknown | chưa kiểm | chưa tải, chưa cài, chưa chạy; ~5 GB chưa xác minh |
| `hunyuan3d-2.1-paint` | Hunyuan3D 2.1 Paint (Tencent) | blocked | rejected | conditional | chưa kiểm | công bố cần ~21 GB VRAM cho Paint (card lab 16 GB); Tencent Hunyuan Community License |
| `sampart3d` | SAMPart3D (Pointcept) | blocked | rejected | unknown | chưa kiểm | cần spconv: không có kernel sm_120 cho RTX 5070 Ti; spconv-cu126 đã gây 2 BSOD với P3-SAM ngày 2026-11-27 (#102, #152); bị chặn tới khi tools/cuda_check.py đạt |
| `partfield` | PartField (nv-tlabs) | research_only | rejected | no | chưa kiểm | giấy phép phi thương mại theo nghiên cứu ngoài: kiểm lại trước khi cân nhắc |
| `hy-motion-1.0` | HY-Motion 1.0 (Tencent) | research_only | rejected | unknown | chưa kiểm | chỉ cho chuyển động người, công bố cần 24 GB VRAM; không dùng cho sinh vật |
| `kirin` | Kirin (chuyển động bốn chân) | research_only | watch | unknown | chưa kiểm | chỉ theo dõi cho Chúc Long hướng d (bốn chân); giấy phép và VRAM chưa kiểm |
| `tripo-commercial` | Tripo thương mại (H3.1, Texture V3.5, P2.0, Rigging V3) | blocked | rejected | no | chưa kiểm | không có trọng số local công khai (dịch vụ trả tiền): không đưa vào lab |
| `rife` | RIFE (nội suy khung) | chưa xếp | watch | unknown | chưa kiểm | chưa xếp: link Soooda/RIFE trong nghiên cứu ngoài không phải repo gốc (có vẻ là hzwer/ECCV2022-RIFE): kiểm nguồn và giấy phép trước |
| `safe-hair` | SAFE-Hair | blocked | rejected | unknown | 2026-12-02 | chưa công bố code; sợi gắn nang tóc trên đầu người mẫu: không dùng được cho rồng |
| `im2haircut` | Im2Haircut | research_only | rejected | no | 2026-12-02 | CC BY-NC-SA (phi thương mại); gắn đầu người FLAME: không dùng được cho rồng |
| `neural-haircut` | Neural Haircut | research_only | rejected | no | 2026-12-02 | chỉ cho nghiên cứu; sợi trên đầu FLAME: không dùng được cho rồng |
| `difflocks` | DiffLocks | research_only | rejected | no | 2026-12-02 | giấy phép phi thương mại (NC scientific); gắn SMPL-X; NATTEN không chạy trên Windows |
| `gaussian-haircut` | Gaussian Haircut | research_only | rejected | no | 2026-12-02 | CC BY-NC-SA (phi thương mại); đầu người: không dùng được cho rồng |
| `pc-skeletor` | PC-Skeletor (trích trục từ đám điểm, không phải model AI) | official_only | watch | yes | 2026-12-02 | chỉ xin cài khi P1 thấy >= 30 % guide nằm trên ống phân nhánh và skeleton voxel đứt > 20 % nhánh; chỉ hợp với phần ống |
| `ltx-2.3` | LTX-2.3 | chưa xếp | removed | unknown | 2026-11-26 | đã xoá khỏi máy chủ lab 2026-11-26 theo bảng kiểm kê chủ lab duyệt (#75); không workflow nào của lab dùng |
| `wan-animate-2` | Wan Animate 2 | chưa xếp | removed | unknown | 2026-11-26 | đã xoá khỏi máy chủ lab 2026-11-26 theo bảng kiểm kê chủ lab duyệt (#75); không workflow nào của lab dùng |
| `z-image-turbo` | Z-Image Turbo | chưa xếp | removed | unknown | 2026-11-26 | đã xoá khỏi máy chủ lab 2026-11-26 theo bảng kiểm kê chủ lab duyệt (#75); không workflow nào của lab dùng |

## Blender (render 3D local)

Blender 5.3 trên máy chủ lab (`tools/blender/blender.py find`), EEVEE (`BLENDER_EEVEE`, cần phiên Windows có GPU) hoặc
Cycles (OptiX/CUDA). Không model AI, không giấy phép model; model GLB ghi nguồn và giấy phép trong `ASSETS.md` của tập.
Dòng ledger `blender:*` không tính trần. Thời gian một shot (ước lượng, `tools/status.py`): `--preview` ~1 phút, bản dùng ~5 phút.
