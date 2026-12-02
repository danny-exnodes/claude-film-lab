# Clip AI chạy local: MiniMax H3 qua ComfyUI (`video_engine: comfy`)

Đọc file này khi `EPISODE.md` của tập ghi `video_engine: comfy` (chỉ đi với `method: seedance` hoặc `method: blender`).
Khâu 6 chạy `tools/comfy/comfy.py run` thay cho `ark.py video`: model MiniMax H3 (open weights, node ComfyUI gốc) chạy
trên GPU của chủ lab, **miễn phí**, không tải model nào thêm. `video_seconds` của `budget.yaml` để 0 được; dòng ledger
`comfy:*` không tính vào trần nào (`status.py` liệt kê riêng ở `LOCAL`).

**Chỉ trong phiên local trên máy của chủ lab** (Comfy Desktop, RTX 5070 Ti 16 GB). Phiên cloud không chạy được khâu 6
của tập này: dừng, ghi Nhật ký, báo người dùng mở phiên local. `tools/doctor.sh` dòng `comfy`: `n/a` khi chưa cấu hình,
`OK` khi `comfy.py ping` trả lời, WARN khi đã cấu hình mà server không chạy.

## 1. Luật cứng

- **Không bao giờ dùng node API trả tiền.** Bản cài ComfyUI có sẵn node API của các hãng (kể cả node MiniMax trả tiền
  trong `comfy_api_nodes/`): `comfy.py run` từ chối (mã 2, không gửi gì) mọi workflow có node ngoài danh sách cho phép.
  Không sửa danh sách đó để cho qua, không chạy workflow bằng tay qua giao diện cho clip của tập.
- Server: `comfy.py start` (Python của Comfy Desktop, không giao diện, `127.0.0.1:8188`, `--offline`). Ứng dụng Comfy
  Desktop đang mở cũng dùng được qua `FILM_COMFY_URL`; danh sách node cho phép vẫn áp dụng.
- Mọi lần chạy vẫn vào ledger của tập (`--ledger`, `FILM_AGENT` khi chạy trong agent): dòng `pending` trước khi gửi, dòng
  cuối `ok|failed|interrupted`, model `comfy:h3-i2v` / `comfy:h3-r2v`, `usage` = `gpu_s=<n>`. Không chạy lại một request
  đã gửi mà chưa xem `/history`; `comfy.py interrupt` chỉ dừng prompt của mình.
- Không ghi đè: `--out` đã có → mã 2, tăng `_v<NN>`. Mã thoát như `ark.py`: 0 xong · 2 từ chối tại chỗ · 1 đã gửi và lỗi.
- Một việc GPU một lúc: không chạy clip khi Blender đang render. `comfy.py run` tự giữ khoá GPU của lab và chờ khi việc
  khác đang giữ (`FILM_GPU_QUEUE=0` tắt); ai đang giữ: `python tools/gpu_run.py status`; lệnh GPU khác:
  `python tools/gpu_run.py --label <agent> -- <lệnh>`.

## 2. Lệnh

```
python tools/comfy/comfy.py ping                     # phiên bản ComfyUI, torch, GPU, VRAM trống
python tools/comfy/comfy.py start                    # chạy server local (không giao diện)
python tools/comfy/comfy.py workflows                # id, đầu vào, ràng buộc của từng workflow
python tools/comfy/comfy.py run h3-i2v --image <khung đầu>.png [--last <khung cuối>.png] --prompt-file <prompt>.json \
    --seconds 5 --seed N --out out/<project>/<id>/clips/<id>_s<NN>_h3_v<NN>.mp4 --ledger out/<project>/<id>/ledger.csv [--dry-run]
python tools/comfy/comfy.py run h3-r2v --ref <a>.png --ref <b>.png [--guide 2.5=<c>.png] --prompt-file <prompt>.json ...
python tools/comfy/comfy.py interrupt --ledger out/<project>/<id>/ledger.csv      # hoặc --prompt-id <id>
```
Bản nháp: `--res 480p` (864×480; mặc định `768p` = 1344×768), `--turbo` (LoRA Turbo, ít bước) chỉ cho nháp. `--seconds`
được làm tròn lên lưới khung của H3. `--prompt-file` (JSON/YAML với các trường của §4) thay cho `--prompt` một dòng.
`--dry-run` in đồ thị đã điền (node, kích thước, số khung, seed) mà không gọi server: chạy trước mỗi lần thật.
Cạnh mỗi clip là file `.json` (workflow + mã băm đồ thị, seed, prompt, kích thước, số khung, model, phiên bản ComfyUI,
giây GPU): giữ cùng clip, vào gói shot như clip.

## 3. Hai workflow

| Id | Đầu vào | Dùng khi |
|---|---|---|
| `h3-i2v` | khung đầu, tuỳ chọn khung cuối (nối hai khung) | cử động bắt đầu từ một khung đã duyệt; tập `blender`: hai khung của `blender.py keyframes` (khung đầu + cuối) → H3 nối giữa |
| `h3-r2v` | tối đa 9 ảnh tham chiếu (`--ref`, lặp lại) + mốc thời gian tuỳ chọn ("Add Guide": `--guide <giây>=<ảnh>`) | giữ một nhân vật/vật nhất quán qua nhiều góc khi không có khung đầu cố định |

Thông số H3: 24 hình/s; số khung theo lưới `17k + 5`; bản dùng 1344×768 (7:4), bản nháp 864×480; khung đầu bị cắt giữa
về 7:4 (lanczos) trong `comfy.py`, nên đặt chủ thể ở giữa (khung 16:9 mất ~0,8 % mỗi bên trái/phải; khung
Blender cho clip nên render đúng 1344×768). Không có negative prompt (cfg 1); mặc định 20 bước. LoRA Turbo/Lightning
**chỉ cho bản nháp**, không bao giờ cho bản dùng hay shot có mặt người/nhân vật cận.
Thời gian (đo trên máy chủ lab 2026-11-25): clip 5,17 s 1344×768, 20 bước = 713 s GPU (~34 s mỗi bước: model 20 GB
chạy từ RAM vì VRAM 16 GB) ≈ **12 phút cho 5 s**; bản nháp 864×480 ~10 s mỗi bước ≈ 4 phút cho 5 s (theo log Desktop
của chủ lab). Một tập 20 clip bản cuối ≈ 4 giờ GPU: duyệt bằng bản nháp trước. `status.py` FORECAST cộng phút GPU từ các hằng số này (ghi rõ "estimate").

**Thời gian đo thật** (máy chủ lab, RTX 5070 Ti 16 GB, 20 bước, không turbo; nguồn: `docs/knowledge/benchmarks-v1.md`):

| Workflow | Độ phân giải | Độ dài | Giây GPU | Ngày | Ghi chú |
|---|---|---|---|---|---|
| `h3-i2v` | 768p (1344×768) | 5,17 s (124 khung) | 713 s (~12 phút) | 2026-11-25 | mốc của ước lượng trong `comfy.py` |
| `h3-r2v` | 768p | 5,17 s | ~13,9 phút | 2026-11-27 | cận cảnh, 4 ảnh tham chiếu |
| `h3-r2v` | 768p | 6,58 s | ~21,8 phút | 2026-11-27 | cùng cấu hình |
| `h3-i2v` (khung đầu + cuối) | 768p | 8 s (192 khung) | 1 601,5 s (26,7 phút) | 2026-11-29 | ước lượng lúc đó 18,1 phút: thực tế chậm ~1,5× |
| `h3-r2v` | 768p | 8 s | > 40 phút, bị ngắt ở 2 400 s | 2026-11-27 | trước khi có hạn tự động; `TdrDelay` còn mặc định (#100) |
| `h3-r2v` | 480p (864×480) | 8 s | 420 s (7 phút) | 2026-11-27 | sau `TdrDelay` 60 s; số bước không ghi trong nguồn |
| H3 (log Desktop của chủ lab) | 480p | 5,17 s | ~235 s (~10 s mỗi bước) | – | không phải lần chạy của `comfy.py` |

- **Hạn giờ** (#100): `comfy.py run` in ước lượng và hạn tự động = max(2 400 s, 3 × ước lượng) trước khi chạy
  (H3 768p 8 s: ước 2 700 s → hạn 8 100 s); `--timeout <giây>` để tự đặt. Job ước trên 15 phút được ghi vào người giữ
  khoá (`python tools/gpu_run.py status` thấy ước lượng).
- Thời gian tăng nhanh hơn độ dài (768p: 5,17 s → 8 s là ×2,2 trở lên) và phụ thuộc VRAM trống: không chạy khi ứng dụng
  khác giữ VRAM. Clip trên ~6,6 s: chia đoạn bằng khung khoá (§9) thay vì một lần chạy dài.
- Driver reset giữa job (TDR), dump đầy ổ C:, đặt `TdrDelay`: `docs/RUNBOOK.md` mục "GPU reset / TDR".

## 4. Prompt (tiếng Anh, theo trường)

- `h3-i2v` (và T2V): `integrated_multimodal_description` (hình + chuyển động + máy quay trong một đoạn), `overall_soundscape`,
  `non_diegetic_music`.
- `h3-r2v`: sáu khối `subject_definitions`, `summary`, `retention_analysis`, `detailed_description`, `overall_soundscape`,
  `non_diegetic_music`.
- Như clip Seedance: **một** chuyển động (từ `ai_motion`), máy quay đứng yên trừ khi shot cần, không chữ trên hình. Prompt
  đã dùng lưu `projects/<project>/<thư mục tập>/prompts/<tên clip>.txt`.

## 5. Âm thanh của clip

Clip H3 mang âm thanh tự sinh (soundscape). Compositor **quyết định giữ hay tắt** từng clip và ghi vào
`review/sound-audit.md`; mặc định **tắt** dưới lời bình và khi tập dùng nhạc/foley bằng code. Giữ chỉ khi người dùng
duyệt tiếng đó (ghi vào `## Đã khóa`).

## 6. Shot kiểu mới: thử trong giao diện trước

Workflow cho một kiểu shot mới (vd. nhiều mốc "Add Guide", nối ba khung) được thử trước trong giao diện ComfyUI (phác
sơ đồ → workflow giao diện chạy thử → xuất JSON dạng API), rồi mới thêm vào `tools/comfy/` để `comfy.py` dùng (đồ thị
API + file meta, node trong danh sách cho phép). Không đưa JSON chưa chạy thử vào sản xuất.

## 7. Sau khi có clip

- Tập `seedance`: tách nền như clip Seedance (`tools/layers/matte_seq.py <clip>.mp4 --start-frame <khung đầu> --strict`,
  `seedance-layer.md`), rồi dựng như cũ.
- Tập `blender`: clip là cả khung hình (không tách nền); compositor đặt nó vào shot thay cho đoạn render tương ứng,
  phóng 1344×768 theo chiều rộng khung dựng (1920 → cao 1097) và cắt ~8 px trên/dưới về 16:9.
- G3: mỗi shot có `ai_motion` phải có clip trong `clips/` (`check_episode.py` ERROR từ khâu 8).

## 8. Khung khoá: sửa bề mặt bằng Qwen-Image-Edit (`qwen-edit`)

Khung đầu/cuối của clip H3 (thường là render Blender) có thể được "nâng chất" bằng Qwen-Image-Edit 2511 trước khi đưa
vào `h3-i2v`: Blender giữ dáng, tư thế, máy quay, ánh sáng; Qwen-Edit vẽ lại bề mặt (lông, vảy, mặt, chất liệu). Miễn
phí, local, ledger `comfy:qwen-edit`.

```
python tools/comfy/comfy.py run qwen-edit --image <khung>.png --prompt "<mô tả thiết kế>, keep everything else exactly" \
    --lightning 4 --seed N --denoise 0.8 --out out/<project>/<id>/edit/<id>_s<NN>_last_edit_v<NN>.png \
    --ledger out/<project>/<id>/ledger.csv [--dry-run]
```

- **Làm tốt:** thay/sửa đầu, sửa mặt (mặt người), đổi chất liệu, xoá bộ phận thừa ("remove the two extra horns").
- **Không làm được:** đổi **số lượng** (thêm chân thứ ba, dời sừng – có khi lại mọc thêm sừng). Số chân, số sừng, số
  nhánh gạc phải đúng từ model 3D; Edit chỉ lo bề mặt. Model có thiên kiến mạnh (vd. "phượng hoàng" → đuôi công có mắt)
  và có thể vẽ lại cả điều thiết kế cấm: soát bằng mắt mọi khung đã sửa.
- **Chỉ cho ảnh đơn và khung khoá, không cho mọi khung.** Denoise 1.0 vẽ lại hẳn nhưng mỗi khung một con khác (nhấp
  nháy, có khi dàn lại khung ở cận cảnh); denoise 0.75 giữ dáng nhưng ở cận cảnh gần như chỉ đổi màu. Một shot: edit
  tối đa 2–3 khung khoá rồi để H3 nối giữa. Hai khung khoá cùng shot: denoise 0.75–0.85, cùng seed, cùng prompt, cùng
  `--lightning` để hai đầu là cùng một con; ảnh tĩnh đứng một mình: denoise 1.0 (bản cuối có thể chạy 40 bước không LoRA,
  chậm ~12 lần).
- **Ảnh tham chiếu:** đưa concept làm `--ref` (mặc định `--ref-mode full`) thì model chép nguyên concept (dáng, nền) và
  bỏ ảnh 1: không làm. Mô tả thiết kế bằng chữ trong prompt. `--ref-mode vl` (ảnh tham chiếu chỉ cho bộ mã hoá đọc) giữ
  bố cục ảnh 1, chỉ kéo màu và chất về ảnh tham chiếu: dùng khi ảnh tham chiếu là style frame (`hybrid.py` mặc định `vl`).

**Chọn denoise và ref** (thử SHK Q1·T3 ngày 2026-11-27, 4 shot s19/s21/s38/s40; khung khoá Blender 1344×768):

| Cách chạy | Kết quả |
|---|---|
| denoise 1.0 + `--ref <style frame>` `--ref-mode full` | Qwen chép bố cục của style frame (sinh vật ở chỗ của style frame), bỏ bố cục Blender; cả khung trống cũng bị vẽ thêm sinh vật. **Không dùng.** |
| denoise 1.0 + `--ref <style frame>` `--ref-mode vl` | giữ bố cục Blender, nâng bề mặt lên chất style frame. **Mặc định cho khung khoá.** |
| denoise 0.55–0.7 (mọi ref) | giữ bố cục nhưng gần như không nâng bề mặt; thêm hạt và chấm trắng lạ. Không dùng cho khung khoá |
| khung đầu trống (sinh vật chưa vào khung) | prompt riêng "the scene only, no creature" (`--edit-prompt-k k1=…`) và không ref (`--edit-ref-k k1=none`): prompt chung của shot làm Qwen tự vẽ thêm con vật |
- **Prompt âm vô tác dụng ở cfg 1** (`--lightning`): `comfy.py` từ chối `--negative` khi cfg 1. Điều cần tránh viết vào
  prompt; muốn prompt âm thật thì bỏ `--lightning` (40 bước, cfg 4).
- Cỡ ra = cỡ khung vào (khung Blender cho H3 nên đúng 1344×768): chồng ảnh đã sửa lên render để soát lệch khung trước
  khi đưa vào H3 (khung khoá lệch làm clip giật); xem cặp đầu/cuối cạnh nhau.
- Chỉ đưa ảnh của lab (render, concept lab tạo) vào `--image`/`--ref`; không đưa ảnh có bản quyền (sách tranh…).

## 9. Shot lai: khung khoá Blender → Qwen-Edit → H3 (`tools/comfy/hybrid.py`)

Dùng khi render Blender đúng dáng, máy quay, ánh sáng nhưng bề mặt sinh vật còn "3D" (lông, mỏ, mắt, vảy) và shot có
`ai_motion`: sửa 2–3 **khung khoá** lên chất concept bằng Qwen-Image-Edit 2511 rồi để H3 nội suy chuyển động giữa chúng.
Shot không cần H3 dùng render Blender + grade như cũ. Thử nghiệm SHK Q1·T3 (Phượng hoàng, 27 ảnh): ảnh đơn gần chất
concept mà giữ dáng/máy của 3D; **không** nhất quán qua khung liên tiếp (denoise 1.0) → không bao giờ sửa mọi khung.

```
python tools/comfy/hybrid.py run <tập>/shots3d/s03.json --media out/<project>/<id> --ledger out/<project>/<id>/ledger.csv \
    --edit-prompt-file edit_s03.txt --motion-prompt-file s03.json [--keys 3] --dry-run
python tools/comfy/hybrid.py run <tập>/shots3d/s03.json --media out/<project>/<id> --ledger out/<project>/<id>/ledger.csv \
    --edit-prompt-file edit_s03.txt --motion-prompt-file s03.json      # dừng ở bước kiểm bằng mắt
python tools/comfy/hybrid.py approve <tập>/shots3d/s03.json k1=k1_e01.png,k2=k2_e01.png --media out/<project>/<id>   # người dùng duyệt đúng các file này
python tools/comfy/hybrid.py run <tập>/shots3d/s03.json --media out/<project>/<id> --ledger out/<project>/<id>/ledger.csv \
    --edit-prompt-file edit_s03.txt --motion-prompt-file s03.json      # H3 + ghép → clips/<id>_s03_h3_v01.mp4
python tools/comfy/hybrid.py status <tập>/shots3d/s03.json --media out/<project>/<id>
python tools/comfy/hybrid.py run <tập>/shots3d/s21.json --media out/<project>/<id> --ledger out/<project>/<id>/ledger.csv     --scene <tập>/film3d-blender/sf02.blend#Camera --ref <style frame>.png --ref-mode vl     --edit-prompt-file edit_s21.txt --edit-prompt-k k1=edit_s21_k1_empty.txt --edit-ref-k k1=none     --motion-prompt-file s21.json --dry-run      # khung khoá từ cảnh .blend đã duyệt, prompt riêng cho khung trống
```

- **Khung khoá từ cảnh `.blend` có sẵn** (`--scene FILE.blend[#Camera]`): `blender.py keyframes|still --scene` mở đúng
  cảnh đó (trời, mặt trời, sương volume, engine, compositor của cảnh) và chỉ thêm asset của shot (sinh vật); máy quay =
  camera `#Camera` của cảnh (theo animation của nó, khung shot f = khung cảnh `frame_start + f − 1`), không ghi thì camera
  của shot3d. Không cần script render phụ. `--look` bị từ chối khi có `--scene` (look là của cảnh). Cảnh được ghi vào
  `hybrid.json` (đường dẫn, camera, sha256) và vào dấu vân tay asset: đổi cảnh, đổi camera hay sửa file `.blend` → cần
  `--root` mới.
- **Ref và prompt từng khung**: `--ref-mode vl|full` chuyển thẳng xuống `comfy.py run qwen-edit` (chỉ khi khung có ref);
  `--edit-prompt-k k1=F.txt` là prompt của một khung, `--edit-ref-k k1=a.png[,b.png]|none` là ref của một khung (`none` =
  không ref). Khung không có cờ riêng dùng `--edit-prompt[-file]` và `--ref` chung. Cờ sai (khung không có, file không
  đọc được) bị từ chối trước khi Blender chạy. Prompt, ref và chế độ được giữ trong `hybrid.json`: lệnh sau không cần ghi
  lại; đổi prompt của k1 chỉ đánh dấu k1 "made with other settings".
- **Thư mục làm trước v1.7** (chưa có `ref_mode`) giữ `full` (mặc định cũ) cho tới khi ghi `--ref-mode`: khung đã duyệt
  không bị đánh dấu chỉ vì mặc định đổi sang `vl`. `vl` là mặc định của thư mục khung khoá mới.

- Các bước (mỗi bước chạy riêng được: `keyframes`, `edit`, `animate`, `assemble`): `blender.py keyframes` (k1 = khung
  đầu, k cuối = khung cuối; `--keys 3` thêm khung giữa bằng `blender.py still`, `--mid <khung>` chọn khung) → `comfy.py run
  qwen-edit` mỗi khung khoá (mặc định Lightning 8, denoise 1.0, **một seed cho mọi khung**) → **dừng**, in bảng kiểm và
  bảng ghép `check_v<NN>.png` (render | edit mỗi khung) → `approve` → `comfy.py run h3-i2v --image <khung a> --last <khung b>`
  giữa hai khung duyệt liền nhau (độ dài = số khung giữa chúng / fps, H3 làm tròn lên lưới 17k+5) → ffmpeg nối (không
  mã hoá lại khi được) thành `clips/<id>_s<NN>_h3_v<NN>.mp4` + `.mp4.json`.
- Thư mục làm việc `renders3d/s<NN>_keys/` (vòng mới: `--root .../s<NN>_keys_v02`): `render/`, `edit/k1_e01.png`,
  `segments/k1-k2_v01.mp4`, `hybrid.json` (trạng thái), `hybrid_approved.json` (khung đã duyệt + sha256). Chạy lại là tiếp
  từ chỗ dừng; không ghi đè gì (phiên bản tăng). Khung đã có edit thì giữ: `edit --redo k2 --edit-seed <khác>` làm lại một
  khung, `--redo all` khi đổi prompt. Edit đổi sau khi duyệt → phải duyệt lại. Khung bị loại: bỏ khỏi `approve`, H3 nối
  hai khung hai bên.
- **Duyệt gắn với file.** `approve` (và `--approved` của `run`/`animate`/`assemble`) phải ghi mỗi khung kèm đúng file
  edit người dùng đã xem (`k2=k2_e02.png` hoặc `k2=e02`; bảng kiểm in sẵn lệnh); file không phải edit hiện tại của khung
  thì bị từ chối. `run --approved` không bao giờ duyệt edit làm trong cùng lệnh: `--redo` một khung đang duyệt, hay
  `--approved` trên thư mục chưa có edit, bị từ chối trước khi Blender chạy.
- `run` kiểm `--ledger`, prompt edit (và prompt chuyển động khi đã duyệt) trước khi render Blender. `assemble` chỉ ghép
  các đoạn của lần `animate` gần nhất (cùng khung, prompt, `--res`, `--turbo`, seed), không trộn 480p với 768p; độ dài
  bản ghép được đo bằng `ffprobe` (khi có), lệch thì mã hoá lại, vẫn lệch thì không ghi clip. File mà spec nạp (.glb,
  .blend, HDRI, texture) đổi sau khi render khung khoá → cần `--root` mới như khi sửa spec. `--lightning 0` = edit không
  LoRA (40 bước, cfg 4, chậm hơn). Lô comfy dừng giữa chừng → `comfy.py free` trả VRAM.
- Ledger: mỗi ảnh/clip một dòng do `comfy.py` ghi (0 đ), mỗi lệnh Blender một dòng (`blender:keyframes` 2 ảnh,
  `blender:still` 1 ảnh; 0 đ; lệnh bị từ chối, thoát 2, không ghi). `--review
  <build>` chuyển tiếp cho `blender.py keyframes` và `comfy.py`. `--dry-run` in mọi lệnh, không chạy gì.
- **Giới hạn.** Qwen-Edit không nhất quán khung-nối-khung; khối sai (mỏ tròn, mắt lồi, thừa sừng) phải **sửa trong
  Blender trước** – edit chỉ lo bề mặt, khối càng đúng thì càng ít trôi. Ở cận cảnh denoise 1.0 có thể dàn lại khung
  (chủ thể nhỏ đi, dịch ngang): khung khoá lệch render làm H3 giật. Hai khung khoá cùng shot cần khớp nhau: nếu trôi, hạ
  `--denoise 0.8` (0.75–0.85 giữ dáng, nhưng ở cận cảnh gần như chỉ đổi màu). Không dùng concept làm `--ref` ở chế độ
  `full` (model chép nguyên concept, bỏ render); style frame làm `--ref` thì để `--ref-mode vl` (bảng "Chọn denoise và
  ref", §8). Hai đoạn H3 liền nhau lặp lại khung khoá ở chỗ nối (một khung): compositor cắt khi dựng.
- **Kiểm bằng mắt (người dùng, trước H3)** – mỗi khung đã edit: đếm sừng, chân, ngón/móng, mắt, cánh, dải đuôi đúng thiết
  kế đã duyệt (`CHARACTER.md`); **không mắt công**, không mọc thêm đầu/mặt/chi; chủ thể nằm đúng chỗ của render (khung
  không dịch, không thu nhỏ); mọi khung là cùng một con (màu, hoa văn, mào) và cùng ánh sáng; không chữ, không viền.
  `--expect "<điều kiện>"` thêm dòng riêng của shot vào bảng kiểm. Gửi `check_v<NN>.png` cho người dùng trong hội thoại.
