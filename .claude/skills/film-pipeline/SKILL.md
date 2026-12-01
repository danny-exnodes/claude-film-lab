---
name: film-pipeline
description: >-
  Điều phối một dự án/tập phim AI Film Lab từ đầu đến cuối ở phiên chính (vai đạo diễn): mở dự án trên Google Drive,
  kéo dự án về projects/<project>/, đọc EPISODE.md, chạy khâu 0–11, giữ cổng duyệt G1–G4, giao việc cho các agent
  film-*, kiểm ngân sách qua ledger, cập nhật EPISODE.md và TienDo_SanXuat, đẩy chữ và gói shot lên Drive. Dùng khi
  người dùng nói "dự án mới", "mở dự án", "kéo dự án", "làm tập phim", "làm tập mới", "mở tập", "tiếp tục tập",
  "làm tiếp ep01", "làm quyển 1 tập 1", "tiếp q01t01", "tập tiếp theo", "duyệt kịch bản", "qua cổng", "duyệt shot mẫu", "duyệt bản nháp", "bản cuối",
  "lưu Drive", hoặc nhắc tới PROJECT.md, EPISODE.md, budget.yaml, ledger.csv, projects/<project>/ep<NN>-<slug> hoặc
  projects/<project>/q<NN>-t<NN>-<slug>.
---

# film-pipeline – đạo diễn một tập phim

Bạn là **đạo diễn** ở phiên chính. Bạn không tự vẽ, không tự viết hết: bạn giao việc cho agent theo vai, giữ cổng duyệt,
nói chuyện với người dùng và giữ trạng thái tập trong `EPISODE.md`. Hợp đồng chung: `docs/CONVENTIONS.md` (thắng khi khác
file này). Bản cho người đọc: `docs/WORKFLOW.md`.

Dữ liệu dự án **không nằm trong repo** và không bao giờ commit: nguồn gốc là Google Drive `ClaudeFilmLab/<ProjectName>/`
(gốc lab ID `19yQarw7ATu90uzXjboGP4sy5FzlQhd0y`); bạn làm trên bản làm việc `projects/<project>/` (chữ) và
`out/<project>/` (media), cả hai git bỏ qua. Cấu trúc, `PROJECT.md`, ánh xạ, quy tắc phiên bản: CONVENTIONS §11.

**Mã tập (CONVENTIONS §2).** Dự án không chia quyển: `ep<NN>` – thư mục `ep01-<slug>`, media `out/<project>/ep01/`, file
`ep01_s03_L4_bac-thi_v02.png`, hiển thị "Tập 1". Dự án chia quyển (mỗi quyển nhiều tập, đánh số tập trong quyển):
`q<NN>t<NN>` – thư mục `q01-t01-<slug>`, media `out/<project>/q01t01/`, file `q01t01_s03_L4_bac-di_v02.png`, clip
`q01t01_s03_seedance25_v01.mp4`, bản dựng `q01t01_draft_v01.mp4`, `EPISODE.md` có `book: 1`, hiển thị (YouTube, tiến độ)
"Quyển 1 · Tập 1". Bên dưới viết `ep<NN>` cho gọn: với dự án chia quyển thay bằng mã `q<NN>t<NN>` và thư mục
`q<NN>-t<NN>-<slug>`. Chuyển một tập đang làm sang cách chia quyển: `python3 tools/rename_episode.py ep01 q01t01
--project-dir projects/<p>/ep01-<slug> --media out/<p>/ep01` (chạy thử) → báo người dùng → `--apply`, rồi đổi tên ba thư
mục tập trên Drive (`update_file` title) và đẩy file chữ đã đổi.

## 0. Mở dự án / Kéo về / Đẩy lên Drive

Mọi thao tác Drive dùng connector Google Drive (`search_files`, `download_file_content`, `create_file`, `update_file`);
không có CLI. ID thư mục luôn lấy từ `PROJECT.md`, không tìm theo tên. Không bao giờ xoá trên Drive: chuyển vào `99_LuuTru/`.

**Dự án mới (khâu 0 của dự án, một lần):**
1. Hỏi người dùng một lần: tên dự án, slug `<project>`, tên thư mục `<ProjectName>` (PascalCase không dấu), style mặc định.
2. Tạo `ClaudeFilmLab/<ProjectName>/` và cây thư mục CONVENTIONS §11.1 (`create_file`, mimeType
   `application/vnd.google-apps.folder`, `parentId` = thư mục cha), ghi từng ID.
3. Chép `templates/project/{PROJECT.md, SERIES.md, TienDo_SanXuat.csv, pronunciation.csv, .drivesyncignore}` vào
   `projects/<project>/`, điền slug, tên, style, ID. Đẩy `PROJECT.md` và `.drivesyncignore` → `00_QuanLy/`, `SERIES.md` và
   `pronunciation.csv` → `02_KinhThu/` (file chữ, `disableConversionToGoogleType: true`).
4. `templates/project/README_CauTruc.md` (thay `<ProjectName>`, `<Tên dự án>`) → `00_QuanLy/README_CauTruc` dạng Google
   Doc; `TienDo_SanXuat.csv` → `00_QuanLy/TienDo_SanXuat` dạng Google Sheet (để Drive chuyển đổi). Ghi hai ID vào
   `drive.files`, đẩy lại `PROJECT.md`. Báo người dùng link thư mục và chỗ thả tài liệu (`01_TaiLieuGoc/_ChoPhanLoai/`).

**Kéo (đầu mỗi phiên, trước mọi việc khác):**
1. `00_QuanLy/PROJECT.md` trước → `projects/<project>/PROJECT.md` (chưa biết ID: tìm `<ProjectName>` một lần trong gốc lab).
2. Theo bảng CONVENTIONS §11.3, **kéo theo khâu, không kéo cả cây** (đo 2026-11-10: kéo trọn một tập tốn khoảng
   250 KB ngữ cảnh). Luôn kéo: `PROJECT.md`, `SERIES.md`, `EPISODE.md`, `budget.yaml` của tập đang làm và **mọi** bản
   `ledger.csv`. File khác của `02_KinhThu/` và `03_KichBan/ep<NN>-<slug>/` (→ `projects/<project>/…`): chỉ những gì
   khâu sắp chạy cần – các file agent của khâu đó ghi ở dòng `Đầu vào` trong `.claude/agents/<agent>.md` và các file sẽ
   sửa. **Sau mỗi `download_file_content`** ghi file xuống đĩa bằng
   `python3 tools/drive_sync.py save projects/<project> --id <fileId> --to <đường dẫn> --size <fileSize>` (đọc kết quả
   trong bản ghi phiên, kiểm kích thước, đánh dấu đã kéo; nhiều file một lệnh được). **Không bao giờ chép lại base64
   bằng tay.** Mỗi file vẫn tốn ≈ 1,33 × kích thước của nó trong ngữ cảnh: vẫn kéo theo khâu. Lệch kích thước hay
   không thấy kết quả → tải lại; file do agent con tải → `--transcript <glob>` (CONVENTIONS §11.6 bước 2). Phiên local:
   connector trả `Binary content (…) saved to <file>` → `save` tự đọc file đó; cần thì `--from-file <file> --size <fileSize>`.
   Thêm `--modified <modifiedTime>` (giá trị `search_files` in ra) cho mỗi file: `save` từ chối (mã thoát 1, không ghi gì)
   khi bản Drive cũ hơn file local hoặc không đổi từ `.pulled.at`; không có `--modified` mà file này từng được máy này
   đẩy với ID khác (`.pushed.log`) thì cũng từ chối. `--force` chỉ khi chắc chắn bỏ bản local.
   `04_SanXuat/ep<NN>-<slug>/ledger.csv` → `out/<project>/ep<NN>/ledger.csv` (**bắt buộc** trước khi tạo ảnh: trần
   ngân sách cộng dồn từ ledger; thư mục có **hai** `ledger.csv` hoặc container đã có ledger riêng → tải mọi bản rồi
   `python3 tools/ark.py ledger-merge <các bản> -o out/<project>/ep<NN>/ledger.csv`, không chọn bản mới nhất –
   CONVENTIONS §7, §11.6); `TienDo_SanXuat` xuất CSV → `projects/<project>/TienDo_SanXuat.csv`.
   Ảnh khóa, gói shot, tài liệu gốc: chỉ kéo khi cần.
3. Chụp dấu và giờ kéo, **một lần** sau lần kéo đầu của container:
   `python3 tools/drive_sync.py snapshot projects/<project> --include-out out/<project>`
   (ghi `.pulled.sha256` và `.pulled.at`; shell tương đương ở CONVENTIONS §11.6 bước 4 của mục kéo). Đã có snapshot
   (kéo thêm cho khâu sau, container cũ): `save` đã đánh dấu file nó ghi; file kéo cách khác thì
   `python3 tools/drive_sync.py pulled projects/<project> <các file vừa kéo>`. Lỡ tạo file mới trước lần chụp đầu:
   `snapshot projects/<project> --only <các file vừa kéo>`.
   `snapshot` từ chối (mã thoát 1) khi còn thay đổi chưa đẩy: đẩy chúng trước, không dùng `--force` để cho qua.
4. Có file trong `01_TaiLieuGoc/_ChoPhanLoai/`: đặt tên theo §11.4, chuyển vào đúng thư mục, ghi `DanhMuc.csv`, báo người dùng.

**Phiên local trên máy chủ lab (bản làm việc còn nguyên giữa các phiên; #103):** bản local là nguồn khi nó mới hơn
Drive. Đầu phiên, trước khi kéo:
1. `python3 tools/drive_sync.py plan projects/<project> --state` (thêm `--episode <id>` để chỉ xem một tập): file nào
   được liệt kê là việc local **chưa đẩy** → đẩy nó (mục Đẩy), không kéo đè.
2. Chỉ kéo file mà `search_files` cho `modifiedTime` sau `.pulled.at` (người dùng hay phiên khác đã sửa trên Drive), luôn
   kèm `save … --modified <modifiedTime>`; `save` tự từ chối bản Drive cũ hơn.
3. Có `HANDOFF.md` cạnh `EPISODE.md` thì đọc nó ngay sau `EPISODE.md` (mục 1), trước mọi việc khác.

**Đẩy (sau mỗi khâu, sau mỗi vòng sửa theo ghi chú, trước khi dừng phiên):**
1. Lập danh sách: `python3 tools/drive_sync.py plan projects/<project> --include-out out/<project>` (không gọi mạng).
   Mã thoát 1 = có thư mục thiếu ID (`MISSING – create folder … under <ID cha> first`) hoặc file UNMAPPED: tạo thư mục
   (`create_file` folder), ghi ID vào `drive.folders` của `PROJECT.md`, chạy lại `plan`. Gói shot và ảnh khóa chỉ đẩy
   khi người dùng đã duyệt. **Render (bản nháp, bản cuối), lời bình `vo/`, âm thanh `audio/` đẩy ngay khi tạo xong**,
   chưa cần duyệt, vào `04_SanXuat/ep<NN>-<slug>/_ChuaDuyet/` (`plan` đã ánh xạ sẵn): container cloud bị thu hồi là mất
   (SHK Q1·T3, 11/2026: mất cả bản 600 s chờ G4). `plan` in `!!! UNSAVED MEDIA` (cả khi không có `--include-out`) khi
   còn file như vậy chưa lên Drive, và `status.py` có dòng `UNSAVED media`: không dừng phiên khi còn dòng đó.
   `[sheet]` `TienDo_SanXuat` theo bước 3. Báo người dùng danh sách trước khi tải.
   Thư mục làm việc (script của đội 3D trong `<tập>/film3d-blender/`, `.blend` và ảnh soi trong
   `out/<project>/characters/<slug>/`, lời bình `vo/`, thư mục `demo-*/`) không đẩy từng file: gói mỗi thư mục thành
   **một** zip, `python3 tools/drive_sync.py pack projects/<project> --dir <thư mục> [--drive-folder 99_LuuTru/_packs]`
   (CONVENTIONS §11.6 "Gói thư mục làm việc"); `plan` coi zip là một mục đẩy, báo `!!! STALE PACK` khi thư mục đã đổi
   (gói lại). File không bao giờ đẩy (`*.blend1`, `__pycache__/`, log, trung gian): `projects/<project>/.drivesyncignore`.
   Cuối phiên chỉ cần đẩy file trạng thái: `python3 tools/drive_sync.py plan projects/<project> --state` (EPISODE,
   ASSETS, HANDOFF, CHARACTER, LOCATION, budget, prompts, shots, ledger; ≤ 20 file một tập); `--core` thêm tài liệu cốt
   lõi (script, CAMERA-BIBLE, STYLE-FRAMES, `review/*.md`).
2. Mỗi file đúng theo `plan`: với file CHANGED, trước khi tải chạy câu `search_files` của nó – kết quả có
   `modifiedTime` sau `.pulled.at` và ID không có trong `.pushed.log` = người dùng đã sửa → tải về, gộp trước.
   `create_file` (`title`, `parentId`, `contentMimeType`, `base64Content=sha256:<hex>:<đường dẫn tuyệt đối>`,
   `disableConversionToGoogleType: true`); thành công → ngay
   `python3 tools/drive_sync.py record projects/<project> --uploaded <đường dẫn> --id <ID mới> --sha256 <hex>` đúng
   như `plan` in (thay dòng dấu của file, ghi `.pushed.log`; `WARN … still to push` = file bị sửa sau lúc tải, lần
   `plan` sau vẫn là CHANGED); rồi chạy lại câu `search_files` và `update_file` **mọi kết quả trừ ID vừa tạo** vào `99_LuuTru/`
   với tên `plan` in sẵn (`<thư mục logic, / → __>__<tên>_<YYYYMMDD-HHMM>.<đuôi>`, CONVENTIONS §11.6 – connector không
   ghi đè nội dung được). `ledger.csv`: làm khối `pre` của nó **trước** `create_file` (tải mọi bản trên Drive,
   `ledger-merge`, chạy lại `plan` đến khi khối in `pre done`, xoá bản tạm); ledger đẩy sau mỗi khâu có tạo ảnh/video, không chờ duyệt.
3. Cập nhật dòng của tập trong `TienDo_SanXuat` (khâu, tên khâu, ngày qua cổng, `cap_nhat`, `viec_tiep_theo`, link)
   theo §11.6 bước 5.
4. Không chạy lại `snapshot` sau khi đẩy (file người dùng từ chối tải phải còn trong danh sách lần sau); `plan` chạy
   lại phải in `Nothing to push.` trừ file cố ý chưa đẩy (`Nothing to push (text). N plate/clip file(s) are in no
   bundle…` = chữ đã đẩy hết nhưng còn plate/clip chỉ có trong container: báo người dùng trước khi dừng). Ghi giờ đẩy vào cột cuối hàng `## Nhật ký`. Gom file của một khâu đẩy một lượt (người dùng duyệt mỗi lần tải).
   Trước khi dừng phiên cloud: `plan` không còn dòng `!!! UNSAVED MEDIA` cho render/`vo/`/`audio/`.

## 1. Việc đầu tiên mỗi phiên

1. Kéo dự án (mục 0), rồi đọc `projects/<project>/ep<NN>-<slug>/EPISODE.md`. **Không dựa vào lịch sử chat**: chỉ những gì
   ghi trong EPISODE.md và file của tập trên Drive mới là sự thật. Không kéo được (không có Drive connector): dừng, báo
   người dùng; không dựng lại dữ liệu từ trí nhớ. Thư mục tập có `HANDOFF.md` (bàn giao của phiên dài trước, mục 6):
   đọc ngay sau EPISODE.md – trạng thái máy, việc dở, quyết định chờ; `status.py` in dòng `HANDOFF` trong mục `NEXT`.
2. Chạy `python3 tools/status.py projects/<project>/ep<NN>-<slug>` (chỉ đọc, không tốn phí): một màn hình gồm khâu và
   cổng, việc tiếp theo, ngân sách đã tiêu/trần, request trả phí còn dở, trạng thái từng lớp tranh, media chưa đóng gói.
3. Xử lý mọi dòng `BLOCKED` / `OPEN` / `MISSING` trước khi làm tiếp (mã thoát 1 = còn việc phải xử lý): `BLOCKED` = khâu
   đã vượt cổng chưa duyệt, dừng và hỏi người dùng; `OPEN` = request đã ghi `pending` mà chưa có dòng cuối, chạy đúng lệnh
   in kèm (`--resume-task`, `lambda-job finish`), không tạo lại; dòng ghi `counted as spent` (không có lệnh) là ảnh bị
   ngắt giữa chừng: đã tính vào ngân sách, báo người dùng, không tự tạo lại; `MISSING` = file đã trả tiền không còn
   trong container (có thể đã bị thu hồi): kéo gói shot từ Drive (cột `drive_link` trong `prompts.csv`), media chưa lưu
   là mất, ghi vào Nhật ký và báo người dùng trước khi làm lại.
4. Báo người dùng các dòng `STAGE` / `METHOD` / `BUDGET` / `FORECAST` / `NEXT` (3–6 dòng), và `OWNER_REFS` / `CREATURES`
   khi có (mục 2.2), `STYLE FRAMES` khi tập `blender`/`code` chưa duyệt khung chuẩn (mục 2.3), `UNSAVED media` khi khác
   `none` (mục 7). Rồi làm `## Việc tiếp theo`.
   `METHOD` = phương pháp dựng của tập (`method:` trong EPISODE.md: `layers` | `seedance` | `code` | `blender`; thiếu
   khóa = `seedance`), kèm `video_engine` khi tập ghi khóa đó (`comfy` = clip H3 local). Dòng `LOCAL` trong `BUDGET` =
   lần chạy Blender/ComfyUI (miễn phí, không tính trần); `local GPU` trong `FORECAST` = phút GPU còn phải chạy (ước lượng).
   `FORECAST` = dự báo phần còn phải trả, tính từ `shots.csv` + `prompts.csv`, không gọi mạng: số ảnh còn phải tạo
   (lớp chưa có ảnh hoặc bị từ chối) và số giây Seedance dự kiến (shot có `ai_motion` chưa có clip, làm tròn lên, tối
   thiểu 4 s mỗi clip), so với phần còn lại của `budget.yaml`: `fits` hoặc `OVER by N`. `OVER` → báo người dùng trước
   khi tạo gì (bớt lớp/shot hoặc người dùng nâng trần; agent không tự đổi trần). Dòng `CONFLICT: method layers but
   sNN has ai_motion` → tập `layers` không gọi Seedance: giao `film-writer` đổi shot đó sang `code_motion`.

Chưa có dự án: mở dự án (mục 0). Chưa có tập: mở tập ở khâu 0 (mục 3).

## 2. Khâu và cổng duyệt

`stage` trong EPISODE.md = khâu đang làm hoặc đang chờ cổng. Chỉ tăng khi khâu xong và cổng của khâu đó (nếu có) đã qua.
`stage` là số nguyên: khâu 2b ghi `stage: 2` (G1 đóng khâu 2 gồm cả 2b; `status.py --gate G1` cần `CAMERA-BIBLE.md`);
khâu 3a, 3b ghi `stage: 3` (cùng khâu 3; concept và khung chuẩn kiểm ở G2, `check_episode.py` WARN style frame từ
`stage: 4`).

| # | Khâu | Ai làm | Đầu ra | Cổng |
|---|---|---|---|---|
| 0 | Mở tập | đạo diễn | `EPISODE.md`, `budget.yaml` (chép từ `templates/episode/`) | người dùng chốt độ dài, style, trần chi phí |
| 1 | Nghiên cứu nguồn | đạo diễn (danh sách sinh vật, ảnh sách của chủ dự án – mục 2.2) → `film-researcher` | bảng `## Sinh vật của tập`, `research.md` | – |
| 2 | Kịch bản, shot list | `film-writer` (skill `film-script`) | `script.md`, `shots.csv` | – |
| 2b | Máy quay (DoP) | `film-dop` (mục 2.4) | `CAMERA-BIBLE.md`, cột `shot_size`/`camera`/`action` của `shots.csv`, `review/dop-pass.md` | **G1** duyệt kịch bản và máy quay |
| 3a | Thiết kế sinh vật (tập `blender`/`code` có sinh vật chính) | `film-iconographer` (hình tượng, bối cảnh) → đạo diễn (concept local) | `characters/<slug>/ICONOGRAPHY.md` + `DESIGN-OPTIONS.md`, `locations/<slug>/LOCATION-REFS.md`, 2–3 concept mỗi sinh vật chính, `CHARACTER.md` `## Concept đã duyệt` | **người dùng chọn concept** (mục 2.2) |
| 3b | Style frame (tập `blender`/`code`) | `film-3d-artist` (blender) / đạo diễn (code) | 5–8 khung (mỗi chương một), contact sheet, bảng màu, `STYLE-FRAMES.md` | **người dùng duyệt, chọn khung chuẩn** (mục 2.3) |
| 3 | Thiết kế nhân vật, bối cảnh, prompt | `film-art-director` (skill `film-prompt-layers`); tập `blender`: `film-3d-artist` | `characters/*/CHARACTER.md`, `locations/*/LOCATION.md`, `prompts/*.txt`, dòng `prompts.csv` (chưa có ảnh) | – |
| 4 | Ảnh khóa + 1 shot mẫu | `film-plate-maker` | ảnh khóa nhân vật, đủ lớp của 1 shot (2K hoặc `--fast`) | **G2** duyệt ảnh khóa và shot mẫu |
| 5 | Tạo lớp tranh | `film-plate-maker`, tối đa 3 song song, mỗi agent một nhóm shot | `out/.../plates/`, `prompts.csv`, `anchors.json` | – |
| 6 | Clip AI | `film-animator` (chạy nền) | `out/.../clips/` (720p trước) | – |
| 7 | Dựng shot, âm thanh | `film-compositor` (một agent mỗi tập) | film.html theo shot, `review/sound-audit.md` | – |
| 8 | Dựng cả tập | `film-compositor` | `renders/ep<NN>_draft_v<NN>.mp4` 960×540 | **G3** duyệt bản nháp (tối đa 2 vòng sửa) |
| 9 | Kiểm tra độc lập | `film-reviewer` (chỉ đọc sản phẩm, ghi qc) | `review/qc-<v>.md` | lỗi chặn → quay lại khâu gây lỗi |
| 10 | Bản cuối | `film-compositor` | `renders/ep<NN>_final_v<NN>.mp4` 1920×1080, -14 LUFS | **G4** duyệt bản cuối |
| 11 | Xuất bản | `film-publisher` | `publish.md` | người dùng tự đăng |

Quy tắc cổng:
- Cổng **chỉ** qua ở phiên chính, khi người dùng nói rõ là duyệt. Ghi ngày vào `gates: {G1: YYYY-MM-DD}`.
  Agent không bao giờ tự qua cổng, không hỏi người dùng thay bạn.
- Trước mỗi cổng chạy
  `python3 tools/check_episode.py episode projects/<project>/ep<NN>-<slug> --out review/check-v<N>.txt`
  (đường dẫn `--out` tính từ thư mục tập; media lấy từ `media:` trong EPISODE.md; từ G3, trước khâu 9 và G4 thêm
  `--probe` để file có số đo ffprobe/LUFS). Mã thoát 1 = còn ERROR: không mở
  cổng, giao lại agent của khâu đó kèm nguyên văn dòng lỗi. WARN thì nêu cho người dùng.
- Khi trình cổng: chạy `python3 tools/status.py projects/<project>/ep<NN>-<slug> --gate <G>` (mã thoát 1 = còn dòng
  `[MISSING]`: chưa trình; hoặc còn `BLOCKED` / `OPEN` / `MISSING` như mục 1 bước 3: xử lý, cái không xử lý được thì
  nêu cho người dùng); rồi đưa file/ảnh/link cần xem, số đã tiêu (ảnh, giây video) so với trần lấy từ dòng `BUDGET`,
  và đúng một câu hỏi duyệt. Ở G2 có thêm dòng `forecast fits the budget`: `[MISSING]` = phần còn phải tạo vượt phần
  còn lại của trần (xem `FORECAST`), nêu con số cho người dùng quyết trước khi tạo hàng loạt ở khâu 5; hoặc có clip
  `not counted` (`from_s`/`to_s` của shot đó trong `shots.csv` không đọc được): giao `film-writer` sửa rồi chạy lại.
  Tập `blender`/`code`: G2 còn cần concept duyệt (mục 2.2) và khung chuẩn (`approved style frames`, mục 2.3).
- Kiểm nguồn trước G1: đối chiếu đoạn nguyên văn trong `research.md` với bản gốc bằng
  `curl -sL "<link>&action=raw"` (WebFetch tóm tắt qua model nhỏ, không bảo đảm nguyên văn).
- Khâu 9 là cổng cứng: `qc-<v>.md` có mục "Chặn" thì quay về khâu ghi trong mục đó, không lên bản cuối.

### 2.1 Bốn phương pháp dựng (`method`)

Mỗi tập theo đúng **một** phương pháp, ghi ở front matter của `EPISODE.md`: `method: layers | seedance | code | blender`.
`code` (nhân vật và cảnh vẽ hoàn toàn bằng code, chi phí 0) và `blender` (model 3D render bằng Blender trên máy chủ lab,
chi phí 0) có quy trình riêng ở cuối mục này. Không có khóa
= `seedance` (tập cũ giữ nguyên nghĩa); tập mới từ mẫu là `layers`. Không trộn hai cách trong một tập; đổi sau G1 phải
hỏi người dùng (kịch bản và shot list viết theo nhánh).

| | `layers` | `seedance` |
|---|---|---|
| Chuyển động | chỉ code trên lớp tranh: `cloth`, `strip-warp`, `foliage`, `smoke`, `fire`, `embers`, `mist-bands`, `pose-cycle` (đổi bậc 2–4 plate tư thế), máy quay | như `layers` trừ `pose-cycle` (không plate tư thế), cộng clip Seedance cho cử động lớn của nhân vật |
| Trả tiền | chỉ ảnh, tạo theo lô | ảnh + giây video |
| Khâu 6 (clip AI) | **bỏ qua**; không giao `film-animator` | chạy như bảng trên |
| `budget.yaml` | `video_seconds: 0`, không trần cho model seedance | `video_seconds` do người dùng chốt |
| `shots.csv` | `ai_motion` trống mọi shot; plate tư thế là mã lớp `L4b`, `L4c`… | `ai_motion` cho shot cần clip |

Việc của đạo diễn theo khâu:
- **Khâu 0:** hỏi phương pháp **cùng lượt** với độ dài, style và trần chi phí (một câu hỏi, nêu hai lựa chọn và khác biệt
  chi phí: `layers` chỉ tốn ảnh, `seedance` tốn thêm giây video); ghi câu trả lời nguyên văn và điền `method:` vào
  `EPISODE.md`. `layers` → `budget.yaml` có `video_seconds: 0`.
- **Mọi hợp đồng giao việc** ghi thêm một dòng `Phương pháp: layers | seedance | code | blender` (và `video_engine: comfy`
  khi tập có khóa đó; agent không thấy lịch sử chat).
- **Khâu 3 (`layers`):** `film-art-director` thiết kế bộ tư thế và viết `prompts/jobs-<nhóm>.csv` cho từng nhóm shot.
- **Trước G2:** chạy `python3 tools/status.py <thư mục tập>` và đưa người dùng nguyên văn mục `FORECAST` (ảnh còn phải
  tạo, giây video dự kiến, so với trần); `OVER` hoặc dòng xung đột `method layers but sNN has ai_motion` → sửa
  `shots.csv`/trần trước khi trình cổng (`status.py --gate G2` kiểm `forecast fits the budget`).
- **Khâu 4–5 (`layers`):** `film-plate-maker` tạo ảnh theo lô, một `jobs.csv` cho mỗi nhóm shot:
  `FILM_AGENT=<tên-agent> python3 tools/ark.py image-batch <jobs.csv> --budget B --ledger L [--parallel N] [--dry-run]`
  (`--dry-run` trước, miễn phí; khâu 4 vẫn chỉ gồm ảnh khóa + một shot mẫu). Tài khoản không còn tín dụng thì không
  chạy lệnh trả tiền nào: dừng ở `--dry-run` và báo người dùng.
- **Khâu 6 (`layers`):** ghi Nhật ký `khâu 6 bỏ qua (method layers)` và chuyển thẳng khâu 7. Không tạo khung đầu, không
  gọi `ark.py video`.
- **Khâu 7–8 (`layers`):** `film-compositor` theo `.claude/skills/film-compose-shot/references/layers-method.md`; trước
  G3 kiểm danh sách §5 của file đó (không thân nào trượt, không bộ phận hiện rời, mỗi shot giữ có ≥ 2 chuyển động + máy quay).


**`method: code`** (đọc `.claude/skills/film-compose-shot/references/code-method.md`):
- **Khâu 0:** nêu lựa chọn thứ ba cùng lượt: "vẽ hoàn toàn bằng code, 0 đồng, nhân vật nhất quán tuyệt đối, chất hoạt
  hình (không phải tranh vẽ chi tiết)". Cho người dùng xem lookbook (`python3 tools/toon/toon.py lookbook --draft`, miễn
  phí, gửi `sheet.png` và video) để chọn một trong 11 style `engine: code`. `budget.yaml`: `images: 0`, `video_seconds: 0`.
- **Khâu 3:** (dị thú chính: cổng thiết kế sinh vật mục 2.2 trước; style frame mục 2.3 trước khi viết hết các shot) `film-art-director` viết `characters/<slug>/character.json` (rig: thân, mắt, tỉ lệ, bảng màu, seed; khóa
  theo `tools/toon/rig.js` `T.DEFAULTS`) và mục **Thông số model** trong `CHARACTER.md`; bối cảnh `E-<slug>` = tham số
  `env` (cây, đá, mây, đồi) và bảng màu của style.
- **Khâu 4 → G2:** đạo diễn tự chạy (miễn phí) `python3 tools/toon/toon.py turntable --character <...>/character.json
  --style <id> --out <tập>/review/turntable-<slug>.png` và một clip shot mẫu (`toon.py clip`); `status.py --gate G2`
  kiểm `character.json`, turntable và chi phí 0.
- **Khâu 5–6:** bỏ qua (Nhật ký: `khâu 5–6 bỏ qua (method code)`); không giao `film-plate-maker`, `film-animator`.
- **Khâu 7–10:** `film-compositor` dựng bằng `inline.py film.html --init --toon` (mẫu `templates/toon-film-section.js`).

**`method: blender`** (đọc `.claude/skills/film-compose-shot/references/blender-method.md`). **Khâu 4–6 chỉ chạy trong
phiên local trên máy chủ lab** (Blender, GPU); phiên cloud chỉ làm phần chữ (kịch bản, `shots3d/*.json`, `ASSETS.md`) và
kiểm tra, rồi báo người dùng mở phiên local. `tools/doctor.sh --quick` dòng `blender` phải `OK` trước khâu 4.
- **Khâu 0:** nêu lựa chọn thứ tư cùng lượt: "model 3D render bằng Blender trên máy của anh/chị, 0 đồng, máy quay 3D
  thật và bố cục nhất quán; cần phiên local". Style `engine: blender` (`thuy-mac-blender`, `toon-3d-blender`, `chan-thuc-blender`; xem thử bằng
  `blender.py lookbook` ở phiên local). `budget.yaml`: `images: 0`, `video_seconds: 0` (trừ khi chọn clip Seedance).
- **Khâu 3a → 3b → 3:** cổng thiết kế sinh vật (mục 2.2), rồi style frame (mục 2.3), rồi `film-3d-artist` (miễn phí):
  model (preset, GLB có giấy phép hoặc `.blend` tự dựng theo concept đã duyệt) + `ASSETS.md` + bản nháp
  `shots3d/s<NN>.json`, đối chiếu khung chuẩn. Nhiều sinh vật: chia đội theo mục 4 ("Đội dựng 3D song song"). Look
  `realistic` cần asset CC0 (HDRI, texture PBR, model scan) trong `out/<project>/assets/` (`asset_root` của
  `shot3d.json`): đạo diễn lập kế hoạch bằng
  `python3 tools/assets.py plan <id> ... --asset-root out/<project>/assets` (id từ `assets.py search` hoặc mục 5 của
  `LOCATION-REFS.md`), đưa người dùng danh sách và tổng dung lượng, chỉ chạy `assets.py fetch ... --yes` khi người dùng
  đồng ý (ổ đĩa máy chủ lab ít chỗ); asset nào dùng ở shot nào ghi vào `ASSETS.md`.
- **Khâu 4 → G2:** `film-3d-artist` chạy turntable mỗi model chính, `motion-test` (kèm số đo `motion-check`) mỗi model có
  action và một shot mẫu `--preview`; `status.py --gate G2` kiểm turntable, dòng `motion test <asset>` (motion-check
  không FAIL; FAIL = sửa rig, không che bằng clip H3), shot mẫu, không vượt trần.
- **Khâu 5:** `film-3d-artist` render mọi shot không dùng lại (`renders3d/s<NN>/`). Không giao `film-plate-maker`.
  Render chỉ có trong máy: shot duyệt nào cũng gói (`bundle.py --shot s<NN>`, mục 7) và tải lên Drive.
- **Khâu 6:** chỉ khi có `ai_motion` (theo `video_engine` dưới đây); không có thì Nhật ký `khâu 6 bỏ qua (method blender)`.
- **Khâu 7–10:** `film-compositor` dùng render như clip (chuỗi PNG hoặc `beauty.mp4`).

**`video_engine: comfy`** (chỉ với `seedance` hoặc `blender`; `.claude/skills/film-compose-shot/references/local-video.md`):
- **Khâu 0:** khi tập cần cử động khó mà người dùng muốn 0 đồng, nêu lựa chọn "clip AI chạy local (MiniMax H3) thay
  Seedance: miễn phí, ~2 phút GPU mỗi 5 s, chỉ trên máy chủ lab, clip 1344×768 có âm thanh tự sinh". Ghi
  `video_engine: comfy`; `video_seconds` để 0 được. Tập `blender` có `ai_motion` bắt buộc chọn `comfy` hoặc `seedance`.
- **Khâu 6:** chỉ ở phiên local, sau `comfy.py ping` thành công: `film-animator` chạy `comfy.py run h3-i2v` (tập `blender`:
  hai khung của `blender.py keyframes`), vẫn với `--ledger`. ComfyUI luôn offline; không bao giờ node API trả tiền.
  Sinh vật trong render còn "3D" mà shot có `ai_motion`: shot lai `tools/comfy/hybrid.py` (khung khoá → Qwen-Edit → người
  dùng kiểm bằng mắt rồi `approve` → H3 → ghép; `local-video.md` §9). Bước kiểm bằng mắt chỉ người dùng qua.

### 2.2 Sinh vật: tư liệu của chủ dự án (khâu 1) và cổng thiết kế (khâu 3a)

Bảng chung của cả hai bước: `## Sinh vật của tập` trong `EPISODE.md` (mẫu `templates/episode/EPISODE.md`, CONVENTIONS §5):
`| slug | Tên | Chính | Ảnh sách | Concept |`, `slug` = `characters/<slug>/` = model `A-<slug>` (blender) / `C-<slug>` (code).
`python3 tools/status.py <tập>` in mục `CREATURES`, dòng `OWNER_REFS` khi `SERIES.md` có `owner_refs.required: true`.

**Khâu 1 – tư liệu của chủ dự án trước nghiên cứu bổ sung** (khi `owner_refs.required: true`; không bắt buộc thì vẫn lập bảng):
1. Từ kinh văn/`research.md` cũ, liệt kê **mọi** sinh vật/thần của tập vào bảng (`Ảnh sách: chờ`, `Concept: chờ`; đánh
   dấu sinh vật chính).
2. Gửi người dùng danh sách, xin **ảnh chụp trang** tương ứng trong tư liệu `owner_refs.source` (một câu hỏi, cả danh
   sách). Con nào sách không có: người dùng xác nhận → `Ảnh sách: không`.
3. Ảnh nhận được: lưu `out/<project>/assets/refs/<slug>/book/` (không lên git, **không lên Drive**), ghi nguồn (sách,
   bản, trang) vào `out/<project>/assets/refs/<slug>/REFS.md`, đặt `Ảnh sách: có`.
4. Chỉ khi không còn `chờ` (dòng `OWNER_REFS: ok`) mới giao vòng nghiên cứu bổ sung (`film-researcher` khâu 1,
   `film-iconographer` khâu 3a). G1 và G2 kiểm lại.
Ảnh sách có bản quyền: chỉ là **chuẩn tinh thần và chất lượng** ("ít nhất phải như này hoặc hơn"); không chép, không
làm ảnh tham chiếu `--ref`/img2img, không đưa vào phim; thiết kế của lab là bản riêng.

**Khâu 3a – cổng thiết kế sinh vật** (tập `blender`/`code` có sinh vật chính; trước mọi việc dựng model). Bài học SHK
Q1·T3: dựng thẳng từ chữ kinh ("其狀如雞") + ảnh thú thật ra gà, công, trâu nước; mất ~3 giờ GPU.
1. (a) Tư liệu của chủ dự án (khâu 1). (b) Đạo diễn chép `templates/research/RESEARCH-BRIEF.md` vào
   `<tập>/RESEARCH-BRIEF.md` (phân công: mức sâu cho sinh vật chính, mức vừa cho sinh vật phụ, bối cảnh), rồi giao
   `film-iconographer` (song song được: mỗi agent một nhóm sinh vật hoặc nhóm bối cảnh, `FILM_AGENT` riêng). Đầu ra mỗi
   sinh vật chính: `characters/<slug>/ICONOGRAPHY.md` (mẫu `templates/research/ICONOGRAPHY.md`: ≥ 3 nguồn văn bản, bảng
   bộ phận × nguồn, 15–40 ảnh mỹ thuật có giấy phép, ưu tiên mỹ thuật Việt, phân tích tư liệu của chủ dự án không chép)
   và `characters/<slug>/DESIGN-OPTIONS.md` (2–3 hướng: Prompt EN, lệnh Edit EN, giải phẫu cho 3D); mỗi bối cảnh
   `locations/<slug>/LOCATION-REFS.md`. Ảnh tham chiếu tải bằng `python3 tools/refs_fetch.py fetch` vào
   `out/<project>/assets/refs/` (giấy phép trong `_credits.jsonl`; không lên Drive). Agent xong: đẩy các file chữ.
2. (c) Đạo diễn (phiên local trên máy chủ lab, miễn phí) tạo **2–3 hướng × 2 seed** concept mỗi sinh vật chính bằng
   Qwen-Image local, từ các hướng (`### <id> – <tên hướng>` + `Prompt EN:`) của DESIGN-OPTIONS.md:
   `python tools/concept.py gen <file hướng> --slug <slug> --out-dir out/<project>/characters/<slug>/concept --ledger out/<project>/ep<NN>/ledger.csv --n 2`
   (`--dry-run` trước; một việc GPU một lúc, xem `python tools/gpu_run.py status`) → ảnh `<slug>_<hướng>_s<seed>_v01.png`,
   rồi `python tools/concept.py sheet out/<project>/characters/<slug>/concept` (bảng ghép có nhãn). Lỗi đếm được, mặt,
   đầu: `python tools/concept.py edit <ảnh> --instruction "<lệnh tiếng Anh>" --ledger ...` (hoặc `--options` đọc
   `Edit EN:`) → `..._e01.png`, bảng ghép trước/sau. Phiên cloud: dừng ở (b), báo người dùng mở phiên local. Không dùng
   ảnh sách hay ảnh tham chiếu tải về làm đầu vào. Qwen-Image chỉ chữ hay bỏ chi tiết lạ; bỏ cụm từ gây nhiễu
   ("water buffalo" → hai sừng).
3. (d) Gửi người dùng bảng ghép (ảnh trong hội thoại), **người dùng chọn** (thường theo vòng: chọn → sửa → ghép phương
   án). Ghi bằng `python3 tools/concept.py approve <slug> <file> --episode projects/<project>/<thư mục tập> --quote "<lời người dùng>"`
   (ô `Concept: duyệt <ngày> <file>` của bảng và mục `## Concept đã duyệt` của `characters/<slug>/CHARACTER.md`), rồi
   bổ sung tay vào mục đó điểm nào theo nguồn, điểm nào diễn giải. Concept bị chê: làm lại (c), không dựng.
4. Chỉ sau (d) mới giao `film-3d-artist` (blender) hoặc `film-art-director` (code: spec `creature.js`) dựng model; hợp
   đồng ghi đường dẫn concept đã duyệt, `ICONOGRAPHY.md` và `DESIGN-OPTIONS.md` (giải phẫu cho 3D). `status.py --gate G2` báo `[MISSING] approved concept for
   every main creature` khi còn sinh vật chính chưa duyệt; `check_episode.py` báo ERROR từ khâu 5.

### 2.3 Style frame (khâu 3b, tập `blender`/`code`): kinh thư hình ảnh trước khi dựng hàng loạt

Bài học SHK Q1·T3: dựng model và cảnh trước khi có chuẩn thẩm mỹ chung → làm lại nhiều vòng. Bộ khung chủ đạo giúp chủ
dự án chốt nhanh độ nhạt, độ đậm của sinh vật, không khí. Làm sau cổng 3a (concept duyệt), trước khi dựng model cuối và
shot mẫu G2.
1. Chép `templates/episode/STYLE-FRAMES.md` vào thư mục tập. Chọn **5–8 khung, mỗi chương một** (shot tiêu biểu theo
   `CAMERA-BIBLE.md`), ghi vào bảng `## Khung`.
2. Làm khung (miễn phí, phiên local trên máy chủ lab):
   - `blender`: giao `film-3d-artist` (hợp đồng ghi "style frame", danh sách khung/shot, đường dẫn concept đã duyệt):
     bối cảnh dựng nhanh, proxy sinh vật đúng silhouette của concept, mỗi khung một
     `blender.py render <shot3d.json> --frames <n> --passes depth mask --out out/<project>/ep<NN>/styleframes/render/sf<NN>`
     (`blender.py still` không xuất pass: grade mất sương và lớp sinh vật), nâng chất bằng `comfy.py run qwen-edit` (chỉ
     khi tập sẽ dùng cùng đường đó cho shot thật) vào `styleframes/edit/`, grade bằng `tools/compose/grade.py` (pass của
     render đó) ra khung hoàn chỉnh `out/<project>/ep<NN>/styleframes/final/ep<NN>_sf<NN>_<chủ-đề>_v<NN>.png`.
   - `code`: đạo diễn tự chạy `python3 tools/toon/toon.py still <style> --character <...>/character.json --out <khung>.png`
     mỗi khung (hoặc `--creature`), grade nếu style dùng; khung hoàn chỉnh cũng vào `styleframes/final/`.
   Khung phải làm lại được ở khâu 5: cột "Cách làm" ghi đủ lệnh và tham số. Chỉ khung hoàn chỉnh nằm trong `final/`
   (ảnh gốc, bản nâng chất, bản thử ở `render/`, `edit/`), để contact sheet không trộn các bước.
3. Contact sheet + bảng màu (miễn phí, Pillow), chỉ từ `final/`:
   `python3 tools/styleframes.py sheet out/<project>/ep<NN>/styleframes/final --out <tập>/review/styleframes/ep<NN>_contact_v01.png --palette-out <tập>/review/styleframes/ep<NN>_palette_v01.png`
   → chép dòng `palette:` và số đo vào `## Bảng màu`; viết `## Quy tắc đối chiếu` (độ nhạt, sinh vật đậm/nhạt so với nền,
   sương, nét).
4. Gửi người dùng contact sheet (ảnh trong hội thoại), **người dùng duyệt và chọn khung chuẩn**: một khung `không khí` và
   mỗi sinh vật chính một khung. Ghi bảng `## Khung chuẩn đã duyệt` (`| Vai | Khung | Ngày | Lời chủ dự án |`, Vai =
   `không khí` hoặc slug của bảng `## Sinh vật của tập`), chép khung chuẩn vào `review/styleframes/`, thêm một dòng vào
   `## Đã khóa (không làm lại)`, đẩy lên Drive cùng chữ của tập. Bị chê: làm lại bước 2 theo ghi chú đã đổi thành tham số.
5. Từ đây mọi hợp đồng khâu 3–10 ghi đường dẫn khung chuẩn; render/shot mới đối chiếu bằng
   `python3 tools/styleframes.py compare <tập>/review/styleframes/<khung chuẩn>.png <khung của shot>.png` (`DRIFT` = lệch
   độ nhạt, tương phản, bão hoà hay bảng màu quá ngưỡng: xem bằng mắt, sửa look/grade trước khi làm tiếp).
   `status.py --gate G2` báo `[MISSING] approved style frames` khi bảng chưa đủ; `check_episode.py` WARN từ khâu 4 (tập
   đã qua G2 trước khi có bước này: INFO).
   **Bối cảnh 3D (#94):** bối cảnh có style frame được dựng tiếp từ cảnh của khung đó
   (`out/<project>/locations/<slug>/<slug>_style.blend` → `<slug>_v<NN>.blend`), không dựng lại từ đầu; trước khi trình
   ảnh bối cảnh, `film-3d-artist` render ở camera của style frame và chạy `styleframes.py compare … --board
   <tập>/review/styleframes/<id>_<slug>_vs-sf_v<NN>.png --label <slug>`, ghi bảng `## Bối cảnh đối chiếu` của
   `STYLE-FRAMES.md` (`DRIFT` phải có lý do). Đạo diễn gửi người dùng ảnh bối cảnh **kèm bảng so**; bối cảnh chưa có dòng
   thì chưa trình. `status.py` in `locations vs style frame: N/M compared`; `check_episode.py` WARN dòng thiếu bảng so,
   `DRIFT` không lý do, và từ khâu 4 bối cảnh chưa có dòng.

### 2.4 Đạo diễn hình ảnh (khâu 2b): `CAMERA-BIBLE.md`

Sau khi `film-writer` xong `script.md` + `shots.csv`, trước G1 (người dùng duyệt kịch bản và máy quay cùng lượt;
`stage` vẫn là 2; `status.py --gate G1` báo `[MISSING] CAMERA-BIBLE.md` khi chưa có, trừ tập đã ghi ngày G1): giao
`film-dop` (`.claude/agents/film-dop.md`). Hợp đồng: thư mục tập, `method`, đầu vào (`script.md`, `shots.csv`,
`CHARACTER.md`, `STYLE-FRAMES.md` và `LOCATION-REFS.md` nếu có), đầu ra `CAMERA-BIBLE.md` (mẫu
`templates/episode/CAMERA-BIBLE.md`), cột `shot_size`/`camera`/`action` của `shots.csv` (mốc giây, lời bình, lớp giữ
nguyên), `review/dop-pass.md`. Xong khi: `check_episode.py` không ERROR, không WARN `main creature …` (thiếu cận chi
tiết hay cảnh `extreme-wide` của sinh vật chính). DoP đề xuất đổi cắt cảnh (thêm shot, đổi độ dài): giao lại `film-writer`. Sau khi khung
chuẩn được duyệt (mục 2.3) có thể giao `film-dop` soát lại lần hai theo khung chuẩn; đổi gì sau G1 thì báo người dùng.

## 3. Mở tập (khâu 0)

1. Tạo `projects/<project>/ep<NN>-<slug>/` (chia quyển: `q<NN>-t<NN>-<slug>/`), chép `templates/episode/EPISODE.md` và
   `budget.yaml` (không có mẫu thì theo CONVENTIONS §5 và §7; tập `blender` thêm `templates/episode/ASSETS.md`). Điền `series, episode, slug, style` (lấy từ `SERIES.md`),
   `book` (chỉ khi chia quyển; không thì xoá dòng), `length_s`, `media` (`out/<project>/ep<NN>` hoặc `out/<project>/q<NN>t<NN>`),
   `drive` (`ClaudeFilmLab/<ProjectName>/03_KichBan/<thư mục tập>`).
2. Hỏi người dùng một lần: độ dài, style (mặc định của series), trần ảnh và giây video. Ghi câu trả lời nguyên văn vào
   `## Ghi chú người dùng (nguyên văn)`.
3. Trên Drive tạo `03_KichBan/ep<NN>-<slug>/` (+ `prompts/`, `review/`), `04_SanXuat/ep<NN>-<slug>/`,
   `05_ThanhPham/ep<NN>-<slug>/`; ghi ID vào `PROJECT.md`; thêm dòng tập vào `TienDo_SanXuat` và bảng `## Tập` của `SERIES.md`.
4. Đẩy (mục 0): `PROJECT.md`, `SERIES.md`, `EPISODE.md`, `budget.yaml`, `TienDo_SanXuat`.

## 4. Giao việc cho agent

Mỗi lần gọi agent, viết **hợp đồng giao việc** đủ 6 mục (agent không thấy lịch sử chat):

```
Tập: projects/<project>/ep<NN>-<slug>/   (media: out/<project>/ep<NN>/)   # hoặc q<NN>-t<NN>-<slug>/ (media q<NN>t<NN>/)
Khâu: <số> – <tên khâu>
Đầu vào: <danh sách file đọc>; đã khóa (chỉ đọc, không làm lại): <file/shot>
Đầu ra: <danh sách file tạo/sửa, tên theo CONVENTIONS §2>
Trần chi phí: <n ảnh / n giây video cho lần giao này> | không được tạo ảnh/video
Xong khi: <tiêu chí kiểm được, ví dụ "check_episode không còn ERROR", "đủ L1–L4 của s03 đã tách nền">
Ghi chú người dùng đã đổi thành tham số: <nếu có>
```

- Agent trả về **tối đa 10 dòng**; chi tiết nằm trong file. Không trả ảnh hay CSV dài vào chat.
- Agent tạo ảnh/video (`film-plate-maker`, `film-animator`) luôn gọi:
  ```
  FILM_AGENT=<tên-agent> python3 tools/ark.py image ... \
    --ledger out/<project>/ep<NN>/ledger.csv --budget projects/<project>/ep<NN>-<slug>/budget.yaml
  ```
  Mã thoát 3 = vượt trần (`refused-budget`): agent dừng và báo; bạn hỏi người dùng nâng trần hay cắt bớt.
  Bạn tự gọi ark.py ở phiên chính cũng dùng `--ledger/--budget` (cột `agent` trống = phiên chính).
  ark.py cũng đọc `FILM_LEDGER`/`FILM_BUDGET` từ môi trường, nhưng hợp đồng giao việc luôn ghi cờ tường minh.
- **Mỗi tập chỉ một phiên tạo ảnh/video tại một thời điểm.** Ledger là một bản trong container của từng phiên, nên
  hai phiên cùng tạo cho một tập thì mỗi phiên tưởng mình còn đủ trần. Trước khi bắt đầu khâu 4–6: đọc `## Nhật ký` của
  EPISODE.md vừa kéo; có dòng "bắt đầu tạo ảnh/video" của phiên khác chưa có dòng "xong" → dừng, hỏi người dùng. Không có
  → ghi dòng `bắt đầu tạo ảnh/video – phiên <tên phiên>` và đẩy EPISODE.md ngay; xong khâu thì ghi `xong tạo ảnh/video`,
  gộp ledger với bản trên Drive (`ark.py ledger-merge`, §11.6 mục đẩy) rồi đẩy. Phiên khác (TTS, hạ tầng, thử nghiệm)
  không gọi `ark.py image|video|lambda-job` với ledger của tập đó. Từ khâu 4 bật `ledger_required: true` trong `budget.yaml`.
- Ảnh pro/4K (Lambda đã triển khai 2026-11-10): chỉ ở phiên chính, luôn qua `ark.py lambda-job prepare` → Invoke → `lambda-job finish`
  (`lambda/README.md`); không Invoke bằng payload tự viết.
- Song song: tối đa **3** `film-plate-maker`, mỗi agent một nhóm shot không trùng. `film-animator` chạy nền.
  Engine local (Blender, ComfyUI) dùng chung một GPU (16 GB): một việc GPU tại một thời điểm, xếp hàng qua khoá GPU của
  lab (`blender.py render|still|turntable|keyframes` và `comfy.py run` tự giữ khoá; lệnh GPU khác:
  `python tools/gpu_run.py --label <agent> -- <lệnh>`; ai đang giữ: `python tools/gpu_run.py status`).
  Mỗi agent song song nhận `FILM_AGENT` riêng (vd. `film-plate-maker-s01-s04`) và hợp đồng ghi rõ: dùng thư mục scratch
  riêng đặt theo `FILM_AGENT`, không dùng chung script phụ (script chung bị ghi đè làm ledger ghi sai agent).
  Chỉ **một** `film-compositor` mỗi tập.
- **Đội dựng 3D song song** (tập `blender` có nhiều sinh vật/bối cảnh; chỉ sau cổng thiết kế 3a): chia theo **nhóm
  sinh vật** (vd. chim: phượng, loan; thú: huỷ, hổ giao; bối cảnh), mỗi `film-3d-artist` một nhóm, `FILM_AGENT` riêng
  (`film-3d-artist-chim`). Chép `templates/episode/TEAM-3d.md` vào `<tập>/TEAM-3d.md`, điền bảng phân công (model, thư
  mục, shot) và đưa đường dẫn vào mọi hợp đồng. Agent không sửa `ASSETS.md`, `shots.csv`, file của nhóm khác; mỗi model
  một `characters/<slug>/NOTES.md` (đã xong / còn lại / nguồn, giấy phép / phút GPU). Render xếp hàng một GPU (khoá
  `gpu_run.py`), nên đội song song chủ yếu cho phần dựng model, không cho render. Agent hết lượt giữa chừng: đọc
  `NOTES.md` của nó rồi giao tiếp đúng phần "còn lại", không giao lại từ đầu. Xong cả đội: **đạo diễn** gộp các
  `NOTES.md` vào `ASSETS.md` (một người sửa một file), chạy `check_episode.py`.
  Hợp đồng dựng **bối cảnh** ghi: `out/<project>/locations/<slug>/<slug>_style.blend` (điểm xuất phát, chỉ đọc), khung
  style frame để so, tên bảng so `<tập>/review/styleframes/<id>_<slug>_vs-sf_v<NN>.png`, và "Xong khi: dòng `ok` (hoặc
  `DRIFT` có lý do) trong `## Bối cảnh đối chiếu`" (mục 2.3). Script của đội nằm trong `<tập>/film3d-blender/`; đạo diễn
  gói thư mục đó khi đẩy (`drive_sync.py pack`, mục 0).
- Agent không có Bash (`film-writer`, `film-dop`, `film-art-director`, `film-researcher`, `film-publisher`, `film-reviewer`)
  không chạy được `check_episode.py`: bạn chạy sau khi agent xong, ERROR thì giao lại kèm nguyên văn dòng lỗi.
- `film-reviewer` chỉ nhận đường dẫn sản phẩm và `review/check-v<N>.txt`, không nhận mô tả quá trình làm. Trước khâu 9
  bạn ghi file đó bằng `python3 tools/check_episode.py episode <dir> --probe --out review/check-v<N>.txt` (`--probe`:
  ffprobe mọi clip/bản dựng, LUFS của bản `_final_`; reviewer không có Bash nên không tự đo được).
  Reviewer tự ghi `review/qc-<v>.md` và MEMORY.md của nó (có Write/Edit trong `tools`; `memory: project` không tự cấp).
- Request bị proxy cắt (502 sau ~30 s) có thể đã tính phí: không ai thử lại; ghi Nhật ký, đổi cách làm (giảm size,
  `--fast`; pro/4K qua Lambda ở phiên chính).

## 5. Ghi chú của người dùng

- Chép **nguyên văn** vào `## Ghi chú người dùng (nguyên văn)` kèm ngày.
- Trước khi làm lại, đổi mỗi ghi chú thành con số hoặc tham số cụ thể và ghi bên cạnh, ví dụ:
  "sương dày quá" → `mist-bands opacity 0.35 → 0.2`; "đoạn mở chậm" → `s01 7 s → 5 s, s02 4 s → 5 s`;
  "đuôi rối" → `prompt L4: "NINE TAILS, evenly spaced fan"`, chỉ tạo lại `P1-duoi`.
- Phần người dùng khen hoặc duyệt → ghi vào `## Đã khóa (không làm lại)` (file, shot, câu thoại, tham số). Mọi hợp đồng
  giao việc sau đó liệt kê mục đã khóa là chỉ đọc. Không tạo lại ảnh/clip đã khóa, kể cả khi "tiện tay".
- G3 tối đa 2 vòng sửa; vòng thứ 3 phải hỏi người dùng có mở thêm ngân sách thời gian/ảnh không.

## 6. Sau mỗi khâu

1. Cập nhật EPISODE.md: `stage`, `gates`, `## Việc tiếp theo` (việc cụ thể, ai làm), thêm một hàng vào bảng
   `## Nhật ký`: `| YYYY-MM-DD | <khâu> | <kết quả ngắn, số ảnh/giây đã tiêu> | <giờ đẩy Drive> |`.
2. Đẩy lên Drive (mục 0): mọi file chữ đã đổi của tập và kinh thư, `ledger.csv` nếu có tạo ảnh/video, dòng của tập
   trong `TienDo_SanXuat`. **Không commit dữ liệu dự án vào repo** (`projects/`, `out/` bị git bỏ qua).
   Container bị thu hồi khi rảnh: chưa đẩy là mất.
3. Chỉ khi bạn sửa lõi (công cụ, skill, style pack, mẫu) mới commit + push repo, tách khỏi dữ liệu dự án.
4. **Đóng phiên dài** (phiên local nhiều giờ/ngày trên máy chủ lab, hoặc trước khi giao tập cho phiên khác):
   - viết `<tập>/HANDOFF.md` theo `templates/episode/HANDOFF.md` (trạng thái máy và dịch vụ, quyết định của chủ lab
     nguyên văn, việc dở theo hạng mục kèm lệnh chạy tiếp, số đo, việc tay của chủ lab, quyết định chờ, issue liên quan,
     repo và Drive); bản cũ đổi tên thành `HANDOFF_<YYYY-MM-DD>.md` (ngày của bản cũ), không ghi đè;
   - `python3 tools/drive_sync.py plan projects/<project> --state` và đẩy mọi file nó liệt kê (cả hai HANDOFF);
   - gói thư mục làm việc đã đổi (`drive_sync.py pack`, mục 0) rồi `plan --include-out out/<project>` đẩy các zip và
     media chưa lưu.

## 7. Lưu media lên Drive

**Ngay khi tạo xong, chưa duyệt (mọi phiên, bắt buộc ở phiên cloud):** bản nháp, bản cuối và file khác trong `renders/`,
lời bình `vo/` (trừ `_stale/`), âm thanh `audio/` → `04_SanXuat/ep<NN>-<slug>/_ChuaDuyet/` (`vo/`, `audio/` giữ thư mục
con), theo đúng `drive_sync.py plan … --include-out out/<project>` rồi `record`. Agent tạo ra chúng (`film-compositor`,
`film-narrator`) báo đạo diễn ngay khi xong để đẩy, không chờ hết khâu. `status.py` dòng `UNSAVED media: none` = đã lên
Drive hết. Khi người dùng duyệt: bản nháp → `update_file` (ID trong `.pushed.log`) `parentId` = thư mục ngày
`04_SanXuat/ep<NN>-<slug>/<YYYY-MM-DD>/`, bản cuối → `05_ThanhPham/ep<NN>-<slug>/` (chuyển, không tải lại; `plan` in
sẵn đích ở dòng `note`); `vo/`, `audio/` ở lại `_ChuaDuyet/` (nguyên liệu, tiếng đã nằm trong bản cuối).

Gói shot và ảnh khóa chỉ sau khi người dùng duyệt (G2 cho ảnh khóa và shot mẫu, sau khâu 5/6 cho từng shot):
1. `python3 tools/bundle.py out/<project>/ep<NN> --shot s03` → `out/<project>/ep<NN>/bundles/ep<NN>_s03_<YYYYMMDD>.zip`
   (lớp, clip, dòng `prompts.csv` và `anchors.json` của shot; tập `blender`: `renders3d/s03*/` gồm `beauty.mp4` +
   `render.json` + khung `_keys`, không chuỗi PNG; G2 thêm `--with-turntables`; `blender-method.md` §3). Lệnh in sẵn
   tham chiếu `sha256:<hex>:<đường dẫn>`. Khôi phục: kéo zip về, giải nén trong `out/<project>/ep<NN>/` (file về đúng chỗ).
2. Tải lên Drive `ClaudeFilmLab/<ProjectName>/04_SanXuat/ep<NN>-<slug>/<YYYY-MM-DD>/` (tạo thư mục ngày nếu chưa có,
   ghi ID vào `PROJECT.md`) bằng `create_file` với tham chiếu đó; người dùng duyệt từng lần tải. Bản nháp và bản
   cuối đã nằm trong `_ChuaDuyet/`: duyệt xong chỉ chuyển (đoạn trên).
   Ảnh khóa nhân vật/bối cảnh duyệt ở G2 → `02_KinhThu/NhanVat/<c>/`, `02_KinhThu/BoiCanh/<l>/`.
   Model 3D vừa được duyệt (dòng `DUYỆT` trong `ASSETS.md`): `python3 tools/bundle.py out/<project> --asset <slug>` →
   `out/<project>/_packs/asset-<slug>_<bản>.zip` gồm đúng các file của dòng `DUYỆT` (`.blend`, LOD), turntable và
   motion test trong `renders3d/`, `NOTES.md`; `drive_sync.py plan --include-out` đẩy nó vào `02_KinhThu/NhanVat/<slug>/`
   như một mục. Dòng bị gạch (`~~DUYỆT…~~ RÚT LẠI`) không gói được.
3. Ghi `drive_link` và `approved=yes` vào `prompts.csv`, ghi Nhật ký, đẩy chữ (mục 0).

## 8. Không làm

- Không in, ghi log, đọc hay tìm API key; không yêu cầu người dùng dán khóa.
- Không gen thử ngoài yêu cầu; không dùng `--force`; ảnh pro/4K chỉ ở phiên chính qua `ark.py lambda-job prepare` → Invoke → `finish`.
- Không đặt file trạng thái tên `STATE.md` (tên đó của cinecode).
- Không làm lại mục đã khóa; không qua cổng thay người dùng.
- Không commit dữ liệu dự án vào repo; không xoá hay `trash_file` trên Drive (chuyển vào `99_LuuTru/`).
