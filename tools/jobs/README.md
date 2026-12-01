# Render video dài theo đoạn (`tools/jobs/`, issue #120)

Tổng quát hoá driver P6 của sa bàn Q1·T3 (`p6_segments/p6_queue/p6_queue_redo/p6_encode/p6_check/p6_concat`): một shot
dài (`shot3d.json` hoặc `.blend` có sẵn) chia thành đoạn, mỗi đoạn **một lần** `tools/blender/blender.py render --frames
A:B --no-mp4` vào thư mục riêng; `blender.py` tự lấy khoá GPU (`tools/gpu_run.py`), tự chọn OptiX/CUDA và từ chối CPU
(#115). `jobs.py` chỉ là Python thư viện chuẩn (PIL/numpy cho `check` luma và `compare`), gọi `blender.py` như CLI.

| File | Việc |
|---|---|
| `jobs.py` | CLI: `plan`, `run`, `redo`, `status`, `check`, `encode`, `concat`, `compare` |
| `bpy_video.py` | trong Blender (CPU, không khoá GPU): đọc khung/fps/cỡ của `.blend`, mã hoá PNG → H.264, giải mã đếm khung, ghép mp4 – khi máy không có ffmpeg |

```bash
python tools/jobs/jobs.py plan <job> --scene <cảnh>.blend[#Camera] --every 30 [--frames A:B] -- --preset cycles-fast
python tools/jobs/jobs.py plan <job> --spec <shot3d.json> --cuts 241,505,880 [--min-free-gb 5] [--gpu-wait 3600]
python tools/jobs/jobs.py run <job> [--encode] [--dry-run]     # hàng đợi; chạy lại = làm tiếp
python tools/jobs/jobs.py status <job>
python tools/jobs/jobs.py redo <job> s02 [s05 ...]              # render lại thành _v<NN> mới
python tools/jobs/jobs.py check <job> [--sigma 6] [--json <file>]
python tools/jobs/jobs.py encode <job> [--seg s01 ...] [--encoder auto|ffmpeg|blender] [--scale 1920x1080] [--lut <file>.cube] [--crf 18] [--delete-png]
python tools/jobs/jobs.py concat <job> [--out <file>.mp4] [--partial]
python tools/jobs/jobs.py compare <job> <thư mục render tham chiếu> [--ssim-min 0.999] [--json <file>]
```

- `<job>`: đường dẫn **tuyệt đối** trong `out/...` (không bao giờ trên C:). `plan` không ghi đè `job.json` có sẵn.
- Cờ render sau `--` được truyền nguyên cho `blender.py render` (`--preset`, `--engine`, `--samples`, `--camera-path`,
  `--lod-mode`, `--mist`, `--look`, `--passes`, `--timeout`); `--out`, `--frames`, `--scene`, `--no-mp4`, `--segment`,
  `--preview` (đổi đánh số khung), `--dry-run`, `--review` bị từ chối.
- Chia đoạn: `--every N` (N khung mỗi đoạn, đoạn cuối ngắn hơn) hoặc `--cuts A,B,...` (khung đầu của mỗi đoạn sau đoạn
  thứ nhất: đặt ở chỗ đổi file trạm/nhảy giờ trong ngày, R-RD-26). Khung theo số khung của spec (1..n) hoặc của `.blend`
  (`frame_start..frame_end`, đọc bằng Blender nền khi không ghi `--frames`). LOD đường bay và hộp sương rẻ của
  `blendscene.py` luôn tính trên **cả** dòng thời gian của cảnh, nên một đoạn render giống khúc tương ứng của lần chạy liền.

## Thư mục job

| Đường dẫn | Nội dung |
|---|---|
| `job.json` | kế hoạch: nguồn + sha256 (spec, `.blend`), khung, fps, cỡ, cờ render, `min_free_gb`, `gpu_wait`, đoạn |
| `journal.jsonl` | sự kiện nối thêm: `plan`, `run-start`, `seg-start`, `seg-done` (giây, s/khung, thiết bị), `seg-fail`, `seg-abandoned`, `stop`, `stop-disk`, `wait-timeout`, `redo`, `encode`, `concat`, `check`, `compare`, `run-end` |
| `seg/<đoạn>_v<NN>/` | đầu ra của một lần `blender.py render` (`beauty/NNNN.png` theo số khung thật + `render.json`) |
| `logs/<đoạn>_v<NN>.log` | toàn bộ đầu ra của lần render đó |
| `mp4/<đoạn>_v<NN>.mp4` + `.json` | bản mã hoá đã kiểm (khung giải mã = khung cần, luma từng khung, bộ mã hoá, thông số) |
| `concat/<tên>_v<NN>.mp4` + `.json` | bản ghép |
| `valid/`, `luma/`, `tmp/` | bộ nhớ đệm kiểm PNG (cỡ + mtime), luma từng khung, file tạm |
| `STOP` | người tạo: dừng sau đoạn đang chạy (không cắt ngang); `run` không tự xoá |
| `STOP-DISK` | `run` tạo khi chỗ trống ổ của job − ước lượng đoạn tới < `min_free_gb`; lần `run` sau kiểm lại và tự xoá |

## Hợp lệ, chạy tiếp, làm lại
- Một bản `_v<NN>` của đoạn **hợp lệ** khi `render.json` đọc được, ghi đúng khung của đoạn, Cycles ghi thiết bị
  OptiX/CUDA, và **mọi** PNG của đoạn đọc được: chữ ký, CRC từng chunk, IHDR/IEND, IDAT giải nén đủ `h × (1 + dòng)` byte,
  cùng cỡ (thư viện chuẩn, không cần PIL; kết quả đệm theo cỡ + mtime). Bản đã `encode --delete-png` vẫn hợp lệ nhờ mp4 đã
  kiểm. Bản hiện hành của đoạn = bản hợp lệ **mới nhất**.
- `run` bỏ qua đoạn đã có bản hợp lệ; đoạn chưa có thì render vào `_v<NN>` kế tiếp (`blender.py` từ chối thư mục không
  trống, nên bản dở của lần bị giết – PNG nửa chừng, `.claim` – được giữ nguyên, không ghi đè). Không tự chạy lại đoạn hỏng
  trong cùng lần `run` (P6): ghi `seg-fail`, đi tiếp, thoát 1; `run` lần sau render lại nó.
- `redo <đoạn>` render đoạn đó thành `_v<NN>` mới dù đã có bản hợp lệ; bản mới thành bản hiện hành khi hợp lệ.
- Dừng: `STOP` (sạch, sau đoạn hiện tại), `STOP-DISK`, hết `FILM_GPU_WAIT` (`gpu_wait` của plan, mặc định 3600 s; không
  xếp lại vòng lặp) → thoát 3. Ctrl+C / SIGTERM / SIGBREAK: dừng `blender.py` (cả cây tiến trình) rồi thoát 3. Giết bằng tay
  thì giết **cả cây**: `taskkill /T /F /PID <pid trong run.lock>`; lần `run` sau ghi `seg-abandoned` cho đoạn bỏ dở.
- Một `run`/`redo` mỗi job một lúc (khoá byte `run.lock`, OS tự nhả khi tiến trình chết).
- `run` từ chối (thoát 2) khi spec hoặc `.blend` đổi sha256 so với lúc `plan`: lập job mới cho nguồn mới.

## Kiểm, mã hoá, ghép
- `check`: đếm khung mỗi đoạn (bản hiện hành), đoạn thiếu/hỏng kèm lý do, cỡ khung khác nhau giữa đoạn, luma trung bình
  từng khung (PIL, thu về 160 px ngang) và nhảy luma `|ΔL| > median + σ·std` của các bước trong đoạn (luật `p6_check.py`,
  σ = 6). Nhảy **tại ranh giới đoạn** = lỗi (thoát 1); nhảy trong đoạn chỉ in ra (có thể là cắt cảnh có chủ ý).
- `encode` (ngoài khoá GPU): `--encoder auto` = ffmpeg (`$FILM_FFMPEG` hoặc trên PATH, như `blender.py`), không có thì bộ
  mã hoá FFmpeg của Blender (`bpy_video.py`, VSE, H.264 chất lượng HIGH). ffmpeg: x264 `-crf 18` yuv420p bt709, `--lut`
  (3D LUT, chép vào `tmp/grade.cube` để bộ lọc không gặp dấu `:` của ổ đĩa) rồi `--scale` (Lanczos + unsharp như P6/F4).
  Blender: không có LUT (từ chối, thoát 2), `--scale` bằng biến đổi strip. Mã hoá vào `.part.mp4`, **giải mã đếm khung**
  (ffmpeg: `-f null`; Blender: giải mã mọi khung ở 160 px, khung không giải mã được không được đếm), đủ khung mới đổi tên
  thành `mp4/<đoạn>_v<NN>.mp4`. `--delete-png`: chỉ sau khi đếm đủ, giữ khung đầu và `render.json`.
- `concat`: ghép mp4 của bản hiện hành từng đoạn **theo thứ tự khung**; mọi đoạn phải có mp4 đã kiểm của đúng bản hiện hành
  (`--partial`: ghép phần có, liệt kê chỗ thiếu, vẫn thoát 1) và cùng thông số mã hoá. ffmpeg: concat demuxer `-c copy`;
  Blender: các strip nối đuôi, **mã hoá lại** (Blender không chép luồng). Giải mã đếm lại; lệch → thoát 1.
- `compare`: so từng khung với một render tham chiếu (vd. một lần chạy liền): trùng byte, trùng điểm ảnh, SSIM xám
  (cửa sổ 7×7 như `benchmetrics.py`); đạt khi mọi khung có SSIM ≥ `--ssim-min` (mặc định 0,999).

## Mã thoát
**0** xong · **1** đoạn hỏng / kiểm hoặc đếm khung sai · **2** từ chối (tham số, không có `job.json`, nguồn đã đổi,
`blender.py` từ chối) · **3** dừng (`STOP`, `STOP-DISK`, hết chờ GPU, tín hiệu) – chạy lại để làm tiếp.

Test: `tests/test_jobs.py` (Blender giả + ffmpeg giả qua `blender.py` thật, không GPU).
