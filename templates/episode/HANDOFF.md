# HANDOFF – <Tên tập>, phiên local <YYYY-MM-DD> → <YYYY-MM-DD> (<việc chính của phiên>)

<!-- Mẫu bàn giao (issue #103; .claude/skills/film-pipeline/SKILL.md mục 6 "Đóng phiên dài"). Đạo diễn chép vào
     projects/<project>/<thư mục tập>/HANDOFF.md khi đóng một phiên local dài (nhiều giờ, nhiều ngày) trên máy chủ lab,
     hoặc trước khi giao tập cho phiên khác. Phiên sau đọc file này NGAY SAU EPISODE.md, trước mọi việc khác
     (`tools/status.py` in dòng HANDOFF trong mục NEXT); không dựa vào lịch sử chat.
     HANDOFF là file trạng thái: đẩy lên Drive cùng EPISODE.md bằng
       python3 tools/drive_sync.py plan projects/<project> --state --episode <id>
     Bản cũ không ghi đè: đổi tên thành HANDOFF_<YYYY-MM-DD>.md (ngày của bản cũ) rồi viết bản mới; plan đẩy cả hai.
     Viết ngắn, kiểm được: lệnh chạy tiếp, đường dẫn file, số đo thật. Lời chủ lab chép nguyên văn, có ngày. -->

Tập: `<thư mục tập>` · method `<blender|code|layers|seedance>` · khâu `<N>` · cổng đã qua `<G1 …>`
Phiên trước: `HANDOFF_<YYYY-MM-DD>.md` (nếu có) · người viết: `<phiên / agent>`

## 0. Trạng thái máy khi bàn giao

<!-- Phiên sau phải biết cái gì đang chạy, cái gì đã tắt, trước khi bật lại hay chạy GPU.
     Kiểm: `python tools/review/review.py status` (bảng xem trực tiếp), `python tools/gpu_run.py status` (khoá GPU). -->

| Dịch vụ | Trạng thái | Bật lại bằng |
|---|---|---|
| Bảng xem trực tiếp (server, monitor, watcher) | bật / tắt | `python tools/review/review.py up` |
| ComfyUI | bật / tắt | `python tools/comfy/comfy.py start` |
| Blender GUI (MCP) | mở / đóng | – |
| Khoá GPU | rảnh / giữ bởi `<nhãn>` | `python tools/gpu_run.py status` |

- Việc GPU còn chạy hoặc dừng giữa chừng: <lệnh, thư mục đầu ra, đã xong bao nhiêu>
- Dung lượng trống: C: <GB> · D: <GB> (C: dưới ~20 GB: dọn trước khi render dài)

## 1. Quyết định của chủ lab

<!-- Nguyên văn, có ngày. Chỉ điều đã chốt (đã chốt rồi thì thêm vào "## Đã khóa" của EPISODE.md). -->

- <YYYY-MM-DD>: "<lời chủ lab>"

## 2. Việc dở theo hạng mục

<!-- Theo thứ tự làm. Mỗi mục: mục tiêu, file liên quan, lệnh chạy tiếp (chép được), ước lượng thời gian. -->

### 2.1 <Việc ưu tiên 1> (~<thời gian>)

- Mục tiêu:
- File:
- Lệnh tiếp:
- Xong khi:

### 2.2 <Việc tiếp>

## 3. Kết quả và số đo

<!-- Điều đã làm được trong phiên, bằng số đo thật (thời gian render, dung lượng, % vách, luma/contrast...) và đường
     dẫn ảnh/clip. Không ghi điều chưa kiểm. -->

-

## 4. Việc tay của chủ lab

<!-- Chỉ chủ lab làm được: duyệt, tải/cài (hỏi trước mọi lần tải), khởi động lại máy, nhập khoá ở console... -->

- [ ] <việc> – <vì sao, lệnh hoặc nơi làm>

## 5. Quyết định chờ

<!-- Câu hỏi đang chờ chủ lab trả lời, kèm các lựa chọn và đề xuất của đạo diễn. -->

- <câu hỏi> – lựa chọn: <A / B> · đề xuất: <A, vì …>

## 6. Issue liên quan

- #<N> <tên ngắn> – <mở / đang làm / đã sửa trong bản nào>

## 7. Repo và Drive

- Repo: nhánh `<branch>`, commit `<hash>`; thay đổi lõi chưa commit: <không / danh sách>
- `python3 tools/drive_sync.py plan projects/<project> --state --episode <id>`: <Nothing to push / còn N file>
- Gói thư mục làm việc (`drive_sync.py pack`): <gói nào đã đẩy, gói nào STALE>
- Media chưa lưu (`!!! UNSAVED MEDIA`): <không / N file>
