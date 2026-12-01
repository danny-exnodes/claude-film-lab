# Luật quyết định kỹ thuật (thu hoạch V1)

Luật **chung** rút từ sản xuất V1 (2026-11-12 → 2026-12-01), mỗi luật đã được dùng/đo trên máy chủ lab (RTX 5070 Ti
16 GB, Blender 5.3, ComfyUI offline) – không phải ý tưởng chưa thử. Cách đọc nguồn và cách dùng: `docs/knowledge/README.md`.
Lỗi tương ứng: `docs/knowledge/failures.jsonl`; số đo: `docs/knowledge/benchmarks-v1.md`.

Mỗi luật: **mã** · luật · *Khi áp dụng* · *Bằng chứng* · *Nguồn*. Mã không đổi; luật bị thay ghi `(thay bởi R-…)`.

| Nhóm | Chủ đề | Số luật |
|---|---|---|
| `R-HT` | Hạ tầng: GPU, CUDA, Windows, đường dẫn, đĩa | 13 |
| `R-QT` | Quy trình, agent, duyệt, tải, giấy phép | 16 |
| `R-SV` | Sinh vật: ảnh → 3D, phôi, màu, giải phẫu | 13 |
| `R-RG` | Rig, chuyển động, lông, FX sinh vật | 11 |
| `R-AI` | Ảnh/video AI: Qwen-Image/Edit, H3, MoGe/DA3, SeedVR2 | 23 |
| `R-MQ` | Máy quay, đường bay, bố cục | 19 |
| `R-BC` | Bối cảnh: địa hình, DEM, nước, matte 2.5D | 40 |
| `R-RC` | Rải instance, LOD, Geometry Nodes | 11 |
| `R-KK` | Không khí, ánh sáng, sương | 9 |
| `R-RD` | Render, preset, ghép, grade, video dài | 35 |

## R-HT · Hạ tầng: GPU, CUDA, Windows, đường dẫn, đĩa

- **R-HT-01** Script pipeline Windows chạy bằng Python/Blender của Windows, không qua bash trong PATH (có thể là WSL, không thấy python/Blender); render/AI qua khoá tools/gpu_run.py.
  *Khi:* Viết script chạy trên máy Windows · *Bằng chứng:* Quy ước PIPELINE + lỗi #107 · *Nguồn:* FB/saban-pipeline/PIPELINE.md §đầu file
- **R-HT-02** Gom mỗi pha GPU vào MỘT lần giữ khoá (driver Python chạy Blender → qwen-edit → MoGe); lệnh con dùng lại khoá qua biến FILM_GPU_HELD, không xin khoá lồng nhau.
  *Khi:* Chuỗi nhiều bước GPU khi khoá bị agent khác giữ liên tục · *Bằng chứng:* Mỗi lần xin khoá chờ 3–5 phút; phase.py gom seed/round/compare · *Nguồn:* FB/saban-360/NOTES.md §Bai hoc van hanh
- **R-HT-03** Dòng 'HIPEW ... failed' trong log Cycles là cảnh báo vô hại khi thiết bị là OPTIX; không phải lỗi GPU.
  *Khi:* Đọc log render Cycles trên Windows/NVIDIA · *Bằng chứng:* Nhiều lần render OPTIX RTX 5070 Ti thành công kèm dòng này · *Nguồn:* FB/saban-dem/PROGRESS.md §Nhat ky 19:55 + §Buoc 4
- **R-HT-04** Device Cycles: bật mọi thiết bị khác CPU (d.use = d.type != 'CPU'), luôn bỏ chọn CPU để không chạy hybrid; log in danh sách thiết bị OPTIX để kiểm.
  *Khi:* Mọi script render Cycles headless · *Bằng chứng:* Log 'device OPTIX [RTX 5070 Ti ...]', tiến trình Blender dùng ~1 lõi CPU (4457 s CPU / 4124 s tường) · *Nguồn:* FB/saban-dem/FAST_PIPELINE.md §4.2 (a)
- **R-HT-05** Hàng đợi đoạn render: bỏ qua đoạn đã có mp4; dừng nhẹ bằng file STOP (xong đoạn đang chạy); tự dừng STOP-DISK khi ổ < 5 GB; ghi queue_status.csv (khung, phút GPU, s/khung, VRAM, util, khung nhảy luma); bản sửa lấy hậu tố _v mới nhất khi ghép.
  *Khi:* Chạy hàng chục đoạn render qua nhiều giờ · *Bằng chứng:* P6 36 đoạn chạy qua hàng đợi, vẽ lại TN_a/TN_b bằng p6_queue_redo.sh · *Nguồn:* FB/saban-map/NOTES.md §Theo doi / dung hang doi + Con lai P6
- **R-HT-06** Chạy song song 2 việc GPU chỉ khi qua đủ cổng: cả hai đều nhẹ (≤ 8 GB khai báo), VRAM trống ≥ khai + 3 GB, GPU < 83 °C; việc nặng chạy một mình; canh VRAM mỗi 15 s.
  *Khi:* Nhiều agent dùng chung 1 GPU 16 GB · *Bằng chứng:* Khe 2 --light chạy thật song song (hai job rig/nhẹ) không lỗi; test 16 pass (PR #116). · *Nguồn:* EP §Nhật ký 2026-11-30 (hạ tầng GPU/CPU, cá t3)
- **R-HT-07** Khi ổ đĩa hạn chế, mã hoá video theo đoạn trong lúc render (xoá PNG sau mỗi đoạn) hoặc render 720p; tránh giữ toàn bộ khung PNG 1080p.
  *Khi:* Render cú máy dài trên ổ ít chỗ · *Bằng chứng:* D: còn ~8,8 GB trong khi 1008 khung PNG 1080p cần ~8,4 GB. · *Nguồn:* TAP/HANDOFF.md §0
- **R-HT-08** TdrDelay: giá trị mặc định 2 s làm job GPU dài (H3 768p) bị reset driver; 60 s chữa được reset nhưng biến GPU treo thật thành BSOD. Cân nhắc 10–20 s; job H3 768p đặt --timeout 7200.
  *Khi:* Cấu hình Windows cho job GPU dài · *Bằng chứng:* Trước: nvlddmkm 153 + ComfyUI chết ở 1 608 s; sau TdrDelay 60: H3 768p chạy ổn cả ngày nhưng 2 BSOD khi P3-SAM treo GPU. · *Nguồn:* TAP/HANDOFF_2026-11-27.md §0, §1
- **R-HT-09** Render dài: giới hạn công suất GPU (nvidia-smi -pl 250, lệnh admin), chạy đêm, mỗi shot một lệnh dừng/chạy tiếp được; chỉ giữ mp4 + khung của shot đang dựng (PNG 1080p ~3–8 MB/khung).
  *Khi:* Render hàng chục giờ GPU trên máy trạm · *Bằng chứng:* Kế hoạch được duyệt G1 2026-11-26 (giới hạn 250 W); 12 528 khung PNG ~40 GB nếu giữ hết. · *Nguồn:* TAP/review/ke-hoach-blender.md §5–6
- **R-HT-10** Mọi render ảnh/video chạy GPU (Cycles OptiX đặt tường minh, EEVEE cho xem trước); lỗi GPU/driver thì dừng, gom bằng chứng, tìm nguyên nhân – không lùi về CPU
  *Khi:* mọi lệnh Blender/ComfyUI có render · *Bằng chứng:* CPU sa bàn ~1 h 20/lần vs OptiX ~12 phút; sự cố CPU giữ khoá chặn 4 agent · *Nguồn:* MEM:gpu-render-no-cpu-fallback; #115
- **R-HT-11** Một việc GPU nặng một lúc qua `tools/gpu_run.py`; việc CPU (bake sim, skin, encode) làm ngoài khoá; hết `--wait` thì báo và dừng, không xếp lại
  *Khi:* máy 16 GB VRAM dùng chung nhiều agent · *Bằng chứng:* job đói khoá ~1 h (#90); job trùng và xếp lại vòng lặp · *Nguồn:* #90; MEM:deadline-stop-rules
- **R-HT-12** Mọi đường dẫn đầu ra tuyệt đối trên ổ dữ liệu; không để đầu ra/tạm của job dài trên ổ hệ thống
  *Khi:* mọi script/agent chạy Blender/Comfy trên Windows · *Bằng chứng:* 4 lần ghi nhầm `C:\out`; ổ C chật · *Nguồn:* #99; MEM:check-local-before-download
- **R-HT-13** Môi trường model 3D ngoài Comfy phải có CUDA build ≥ mức GPU cần (sm_120 cần CUDA ≥ 12.8), không trộn hai major CUDA trong một env; thử khói nhỏ có canh giờ trước
  *Khi:* cài/chạy extension CUDA (spconv, flash_attn, …) · *Bằng chứng:* 2 BSOD với spconv cu126 trên sm_120 · *Nguồn:* #102; tools/cuda_check.py

## R-QT · Quy trình, agent, duyệt, tải, giấy phép

- **R-QT-01** Chỉnh nhanh look/camera bằng Blender MCP trên một phiên GUI riêng (Workbench ~1,3 s/ảnh), nhưng render cuối luôn qua gpu_run.
  *Khi:* Look-dev tương tác trong cảnh lớn · *Bằng chứng:* MCP cổng 9884 dùng kiểm mép S1 (Workbench) ở P1 · *Nguồn:* FB/saban-map/NOTES.md §.blend P1 cho GUI chu lab
- **R-QT-02** Credit bắt buộc khi dùng Copernicus DEM GLO-30: 'Produced using Copernicus WorldDEM-30 (c) DLR e.V. 2010-2014 and (c) Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.'; WorldCover CC BY 4.0 cần ghi credit; lưu credit trong JSON và scene['credit'] của .blend.
  *Khi:* Mọi sản phẩm dùng DEM Copernicus/WorldCover · *Bằng chứng:* Ghi ở sheet, map_v02.json, .blend · *Nguồn:* FB/saban-map/NOTES.md §Nguon va giay phep
- **R-QT-03** Tải asset CC0 qua tools/assets.py fetch (ghi ASSETS_MANIFEST.csv) sau khi hỏi; Sketchfab/Fab cần đăng nhập → không dùng; không có asset tháp karst CC0.
  *Khi:* Cần texture/model scan miễn phí cho môi trường · *Bằng chứng:* v1.3 tải ~265 MB Poly Haven/ambientCG · *Nguồn:* FB/saban-v13/NOTES.md §Nguon va giay phep + PROGRESS.md Asset free
- **R-QT-04** Bộ lọc xói mòn tự viết theo ý tưởng runevision 'Fast and Gorgeous Erosion Filter' (mã gốc MPL-2.0 không chép) – nếu đưa vào repo phải ghi THIRD_PARTY.md.
  *Khi:* Đưa erosion_filter.py vào lõi · *Bằng chứng:* Ghi chú giấy phép v1.2 · *Nguồn:* FB/saban-v12/NOTES.md §Nguon va giay phep
- **R-QT-05** Look-dev bố cục bằng Blender MCP (EEVEE 960×540 1–5 s/ảnh), gom các lượt Cycles nháp 960×540 32 spp trong một lần giữ khoá, rồi một lần render cuối 1920×1080 96 spp.
  *Khi:* Làm style frame/still cảnh · *Bằng chứng:* r2: 7 lượt nháp ~10 phút + render cuối ~3,7 phút, GPU ~16 phút · *Nguồn:* OUT/style-frames/STYLE-FRAMES.md §Lam lai r2
- **R-QT-06** Ảnh tham chiếu có bản quyền (khung phim/TV) chỉ dùng làm chuẩn tinh thần, góc máy, ánh sáng; không đưa vào AI làm --ref/img2img, không đưa vào phim.
  *Khi:* Chủ dự án gửi ảnh chụp màn hình phim làm tham chiếu · *Bằng chứng:* Quy tắc áp dụng cho REF_final_look · *Nguồn:* FB/saban-dem/REF_final_look.md
- **R-QT-07** Thư viện SFX dùng thương mại: Kenney/OpenGameArt CC0 dùng tự do; Sonniss #GameAudioGDC royalty-free nhưng cấm phát lại file thô (chỉ trong video đã mix, không đưa wav lên review/Drive); bỏ nguồn giấy phép từng file (Mixkit); ghi _credits.jsonl.
  *Khi:* Tải âm thanh tiếng động · *Bằng chứng:* Tải 1,19 GB / 573 file, 80 dòng credit. · *Nguồn:* EP §Nhật ký 2026-11-30 (SFX)
- **R-QT-08** Cận deadline: mọi hợp đồng agent có luật dừng (trần giờ, ≤ 2 vòng sửa, gpu_run --wait 3600 không xếp lại); dùng lại công thức style frame đã duyệt thay vì thử công nghệ mới; không sửa model đã 'tạm chốt'.
  *Khi:* Giai đoạn cuối trước hạn · *Bằng chứng:* Quyết định đạo diễn 2026-11-30 khi người duyệt báo 'cận deadline, gấp'; sa bàn toàn tuyến xong 36/36 đoạn 0 FAIL sáng 2026-12-01. · *Nguồn:* EP §Nhật ký 2026-11-30 (quyết định đạo diễn)
- **R-QT-09** Blender MCP cần GUI mở với --online-mode (add-on nghe 127.0.0.1:<port>); khởi động lại Claude Code để nạp công cụ mcp__blender__*; client tạm mcpcall.py khi chưa nạp.
  *Khi:* Dùng Blender MCP trên Windows · *Bằng chứng:* GUI mở bằng double-click không có MCP; GUI --online-mode nghe 9876. · *Nguồn:* TAP/HANDOFF.md §0; EPISODE.md 2026-11-30
- **R-QT-10** Không kéo đè bản local bằng bản Drive cũ hơn: so modifiedTime trước khi drive_sync.py save; đẩy thư mục làm việc lớn bằng gói (chờ #85), không đẩy từng file.
  *Khi:* Đồng bộ Drive phiên local · *Bằng chứng:* ~3 000 file làm việc + 107 file vo/audio chưa lên Drive tại 2026-11-27. · *Nguồn:* TAP/HANDOFF_2026-11-27.md §4
- **R-QT-11** Model dựng từ phôi Hunyuan3D 2.1 phải ghi credit Tencent Hunyuan 3D 2.1 Community License và không phát hành/khai thác tại EU, Anh, Hàn Quốc; Qwen-Image theo giấy phép model (xác nhận trước phát hành); ảnh sách tranh có bản quyền không đưa vào AI.
  *Khi:* Đưa model AI-3D vào phim phát hành · *Bằng chứng:* Điều khoản giấy phép ghi trong ASSETS.md; credit bắt buộc cho publish.md. · *Nguồn:* TAP/ASSETS.md §Credit bắt buộc
- **R-QT-12** Luật đội nhiều agent dựng model Blender song song: mỗi agent thư mục script riêng, module chung chỉ import đọc; model = một collection PascalCase, gốc (0,0,0), đứng trên z = 0, đơn vị mét, tỉ lệ thật, xương tên rõ (spine, neck, head, jaw, legs); turntable 4 khung chuẩn (trước, 3/4, bên, cận đầu) + mp4; NOTES.md ghi nguồn vs diễn giải, asset đã dùng, số đa giác, s/khung, điểm yếu; tự soi still ≥ 2 vòng trước turntable.
  *Khi:* Giao nhiều agent dựng model song song · *Bằng chứng:* TEAM.md áp cho đội 5 agent 2026-11-26. · *Nguồn:* FB/TEAM.md
- **R-QT-13** Trước khi tải app/model: tìm thứ đã cài trên máy, báo dung lượng, chỉ tải khi được đồng ý; model vào thư mục model dùng chung của Comfy, đăng ký lock, tải bằng `comfy.py models --fetch`
  *Khi:* mọi lần cần model/công cụ mới · *Bằng chứng:* tải nhầm 31 GB khi máy đã có ComfyUI + H3 · *Nguồn:* MEM:check-local-before-download; #75
- **R-QT-14** Ưu tiên nguồn có sẵn (DEM thật, asset CC0, kit đã tải, thư viện node đi kèm Blender, kho mẫu mã nguồn mở có giấy phép thương mại) trước khi tự sinh bằng thủ tục
  *Khi:* dựng bối cảnh, asset, rig, groom · *Bằng chứng:* nhiều vòng dựng thủ tục tốn thời gian/tokens; DEM thật được duyệt ngay · *Nguồn:* MEM:beauty-speed-over-fidelity; MEM:blender-asset-strategy
- **R-QT-15** Sau mọi mốc DONE: kiểm đầu ra tồn tại, không rỗng, đếm khung, xem bằng mắt trước khi báo
  *Khi:* mọi job sinh media · *Bằng chứng:* FINISH_DONE với mp4 rỗng · *Nguồn:* MEM:deadline-stop-rules
- **R-QT-16** Agent không có MCP thì chạy Blender headless; phiên chính đưa kết quả vào GUI bằng file xem riêng (mỗi view một .blend), không ghi đè file sản xuất; MCP dùng cho soi/look/camera, script cho render sản xuất
  *Khi:* làm việc Blender có người duyệt theo dõi · *Bằng chứng:* MCP ~2 s/lệnh nhỏ, Workbench ~1,3 s/ảnh; một lệnh MCP tối đa 300 s · *Nguồn:* MEM:show-work-in-blender-gui; MEM:use-mcp-where-it-fits

## R-SV · Sinh vật: ảnh → 3D, phôi, màu, giải phẫu

- **R-SV-01** Không có model 3D sẵn → concept Qwen-Image local (nền xám nhạt, đủ thân) → tách nền thành nền trắng trơn → Hunyuan3D 2.1 octree 512, 40 bước → decimate (~1,18 M → 151k tam giác), xoay trục, scale, vật liệu procedural (bỏ texture phôi); ghi giấy phép Hunyuan 3D 2.1 Community License vào ASSETS.md.
  *Khi:* Cần đạo cụ phụ (thuyền, vật thể) cho cảnh mà không có asset · *Bằng chứng:* Phôi 1 177 474 tam giác, 192 s GPU; concept ~135 s/ảnh 1328×1328 · *Nguồn:* FB/saban-dem/NOTES.md §Thuyen buom go
- **R-SV-02** Kiểm sinh vật đặt trong cảnh: tính số giây trong cửa sổ lời bình mà sinh vật nằm trong khung (/ndx/,/ndy/ < 0,85), không bị địa hình/tán che, cao khung ≥ 2 %/≥ 5 %; chân so đất ±0,06 m; Workbench 960×540 ~1 s/khung qua gpu_run --light.
  *Khi:* Neo sinh vật dọc đường bay dài · *Bằng chứng:* Bảng p4_table: đa số đạt ≥ 5 %; vài con ≤ 3 % được đạo diễn chấp nhận · *Nguồn:* FB/saban-map/NOTES.md §P4 Kiem khung + Bang xuat hien
- **R-SV-03** Ảnh vào TRELLIS.2 cho sinh vật thân dài phải nhìn NGANG toàn thân (Qwen-Edit đổi góc trước) để giữ tỉ lệ thân/đầu; nếu mặt bản mới kém thì ghép đầu từ phôi cũ.
  *Khi:* Phôi 3D sinh vật dạng rồng/rắn · *Bằng chứng:* t2 (ảnh 3/4) thân ngắn co cụm, đầu to; t3 ảnh ngang: thân/đầu 1,22 → 3,27, đuôi duỗi dài – nhưng mặt t3 kém t2. · *Nguồn:* EP §Nhật ký 2026-11-30 (sinh vật thân rắn t3)
- **R-SV-04** Phôi 3D xấu thường do ảnh vào (concept) xấu: sửa concept/ảnh nền trắng trước, không sửa phôi.
  *Khi:* Phôi TRELLIS/Hunyuan không đạt · *Bằng chứng:* Một con thú có phôi xấu: nguyên nhân xác định là ảnh concept đầu vào không đạt; concept mới được duyệt cho phôi tốt. · *Nguồn:* EP §Nhật ký 2026-11-30
- **R-SV-05** Mặt người trên thân thú dễ 'rùng rợn': giữ xa/ngược sáng, chỉ cận khi turntable đạt; tranh cổ hiếm khi vẽ đủ chi tiết đếm được → theo chữ kinh văn.
  *Khi:* Thiết kế sinh vật lai người–thú · *Bằng chứng:* Rủi ro ghi trong kế hoạch; sau đó mặt hai sinh vật chim 'như mặt nạ' phải bù bằng Qwen-Edit khung khoá. · *Nguồn:* TAP/review/ke-hoach-blender.md §6; EPISODE.md 2026-11-26
- **R-SV-06** Sinh vật chính phải qua vòng nghiên cứu hình tượng + concept 2D được duyệt trước khi dựng 3D; ảnh tham chiếu có bản quyền chỉ lấy tinh thần, vào concept qua mô tả chữ (model text-to-image chỉ nhận chữ).
  *Khi:* Thiết kế sinh vật thần thoại · *Bằng chứng:* Model dựng thẳng không concept bị bác; sau quy trình concept → duyệt 7 sinh vật trong 1 ngày (2026-11-26). · *Nguồn:* EP §Ghi chú người dùng 2026-11-26
- **R-SV-07** Ảnh dùng cho hình học (MoGe, DA3, Hunyuan, TRELLIS) phải trong, sáng đều, tương phản cao, không sương/khói/tia nắng/mây thấp; không khí thêm sau thành lớp riêng
  *Khi:* tạo ảnh đầu vào cho image-to-3D/độ sâu · *Bằng chứng:* clean plate cho lưới sắc gấp 2 và kéo dãn texture ít hơn 21 % · *Nguồn:* MEM:clean-plate-geometry; tools/env/plate.py; EP §Nhật ký 2026-11-27 (môi trường 360, sa bàn v0)
- **R-SV-08** Phôi image-to-3D là điêu khắc chính: chỉ xoá mảnh rời, vá lỗ, sửa non-manifold; không remesh/opening làm mịn; bộ phận chuyển động riêng cắt ra nhưng giữ hình
  *Khi:* sinh vật từ Hunyuan3D/TRELLIS.2 · *Bằng chứng:* bản remesh+opening bị chê 'như robot'; phôi gốc được khen khớp concept · *Nguồn:* MEM:creature-phoi-first; #97
- **R-SV-09** TRELLIS.2 cho sinh vật có phần mỏng và màu (cánh, vây); Hunyuan3D cho khối đặc (đá, tháp, thú đứng)
  *Khi:* chọn model image-to-3D · *Bằng chứng:* Hunyuan mất cánh xoè (IoU 0,33); TRELLIS cho mesh + màu tốt hơn rõ, 15–53 s/con · *Nguồn:* AUDIT:harvest-creature.md §1 #6; MEM:clean-plate-geometry; EP §Nhật ký 2026-11-30 (R&D B)
- **R-SV-10** Image-to-3D: chạy 2–4 seed preset nhanh để chọn, rồi chạy preset chi tiết cho seed được chọn
  *Khi:* Hunyuan3D std 38–43 s vs hi 173–183 s · *Bằng chứng:* các seed cùng dáng, khác chi tiết; sau giảm 200k mặt khác biệt std/hi nhỏ ở trung cảnh · *Nguồn:* FB/hunyuan3d/README.md
- **R-SV-11** Chi tiết đếm được (số sừng/nhánh gạc, số chân, vị trí mắt) theo bản thiết kế, không theo mesh AI; dựng trong 3D khi mesh sai
  *Khi:* sau image-to-3D, trước rig · *Bằng chứng:* gạc mất nhánh, Qwen-Edit không đổi được số chân/sừng · *Nguồn:* FB/hunyuan3d/README.md §Rủi ro; MEM:local-ai-tools; EP §Sinh vật của tập 2026-11-26
- **R-SV-12** Sinh vật dài: ảnh vào nhìn ngang đủ thân, thân duỗi, chân tách khỏi thân, không cắt mép
  *Khi:* ảnh đầu vào image-to-3D cho rắn/rồng/cá · *Bằng chứng:* ảnh 'duỗi' cho mesh 1 mảnh, trùng bóng 0,99; đuôi cuộn chạm đất xấu cho rig · *Nguồn:* FB/hunyuan3d/README.md §Quy trình
- **R-SV-13** Đo màu sRGB của từng phôi TRELLIS.2 trước khi giải mã (mức lệch không đều giữa các con)
  *Khi:* bake/texture từ màu đỉnh TRELLIS.2 · *Bằng chứng:* ba con t3 phải sửa sRGB hai lần với mức khác nhau · *Nguồn:* FB/rig-thu/rq_colordiag.py; FB/te-t3/te3_10_tex_v02.py

## R-RG · Rig, chuyển động, lông, FX sinh vật

- **R-RG-01** Rig thẳng lên phôi Hunyuan hi (không remesh): tách vùng tóc/râu/túm đuôi theo khoảng cách tới lõi (không đổi hình), xương sống B-spline, chân IK, xương tóc lò xo; kiểm trượt chân và góc gập sống.
  *Khi:* Sinh vật thân dài có phôi AI chi tiết tốt · *Bằng chứng:* Phôi 737 k tam giác, rig 140 xương (29 sống B-spline, 4 chân IK, 57 xương tóc), 4 action, trượt chân 0 mm, gập sống ≤ 6,7°, không rách; ~12 phút GPU. · *Nguồn:* EP §Nhật ký 2026-11-27 (sinh vật thân rắn p1)
- **R-RG-02** Cánh gập bằng xương (không shape key) để giảm méo texture chiếu.
  *Khi:* Chim có texture chiếu/bake nhiều góc · *Bằng chứng:* Gập hẳn: vùng giãn > 1,6× giảm từ 25 % xuống 6,7 %. · *Nguồn:* EP §Nhật ký 2026-11-27 (sinh vật chim p2)
- **R-RG-03** Duyệt chuyển động sinh vật bằng một file .blend xem riêng: nhiều bản sao model xếp hàng, mỗi bản một action (lặp cho chu kỳ), viewport Material Preview; mỗi cảnh xem một file riêng (không gộp nhiều cảnh xem vào một file).
  *Khi:* Trình người duyệt duyệt rig/action · *Bằng chứng:* Cảnh xem 5 action chim được duyệt 'quá tuyệt vời'; gộp 2 cảnh xem cùng file gây nhầm. · *Nguồn:* EP §Nhật ký 2026-11-30 (GUI xem)
- **R-RG-04** Lửa/khói gần máy phải là thể tích trong renderer 3D; hiệu ứng 2D phủ ở compose chỉ cho tàn lửa và khói xa (2D phủ lên render Cycles trông dẹt ở cận). Thở, chớp mắt, lá lay, nước làm trong Blender (rig/mô phỏng), không bằng hiệu ứng compose.
  *Khi:* Phân chia việc giữa Blender và compositor · *Bằng chứng:* Quy ước chuyển shot list sang Blender 2026-11-26. · *Nguồn:* TAP/review/shotlist-blender-changes.md §Đổi chung
- **R-RG-05** Sinh vật thân dài (rắn/rồng) đi không trượt: đầu chạy theo đường cong 3D tham số hoá theo độ dài cung; mỗi xương sống đặt tại vị trí cung của đầu trừ khoảng cách nghỉ của xương; khung tối thiểu xoắn (rotation-minimising frame) + nghiêng theo độ cong; tốc độ đổi mượt.
  *Khi:* Rig/animation rồng, rắn, cá chình bay/bơi theo đường · *Bằng chứng:* Demo v1/v2 (96 xương sống, 20–48 m/s) được duyệt làm chuẩn chuyển động. · *Nguồn:* PRJ/demo-chuc-long/DESIGN.md §3; demo-chuc-long-v2/DESIGN.md §5; q01-t03/EPISODE.md 2026-11-27
- **R-RG-06** Hướng đầu sinh vật thân dài: tính look-at trong không gian thế giới với trục lên Z (giới hạn ngẩng/cúi 30°) rồi đổi về khung của đường đi; trục lên của thân bám Z thế giới (làm mượt) + nghiêng nhẹ theo độ cong → đầu không bao giờ lật khi thân nghiêng uốn vòng.
  *Khi:* Sinh vật thân dài vừa bay vòng vừa nhìn mục tiêu · *Bằng chứng:* Demo v2 sửa lật đầu; được chọn làm chuẩn chuyển động. · *Nguồn:* PRJ/demo-chuc-long-v2/DESIGN.md §5
- **R-RG-07** Chân của sinh vật thân dài: mỗi chân chuỗi xương cánh tay–cẳng–bàn–từng đốt ngón (17 xương/chân), xương gốc gắn vào xương sống tại vị trí chân để chân đi theo thân; các tư thế (thu, vươn, xoè, quặp, cào) trộn theo trọng số từng khung; chân sau thu sát thân khi bay.
  *Khi:* Rồng có chân bay theo đường cong · *Bằng chứng:* Demo v2 (legs.py) – chuẩn chuyển động người duyệt chọn. · *Nguồn:* PRJ/demo-chuc-long-v2/DESIGN.md §5
- **R-RG-08** Cánh chim lớn thủ tục: chu kỳ đập bất đối xứng (đập xuống nhanh hơn), vai nâng/hạ, cánh quét trước/sau, xoắn, khuỷu và cổ tay gập khi đập lên, lông sơ cấp mỗi chiếc một xương xoè khi đập xuống khép khi đập lên; trộn tư thế bay vỗ/gập bổ nhào/xoè phanh/vỗ giữ thăng bằng/vùng vẫy.
  *Khi:* Rig cánh chim bay · *Bằng chứng:* demo sinh vật dài v1/v2 (10 lông sơ cấp mỗi chiếc một xương, 18 thứ cấp). · *Nguồn:* PRJ/demo-chuc-long/DESIGN.md §1, §3
- **R-RG-09** Hệ hạt VFX (than, tia lửa, lông bứt, xoáy gió) viết trong Geometry Nodes như hàm thuần của thời gian cảnh từ dữ liệu sinh (vị trí, vận tốc, thời điểm sinh): không cache, render khung nào trước cũng được, số điểm không đổi nên motion blur an toàn.
  *Khi:* VFX hạt cho render Cycles chia khung/chạy tiếp · *Bằng chứng:* Demo v1/v2: 1 300–3 700 hạt mỗi hệ, 520–560 tấm lông, render ổn định. · *Nguồn:* PRJ/demo-chuc-long/DESIGN.md §4; demo-chuc-long-v2/DESIGN.md §6
- **R-RG-10** Rig sinh vật phải giải phẫu và có clip thử chuyển động trước khi vào shot: cánh vai–khuỷu–cổ tay, chân IK không trượt (đo), thân rắn cong liên tục, chuyển động phụ trễ và tắt dần, F-curve Bezier có ease (0 LINEAR); 'đơn giản hoá' chỉ bề mặt
  *Khi:* mọi sinh vật chính · *Bằng chứng:* trượt chân 0,001 mm, 0 key LINEAR ở bản được duyệt; bản gãy khúc 96 xương bị bác · *Nguồn:* MEM:blender-motion-quality-bar; #86; EP §Sinh vật của tập 2026-11-27; §Nhật ký m1
- **R-RG-11** Sinh vật dài di chuyển theo đường: đặt khớp theo độ dài cung trên đường mượt (centripetal + giới hạn cong ≥ ~3 lần bán kính thân), roll vận chuyển song song, sóng xây vào đường
  *Khi:* rắn, rồng, cá dài bay/bơi · *Bằng chứng:* sửa gốc lỗi gập khúc; da 96–120 xương mượt tới bán kính cong ~3 bán kính thân · *Nguồn:* FB/than-long-v3/bodypath.py; FB/rig-thuy/motion.py

## R-AI · Ảnh/video AI: Qwen-Image/Edit, H3, MoGe/DA3, SeedVR2

- **R-AI-01** Qwen-Edit từ ảnh cảnh có sẵn sang 'mô hình đất sét' (xoá cây/nhà/ruộng, tô lòng sông xanh đậm phẳng để tách mask) giữ được cấu trúc; là dạng duy nhất trong 3 dạng (đất sét xiên / hillshade / heightmap xám) cho tháp dốc thật qua MoGe.
  *Khi:* Lấy địa hình thô từ ảnh AI (khi không có DEM) · *Bằng chứng:* 26–35 s/ảnh; heightfield 3 km cao max 308 m, dốc p90 56°; hillshade/heightmap edit cho gai 790 m hoặc mesa · *Nguồn:* FB/saban-v1/NOTES.md §Dieu da hoc 1 + PROGRESS.md §Da xong 1
- **R-AI-02** Đầu ra MoGe có thang nhỏ hơn mét ~1000–1800 lần: luôn căn affine theo depth render đã biết (hoặc mặt phẳng); dùng moge_wf.py persp --fov <fov ngang camera> (force_projection).
  *Khi:* Dùng MoGe lấy hình học từ ảnh có camera đã biết · *Bằng chứng:* v1: s = 1786, t = 47, RMS dư 32 m · *Nguồn:* FB/saban-360/NOTES.md §Bai hoc van hanh + PROGRESS.md
- **R-AI-03** Workflow ComfyUI gọi qua API chỉ dùng node core: kiểm python_module của từng class, từ chối comfy_api_nodes (trả tiền); đo thời gian/VRAM; ghi ledger.
  *Khi:* Script R&D gọi ComfyUI ngoài comfy.py run · *Bằng chứng:* geo_run.py chạy MoGe/DA3 18 lần, ledger đủ · *Nguồn:* FB/geometry-test/PROGRESS.md §Script
- **R-AI-04** Kit asset từ AI: Qwen-Image turbo plate (~10 s) → Qwen-Edit Lightning 8 cut-out nền trắng (~25 s), chạy 2 pha (mọi plate rồi mọi cut) để khỏi đổi model; cắt + đệm vuông trắng 80 % (hunyuan3d từ chối vật chạm mép) → Hunyuan3D (núi octree 512/40 bước ~3 phút; đá 256/30) → prep_mesh (dọn vụn, vá lỗ, màu đỉnh, LOD0 ≤ 400k, LOD1 40k voxel remesh + collapse, vật liệu CC0 triplanar).
  *Khi:* Sinh bộ đạo cụ/đá/núi cho môi trường · *Bằng chứng:* 24 ảnh vào đạt, nền trắng sạch · *Nguồn:* FB/asset-kit/PROGRESS.md §Quy trinh
- **R-AI-05** Prompt plate núi nền trắng: '...rising from a thick flat sea of white clouds that fills the whole lower half..., the sky above is plain pure white, high-key, realistic photograph, no sun' + negative (tower, castle, cartoon), 1664×928, 30 bước, cfg 2,5; concept hero: 'isolated on a plain pure white background, complete object fully visible with wide white margins, soft even studio lighting'.
  *Khi:* Sinh plate/concept cho matte và Hunyuan3D bằng Qwen-Image · *Bằng chứng:* Plate đã dùng cho bối cảnh được duyệt · *Nguồn:* FB/dan-te/LOCATION-RECIPE.md §2 Prompt plate
- **R-AI-06** Biến thể clean plate cùng bố cục: giữ seed cũ với prompt t2i clean (gần bố cục); Qwen-Edit 'remove haze/sun' trên ảnh cũ cho chất lượng kém hơn t2i (gradient 0,0174 vs 0,0339).
  *Khi:* Cần ảnh sạch giữ bố cục ảnh đã duyệt · *Bằng chứng:* Bảng MoGe-3: clean qua Qwen-Edit gradient 0,0174, tương phản 0,050 · *Nguồn:* OUT/env360-test/CLEAN-PLATE.md §Bien the + So do
- **R-AI-07** Toàn cảnh 360 từ AI: t2i 2:1 KHÔNG phải equirect (mép lệch 7,5–8,7 lần bước cột, cực không hội tụ, chỉ ~120° ngang); dùng outpaint Qwen-Edit từ 1 ảnh clean, view 1024 px FOV 90, chỉ ghi đè vùng chưa biết (khôi phục điểm ảnh gốc sai khác 0,2/255): vòng ngang xong sau 6 view, cực cần thêm 10 view.
  *Khi:* Cần nền xa 360/HDRI từ ảnh AI · *Bằng chứng:* Vòng ngang 360° liền sau 6 view · *Nguồn:* OUT/env360-test/PROCESS.md §Ket luan thang 3
- **R-AI-08** Mesh MoGe d2 cắt ở độ sâu nhảy (thr 0,04) tạo dải lỗ 4–10 px dọc mọi đường viền (~10 % sẵn có); dùng d1 và thr 0,10–0,15 hoặc lấp lỗ.
  *Khi:* Dùng mesh MoGe làm nền 2.5D có camera di chuyển · *Bằng chứng:* Toàn cảnh a3501: 10 % lỗ có sẵn ở dịch 5 m · *Nguồn:* OUT/env360-test/PROCESS.md §Do thuc te
- **R-AI-09** SeedVR2 4K: chunk thời gian 9 khung, overlap 1 latent; chia clip thành đoạn 48 khung (192 khung 4K float32 ~19 GB mỗi bản sao RAM); SeedVR2 TỰ VẼ thêm chi tiết (vân gỗ, đá, lá) hợp lý nhưng không phải dữ liệu thật.
  *Khi:* Upscale clip render lên 4K bằng SeedVR2 local · *Bằng chứng:* chunk 9 = 10,6 s/khung vs chunk 21 = 13 s/khung · *Nguồn:* FB/saban-dem/PROGRESS.md §Buoc 5b §2
- **R-AI-10** Ước tính thời gian H3 của comfy.py có thể thấp ~1,5× với clip dài (192 khung); xếp lịch GPU theo số đo thực.
  *Khi:* Lập lịch clip H3 dài · *Bằng chứng:* Ước 18,1 phút, thực 26,7 phút · *Nguồn:* FB/saban-dem/PROGRESS.md §Buoc 5b §1
- **R-AI-11** Shot cận đầu/mặt sinh vật: H3 r2v với ảnh ref đã cắt đúng cỡ cảnh mong muốn (khung ra đúng nhờ ref cận); clip có đuôi dài cần một nguồn hình đuôi duy nhất trong các ref; mọi ref phải khớp thiết kế đã duyệt (cắt bỏ chi tiết lệch trước).
  *Khi:* Dùng H3 thuần (không model 3D) cho shot cận · *Bằng chứng:* Clip cận đầu 768p giữ thiết kế, không trôi, khung cận đúng; clip toàn thân ref lẫn lộn → đuôi đổi dạng giữa clip, khung ra toàn thân thay vì cận. · *Nguồn:* EP §Nhật ký 2026-11-27 (thử H3 thuần clip 1, 2)
- **R-AI-12** Không dùng nội suy video AI (H3 khung đầu/cuối) cho shot đã render đủ khung; upscale trực tiếp render Blender (SeedVR2 4K) + nội suy khung truyền thống nếu cần fps cao.
  *Khi:* Tăng chất lượng/fps cho flycam đã render · *Bằng chứng:* A (Blender → SeedVR2 3B 4K → 48 fps) giữ đúng hình, nét hơn rõ; B (H3 768p → SeedVR2 → 48 fps) đổi dáng buồm thuyền, đỉnh núi loang mảng. · *Nguồn:* EP §Nhật ký 2026-11-29 (bước 5b)
- **R-AI-13** Ý tưởng khung gốc thưa → video AI nối đoạn (FLF) chỉ ổn với drone chậm, hỏng ở FPV nhanh; ảnh sơ đồ đường bay đưa vào model sẽ bị vẽ vào phim; không tiết kiệm thời gian so với Cycles tối ưu. Ứng viên tốt hơn: depth animatic + H3 ControlNet Union.
  *Khi:* Cân nhắc thay render cuối bằng video AI · *Bằng chứng:* Nghiên cứu final-render-and-ai-keyframes.md (NVIDIA Blender→LTX, ComfyUI Kling FFLF). · *Nguồn:* EP §Nhật ký 2026-11-29 (nghiên cứu render cuối)
- **R-AI-14** H3 không dùng cho shot ngắn hơn dải huấn luyện (124–362 khung); shot ~3 s (73 khung) làm bằng rig Blender.
  *Khi:* Chọn shot cho MiniMax H3 · *Bằng chứng:* Kế hoạch đạo diễn bỏ H3 ở s10, s13 (3 s) vì dưới dải 124–362 khung. · *Nguồn:* TAP/review/ke-hoach-blender.md §2
- **R-AI-15** Độ dài clip H3 làm tròn lên lưới 17k+5 khung (73, 124, 158, 192 khung ở 24 fps = 3,04 / 5,17 / 6,58 / 8,00 s) rồi cắt về độ dài shot; mỗi ô ai_motion chỉ một cử động, cử động thứ hai đặt sẵn ở tư thế khung đầu Blender.
  *Khi:* Chuẩn bị keyframe cho MiniMax H3 · *Bằng chứng:* Bảng 12 shot H3 trong shotlist-blender-changes.md; ước ~12 phút GPU cho 5 s bản dùng. · *Nguồn:* TAP/review/shotlist-blender-changes.md §Shot dùng H3
- **R-AI-16** Cận mặt người/sinh vật có mặt nên tránh video AI (dễ méo mặt): dùng shape key mí + xương hàm trong Blender; nhiều con cùng khung cũng rủi ro – chạy nháp 480p trước, méo thì về rig.
  *Khi:* Chọn H3 hay rig Blender cho cử động · *Bằng chứng:* Quyết định ở shot list blender; về sau H3 r2v cận đầu chim giữ thiết kế tốt khi ref cắt cận (clip 2026-11-27). · *Nguồn:* TAP/review/shotlist-blender-changes.md
- **R-AI-17** Shot qua video AI: máy đứng (static) hoặc push-in rất chậm giúp clip ổn định hơn track/pan; nhiều con cùng khung → máy đứng; shot cận mới qua H3 phải có đường lùi (rig Blender) ghi sẵn.
  *Khi:* Đặt máy cho shot có ai_motion · *Bằng chứng:* DoP pass 2026-11-26 (duyệt): s41 đổi static, s60/s64 push-in vì an toàn cho H3. · *Nguồn:* TAP/review/dop-pass.md §Giữ nguyên, bảng s41/s60/s64; TAP/CAMERA-BIBLE.md §3
- **R-AI-18** Keyframe xuất cho video AI: 1344×768 cùng khung hình nhờ sensor fit ngang (không cắt), 32 sample, TẮT motion blur để bóng dáng rõ.
  *Khi:* Render khung đầu/cuối cho H3/video AI từ Blender · *Bằng chứng:* Demo v1/v2: ~13–30 s/khung keyframe. · *Nguồn:* PRJ/demo-chuc-long/DESIGN.md §6; demo-chuc-long-v2/DESIGN.md §7
- **R-AI-19** Khi Qwen-Edit sửa khung render, dùng mask giới hạn vùng (mặt/chủ thể) thay vì sửa toàn khung để tránh bịa chi tiết vào nền.
  *Khi:* Nâng chi tiết khung khoá render bằng Qwen-Image-Edit · *Bằng chứng:* Toàn khung d55/d70: bịa mặt trong sương; mask mặt d60: không bịa, H3 r2v v05 'đạt hơn hẳn v03'. · *Nguồn:* EP §Nhật ký 2026-11-27
- **R-AI-20** Shot bối cảnh rộng có parallax nhẹ: dùng lưới MoGe-3 từ ảnh thay matte phẳng; giới hạn máy orbit ≤ ±5° và dolly ≤ 8 %, sương 2D che lỗ.
  *Khi:* Matte painting cần chiều sâu thật · *Bằng chứng:* MoGe-3 đi ±5° + dolly 8 % sạch; ≥ 8° lộ lỗ sau vách. · *Nguồn:* EP §Nhật ký 2026-11-27 (MoGe vs DA3)
- **R-AI-21** Không dùng nội suy video AI để che lỗi rig
  *Khi:* shot sinh vật có chuyển động lớn · *Bằng chứng:* trần chất lượng do model Blender quyết định · *Nguồn:* MEM:blender-motion-quality-bar; AUDIT:harvest-creature.md §1 #10
- **R-AI-22** Qwen-Image-Edit chỉ cho khung khoá (2–3/shot) và ảnh tĩnh; không edit từng khung; không dùng concept làm ảnh tham chiếu chế độ full
  *Khi:* nâng chất render Blender bằng Qwen-Edit · *Bằng chứng:* MAD 6,5–8,1 ở denoise 1.0; ref full chép concept · *Nguồn:* FB/qwen-edit/README.md
- **R-AI-23** Khung khoá cùng shot: denoise 0,75–0,85, cùng seed/prompt/1 MP/Lightning; ảnh tĩnh đứng một mình: denoise 1.0 (40 bước không LoRA cho bản cuối)
  *Khi:* Qwen-Edit khung khoá trước nội suy H3 · *Bằng chứng:* 0,75 giữ hình (MAD 4,4–4,7); 1.0 sửa khối nhưng trôi · *Nguồn:* FB/qwen-edit/README.md §Quy trình

## R-MQ · Máy quay, đường bay, bố cục

- **R-MQ-01** Chọn camera still/điểm lặn bằng raycast CPU trên địa hình (96×54 tia mỗi ứng viên, ±38°): chấm điểm = (nửa khung có vách gần ≤ 400 m) × (1/3 bên kia mở 2,5 km) + ưu tiên hướng; loại khung nhìn thẳng vào sườn gần.
  *Khi:* Tìm góc máy kiểu style frame trên địa hình lớn · *Bằng chứng:* Điểm lặn v04 nhìn thẳng sườn 85 m → v05 chọn trong 259 ứng viên, điểm 0,65; still v07 compare ok với khung chuẩn. · *Nguồn:* FB/saban-map/NOTES.md §P2c Buoc 5b + Vong 2
- **R-MQ-02** Nâng đường bay chỉ theo z (max-filter + Gauss 2,5 s, lặp) giữ nguyên t/x/y/yaw/roll/tốc độ; giới hạn tốc độ nâng ≤ 4,2 m/s, gia tốc ≤ 0,54 m/s²; kiểm cách ngọn cây THẬT (dump instance) chứ không chỉ mô hình tán.
  *Khi:* Sửa đường bay xuyên tán mà giữ mốc lời bình · *Bằng chứng:* Cách tán v02 min −95,5 m (147 s vi phạm) → v03 min 7,9 m (0 s); cây thật 63 950: min 22,5 m · *Nguồn:* FB/saban-map/NOTES.md §P2c Buoc 1 + Kiem tan THAT
- **R-MQ-03** Cú máy liền rất dài: đường bay spine lưu .npz 24 fps mỗi khung (x y z yaw pitch roll lens v agl tod ev) + JSON (sự kiện, lịch sinh vật, biển mây, nhảy giờ, ước tính render + danh sách đoạn); ràng buộc cfg: roll ≤ 14°, a ngang ≤ 9,5 m/s², yaw p95 ≤ 30°/s; nhảy quãng đường/giờ trong khung trắng biển mây.
  *Khi:* Thiết kế xương sống camera cho video dài nhiều trạm · *Bằng chứng:* spine_v02: 1 406,9 s, 40,3 km, roll max 12,7°, a ngang 9,13, yaw p95 16,7°/s, 13/13 sinh vật rõ; 9 lần lặn mây · *Nguồn:* FB/saban-map/NOTES.md §NOTES v02 B + So do xuong song v02
- **R-MQ-04** Kiểm khả thi thời lượng một cú máy bằng giải tích trước khi dựng: T_min theo giới hạn gia tốc dọc/đứng, tốc độ vùng lặn; với ràng buộc máy 'trôi' (đỉnh 42 m/s, a +10/−5) dải 40 km mất ~17 phút; ~120 s chỉ đạt được với gia tốc 12–25 g.
  *Khi:* người duyệt đặt thời lượng cho cú máy bay qua quãng đường dài · *Bằng chứng:* FAST 192 s (đỉnh 557 m/s, a dọc 8 g), MID 291 s, V07 1012 s; bảng T_min · *Nguồn:* FB/saban-map/NOTES.md §Duong bay xuong song (nhap v01)
- **R-MQ-05** Kiểm nhảy luma liên tiếp từng đoạn (p6_check) phát hiện lỗi hình học (máy xuyên vật) sau render; kết hợp quét clearance có kiểm mặt SAU (tia lên 600 m) để bắt máy chui sâu trong khối rắn.
  *Khi:* Sau mỗi đoạn render của video dài · *Bằng chứng:* p6_check phát hiện nhấp luma khung 271–295, 363–364, 423–424 = máy xuyên tháp · *Nguồn:* FB/saban-map/PROGRESS.md §P6 21:25 + 21:34
- **R-MQ-06** Sửa vật thể chặn đường bay đã chốt: dời vật thể (không sửa spine), ≤ 2 lượt; lượt 2 tăng khoảng cách tối thiểu (--clear 40 m) khi vách vẫn choán kín khung; vẽ lại chỉ đoạn có vật thể dời trong khung (tính % khung và dịch px).
  *Khi:* Vật thể hero xung đột với camera trong video dài · *Bằng chứng:* v13: Thap1 ≥ 14,6 m vẫn choán khung; v14: ≥ 41,7 m / 47,5 m, chấp nhận · *Nguồn:* FB/saban-map/PROGRESS.md §P6 21:29–22:05 + 08:55
- **R-MQ-07** Kiểm va chạm đường bay theo từng loại mesh: model hero bằng BVH LOD1 (≥ 60 m), cây bằng capsule (≥ 25 m), heightfield lấy mẫu 0–80 m (≥ 60 m); nâng z tới khi đủ và ghi log min mỗi khung (lưu ý: lấy mẫu, không phải ray-cast mọi tam giác LOD0).
  *Khi:* Camera bay tự động qua địa hình có model và cây · *Bằng chứng:* 432 khung: min d_hero 170,6 m, min d_terrain 137,7 m, nâng tối đa 125 m · *Nguồn:* FB/saban-v11/NOTES.md §v1.1d + PROGRESS.md §v1.1d
- **R-MQ-08** Đường bay FPV xuyên rừng: dựng từ vị trí/scale/yaw thật của từng instance cây (xuất từ depsgraph ra .npz), vật cản = vật tròn xoay r(z) theo kit thật, quy hoạch A* lưới 0,5 m + làm mượt có ràng buộc; kiểm từng khung khoảng cách mặt cây (≥ 1,5 m), cao trên đất (≥ 1,2 m), chân tán (≥ 1 m); chỉ bỏ cây trong BẢN SAO .blend.
  *Khi:* Camera bay dưới tán/luồn giữa thân cây trong cảnh có scatter · *Bằng chứng:* v03b: khoảng cách mặt cây min 1,66 m, chân tán min 2,02 m; v07: min 2,33 m; bỏ 9–10 cây + 11–15 bụi · *Nguồn:* FB/saban-dem/PROGRESS.md §Flycam 2 giai doan 1 + path_v03b + path_v07 Kiem tren cay
- **R-MQ-09** Đo độ êm đường bay trước khi render: tốc độ góc yaw/pitch/roll (p95/max °/s), 'jerk' = đổi tốc độ góc giữa 2 khung (°/s²), rung > 1 Hz (° RMS), gia tốc ngang; ngưỡng đạt tham chiếu: yaw w p95 ≤ ~30°/s, roll max ≤ ~14°, rung >1 Hz ≤ 0,1° RMS.
  *Khi:* Thiết kế camera bay nhanh/FPV bằng script · *Bằng chứng:* v07 (được duyệt): toàn clip yaw w p95 28, pitch 17, roll 8°/s, roll max 13,3°, rung yaw 0,07°, a_lat p95 11 m/s² · *Nguồn:* FB/saban-dem/PROGRESS.md §So lieu rung (v03b -> v07)
- **R-MQ-10** Quét clearance camera toàn tuyến (CPU, ngoài khoá GPU) phân loại TRONG_DAT / CHAM_TRUOC / SAT_DAT; chấp nhận xuyên có chủ đích (tấm mây, khối khói, khối sương), sửa mọi vật rắn bị xuyên.
  *Khi:* Sau khi thêm vật thể hero vào cảnh có đường bay đã chốt · *Bằng chứng:* Sau sửa: 0 TRONG_DAT với vật rắn, Thap1 ≥ 14,6 m, Thap4 ≥ 8,2 m · *Nguồn:* FB/saban-map/NOTES.md §Sua loi chan + Quet clearance; EP §Nhật ký 2026-11-30 (P6)
- **R-MQ-11** Ổn định đường bay dài bằng chỉ số: roll max, yaw p95 (°/s) toàn tuyến, gia tốc ngang suy từ roll, khoảng cách tán; đường bay chốt cfg v07: roll 12,72°, yaw p95 14,9 °/s, a_ngang ≤ 8,96, cách tán 7,9 m.
  *Khi:* Chốt spine camera cho video dài · *Bằng chứng:* spine_v05 FINAL: TN yaw p95 37,4 → 13,6 °/s; DH 30,4 → 16,8 · *Nguồn:* FB/saban-map/NOTES.md §P2e Da xong
- **R-MQ-12** Giới hạn đường bay máy quay FPV/flycam: yaw p95 ≤ ~28 °/s (spine dài ≤ ~17 °/s), roll max ≤ ~13°, rung >1 Hz rất nhỏ (≤ 0,07° RMS); đo các chỉ số này trên path trước khi render.
  *Khi:* Thiết kế đường bay camera nhanh · *Bằng chứng:* v03b yaw 375 °/s, roll 42° → chóng mặt; v07 yaw p95 28 °/s, roll 13° → 'camera smoother and does not vibrate'. · *Nguồn:* EP §Nhật ký 2026-11-29/30
- **R-MQ-13** Giấu bước nhảy quãng đường/thời gian trong cú máy one-shot dài bằng cách lặn vào lớp mây/sương (cắt ẩn).
  *Khi:* Hành trình flycam dài nối nhiều bối cảnh cách xa · *Bằng chứng:* spine_v02: 9 lần lặn biển mây, 7 lần giấu bước nhảy; 13/13 sinh vật rõ trong khung. · *Nguồn:* EP §Nhật ký 2026-11-30 (P1)
- **R-MQ-14** Quy trình chuẩn một cú flycam nhanh: đường bay → duyệt chuyển động bằng playblast/blend xem (không animatic Cycles) → LOD tĩnh theo đường bay (--lod-mode path) → render preset Cycles F4 → phóng 1080p (scale lanczos + unsharp 5:5:0.6) → mã hoá crf 14 bt709 24 fps → publish.
  *Khi:* Render một cú máy 3D trong ≤ 2 giờ đầu–cuối · *Bằng chứng:* R0 Cycles 1080p 28 spp ~4 h 15; F4 (720p 8 spp, sương rẻ) 43 phút; EEVEE 30 phút nhưng người duyệt chọn Cycles. · *Nguồn:* TAP/HANDOFF.md §2.2, §3
- **R-MQ-15** Ẩn/hiện vật thể trong cú máy dài theo chiếu camera (chỉ đổi trạng thái khi vật ngoài khung hình), không theo mốc thời gian cố định.
  *Khi:* Bật/tắt lớp sinh vật/đạo cụ trong flycam one-shot · *Bằng chứng:* Yêu cầu duyệt 2026-12-01: giữ sinh vật chuyển động tới khi máy quay đã đi hướng khác rồi mới ẩn; đo 5/25 con còn trong khung lúc tắt kiểu cũ. · *Nguồn:* TAP/HANDOFF.md §10
- **R-MQ-16** Sinh vật trong cú flycam toàn cảnh thường chỉ còn vài chục pixel: cần chặng cận riêng (ống 45–85 mm) hoặc shot riêng để thấy sinh vật; không trông vào flycam rộng để giới thiệu nhân vật.
  *Khi:* Thiết kế hành trình flycam có nhân vật · *Bằng chứng:* Sa bàn v1: phần lớn sinh vật vài chục px; bầy DQ 2–2,7 % khung. · *Nguồn:* TAP/HANDOFF.md §11; EPISODE.md P4
- **R-MQ-17** Bảng ống kính máy ảo (24 fps) cho phim thiên nhiên-sinh vật: đại cận 100–135 mm cách 1,5–2 m, đứng hoặc ≤ 5 cm/s, DOF vài cm; cận 85–100 mm, 0,1–0,3 m/s, tilt ≤ 4°/s; trung lộ diện 35–50 mm máy thấp 0,3–0,6 m push-in 0,2–0,5 m/s; cao viễn 18–24 mm 1–3 m dưới chân vách tilt lên 3–5°/s; thâm viễn 28–35 mm cao 20–150 m 2–4 m/s đi qua một lớp; bình viễn 135–400 mm xa 1–3 km pan ≤ 1°/s (300 mm ≤ 0,5°/s); trên không 20–28 mm 80–400 m 5–10 m/s ease in/out; chi tiết núi 50–85 mm 0,3–0,5 m ≤ 0,3 m/s.
  *Khi:* Đặt máy quay cho shot Blender cảnh núi sông + sinh vật · *Bằng chứng:* CAMERA-BIBLE được người duyệt duyệt 2026-11-26; 39/71 shot đổi theo bảng. · *Nguồn:* TAP/CAMERA-BIBLE.md §3; TAP/CAMERA-BIBLE.md §1.3
- **R-MQ-18** Nhịp máy hai thang xen kẽ: không hai shot liền cùng cỡ cảnh và cùng chuyển động; nhịp rộng → gần → chi tiết → lùi ra hùng vĩ; mỗi sinh vật có một khoảnh khắc chi tiết đắt giá (85–135 mm, DOF mỏng, máy gần đứng) và một khoảnh khắc nhỏ bé giữa cảnh (≤ 10 % chiều cao khung); scale reveal bằng cặp cận nhất ↔ xa nhất đặt liền nhau.
  *Khi:* Viết cột camera/shot size cho shot list · *Bằng chứng:* CAMERA-BIBLE duyệt 2026-11-26. · *Nguồn:* TAP/CAMERA-BIBLE.md §1–2
- **R-MQ-19** Cú máy flycam/FPV dài: trình đường bay (bản đồ + biểu đồ độ cao/tốc độ + vài khung preview) để duyệt trước khi render đầy đủ; được dời/bỏ instance trong vùng 2 m quanh đường bay trên bản sao riêng của shot.
  *Khi:* Shot camera bay qua môi trường 3D tốn nhiều giờ render · *Bằng chứng:* Path v02 62 s ước 7–10 giờ GPU → rút còn ~30 s trước khi render; tránh render nhầm. · *Nguồn:* EP §Ghi chú người dùng 2026-11-29

## R-BC · Bối cảnh: địa hình, DEM, nước, matte 2.5D

- **R-BC-01** Thẻ matte 2.5D chân trời đặt ngẫu nhiên có seed (lệch x 0,45–0,8 w, scale 0,72–1,3, lật, xoay ±9°, y ±900 m, hạ 0–25 %) để hết hàng 'răng' lặp.
  *Khi:* Dùng plate dãy núi làm nền xa trong cảnh 3D · *Bằng chứng:* still rim_north compare ok, hết hàng răng lặp · *Nguồn:* FB/saban-map/NOTES.md §P2c Buoc 2-4 + bảng still
- **R-BC-02** Sông từ DEM cho bản đồ lớn: lấp kênh D8 cũ, tim sông mượt (σ 40 m núi / 150 m đồng bằng) + uốn khúc đồng bằng (A 70–110 m, λ 650–860 m), mặt cắt parabol, bãi bồi 1,3 W, cửa loe ×4,6; mực nước đơn điệu giảm; lưới nước = mặt mực nước rộng hơn lòng (địa hình cắt mép → mép mượt).
  *Khi:* Dựng mạng sông trên DEM toàn tuyến · *Bằng chứng:* 5 sông 3,2–6,2 km trong macro_p2_v02 · *Nguồn:* FB/saban-map/NOTES.md §P2 Da xong P2a.1
- **R-BC-03** Một shader địa hình cho mọi lưới: theo dốc (pháp tuyến) + độ cong + vùng địa chất làm mềm (Gauss 200 m) + nhiễu phá vỡ + cát/ướt – hết vết sơn cạnh cứng giữa vùng.
  *Khi:* Tô vật liệu địa hình nhiều vùng địa chất · *Bằng chứng:* Áp dụng macro P2 toàn tuyến · *Nguồn:* FB/saban-map/NOTES.md §P2 Da xong P2a.3
- **R-BC-04** Co giãn đứng DEM đều (chỉ phần trên mức chốt) phải kiểm khoảng cách tới camera của đường bay đã chốt (mỗi 4 khung, AGL ≥ min(cũ, max(8 m, 0,6·cũ))); đường bay sát đỉnh chặn co giãn lớn.
  *Khi:* Tăng độ hùng vĩ núi sau khi đã có đường bay · *Bằng chứng:* v02: LK ×1,15, KE ×1,05, DH ×1,35 chốt cao; TN/LG/NN ≈ 0 do spine AGL 2–7 m · *Nguồn:* FB/saban-map/NOTES.md §P2 Da xong P2a.4
- **R-BC-05** Ghép khối DEM chi tiết vào macro: thêm 'váy' DEM gốc liền mạch quanh khối (cùng ô, cùng hệ số), bù lệch độ cao tại mép (lan vòng 160–220 m, tắt dần 700 m), tắt về nền bằng mép uốn 300–1 500 m; lõi giữ nguyên (sai khác 0 m), dải mép chỉ được NÂNG lên DEM gốc – hết mép hộp thẳng.
  *Khi:* Hoà khối địa hình đã khoá vào bản đồ macro lớn · *Bằng chứng:* Lõi S1 sai khác 0,0000 m; dải mép nâng tối đa +358 m; oblique hết mép hộp · *Nguồn:* FB/saban-map/NOTES.md §NOTES v02 + P1 A
- **R-BC-06** Nền đồng bằng/bờ/biển giữa các khối núi là mặt trơn tối thiểu (dốc 0,15–0,42 %), không phải núi; mép khối uốn nhiễu 260 m, hoà mềm 1 000 m, hợp p-norm 5; sông D8 priority-flood trên mặt định tuyến có nghiêng + rãnh dẫn dòng, khoét nông 1,5–5 m.
  *Khi:* Dựng bản đồ macro từ nhiều khối DEM rời · *Bằng chứng:* map_v01 44 × 10 km, 5 sông chảy ra biển · *Nguồn:* FB/saban-map/NOTES.md §NOTES P0 Ti le va bo cuc
- **R-BC-07** Chọn cửa sổ DEM bằng số đo trước khi xem mắt: quét cửa sổ vuông (vd 3,3 km khối, 7 hệ số co k 1,0–4,5, bước 0,5 cửa sổ, ~9 000 cửa sổ/ô), xoay cho dốc lên về một hướng; đo rel, dốc mean/p90, tỉ lệ dốc > 35°/45°, phẳng < 4°, dome, mesa, độ gồ ghề; xếp hạng theo hồ sơ từng núi rồi xem hillshade 4–8 ứng viên.
  *Khi:* Tìm địa hình thật khớp mô tả/khung phong cách · *Bằng chứng:* 13 trạm chọn được; cả chuỗi P0 ≈ 1,5 phút CPU (quét 13 s, chọn 30 s, macro 39 s) · *Nguồn:* FB/saban-map/NOTES.md §Bang tram -> DEM + §P0 thoi gian chay
- **R-BC-08** DEM 30 m không có vách phân tầng, vệt chảy, vũng bậc thang hay tháp tròn nhẵn chi tiết: phần đó phải làm bằng vật liệu/texture, mảnh điêu khắc hoặc scan CC0; chỉ chọn số lượng khối DEM làm tiền cảnh (2–3), phần còn lại lùi vào sương.
  *Khi:* Khớp địa hình DEM với style frame có chi tiết đá đặc trưng · *Bằng chứng:* Hai trạm vách đỏ/đá bazan chỉ khớp vừa; trạm karst có DEM nhiều tháp hơn khung · *Nguồn:* FB/saban-map/NOTES.md §Bang tram -> style frame
- **R-BC-09** Mép nước tự nhiên: domain-warp ranh giới theo pháp tuyến hồ (biên độ ±5 m, noise 120/55/24/11 m) + vịnh/mỏm; thêm nông rộng 10–32 m sâu 0,7–1,4 m rồi dốc xuống lòng sâu 3,8–5,8 m; chỉ sửa trong dải ±90 m quanh bờ; patch lưới 0,5 m khoét lỗ khối lưới 2 m với biên trùng đường lưới (không nứt).
  *Khi:* Mép bờ nước nhìn cận cảnh trên heightfield lưới thô · *Bằng chứng:* Độ sâu trung vị cách mép 0–5/5–10/10–20 m: 0,06/0,29/0,69 m (trước 0,25/0,71/1,33); 0 ô đổi cách bờ > 100 m; patch 272×440 m 957k tam giác · *Nguồn:* FB/saban-dem/PROGRESS.md §Buoc 4 A
- **R-BC-10** Môi trường lớn ba tầng chi tiết: (1) macro địa hình 10 m cả dải, rừng xa bằng màu bake không instance; (2) trạm 2–3 km chi tiết 2 m (DEM + nước + scatter GN + sương rẻ) chỉ nơi máy xuống thấp/có nhân vật; (3) vành xa matte 2.5D + DEM vành thật. Mỗi đoạn render chỉ nạp ≤ 2 trạm kề + macro (≤ ~300k instance, ≤ 10 GB VRAM).
  *Khi:* Dựng bối cảnh hàng chục km cho cú máy bay dài · *Bằng chứng:* P6 thực tế VRAM max 7,6 GB, file trạm 15k–207k instance · *Nguồn:* FB/saban-map/PLAN.md §1 + saban-map/NOTES.md §P6
- **R-BC-11** Sa bàn 4 tầng: (1) nền trống (thung/sườn/đồi, không sông/tháp/cây) → (2) địa hình đặc biệt (khoét sông trước, rồi dãy/tháp, xói mòn) → (3) model chi tiết (cây, vách scan, tháp mesh) → (4) phủ vật liệu theo bản đồ vùng; mặt nạ sông phải có trước các bước dùng nó làm bảo vệ.
  *Khi:* Dựng sa bàn địa hình theo lớp · *Bằng chứng:* terrain_ranges13 trên nền mới chạy 7 s, khoá đầu ra khớp v1.3 · *Nguồn:* FB/saban-pipeline/PIPELINE.md §1 + §3
- **R-BC-12** Chiếu ảnh paint-over nhiều camera lên heightfield: z-buffer che khuất, trọng số cos^1,5, trung bình có trọng số → bản đồ màu top-down; ~1 s CPU, 97–100 % texel có view.
  *Khi:* Tạo bản màu cho địa hình xa từ ảnh 2D nhiều góc · *Bằng chứng:* paint_project.py 2560², 4 camera · *Nguồn:* FB/saban-pipeline/PIPELINE.md §5
- **R-BC-13** Shader nước cảnh: Transparent/Glossy theo Fresnel (IOR 1,33) + Volume Absorption theo độ sâu thật (nông trong thấy đáy, sâu đậm dần) + dải bọt ở độ sâu nhỏ; đáy hồ shader theo cao độ so với mực nước (cát sáng → bùn tối, dải ướt, bãi cát/cuội).
  *Khi:* Hồ/sông phẳng trong sa bàn Cycles · *Bằng chứng:* Bước 4 hết 'mép tròn láng' theo nhận xét so ảnh tham chiếu · *Nguồn:* FB/saban-dem/PROGRESS.md §Buoc 4 A
- **R-BC-14** Vành đồi xa = DEM thật lưới 25 m (28×28 km) khoét lỗ quanh khối, nối bằng extrude mép 100 m rồi smoothstep 100–1000 m; nhân độ cao g(d) = 0,6 + 0,5·smoothstep(500, 7500 m) để lớp gần thấp, xa cao, nhạt dần vào sương; vành dùng vật liệu riêng roughness 1, specular 0 và cây thưa instancing 0–3 km.
  *Khi:* Cần chân trời nhiều lớp đồi quanh khối sa bàn nhỏ · *Bằng chứng:* Vành 1.121² = 2,48 M tam giác; ~59 000 cây thưa; hết vệt 'sóng cát' ở bước 5 · *Nguồn:* FB/saban-dem/PROGRESS.md §Buoc 4 B + §Buoc 5 A1
- **R-BC-15** Che vệt kéo thẳng ở mép heightfield: vành gần = phản chiếu (gương) sa bàn qua mép + domain warp 0→260 m, trộn sang vành tháp xa 0,9–3 km.
  *Khi:* Mép khối heightfield lộ khi nhìn từ cao · *Bằng chứng:* v1.2: hết vệt kéo thẳng ở top_map · *Nguồn:* FB/saban-v12/NOTES.md §Phat hien ky thuat
- **R-BC-16** Tháp/khối model đặt trên heightfield 'mọc từ chân': z0 = phân vị 25 % của nền dưới chân − 3 m, hạ/san phẳng heightfield trong chân rồi cắt heightfield dưới bề mặt model (height_comp = heightfield + tháp) để đo số liệu composite.
  *Khi:* Kitbash mesh núi/tháp lên địa hình heightfield · *Bằng chứng:* Hết 'mũ nấm trên vách'; composite lớp đỉnh 1,311, dốc>45° 47,3 % · *Nguồn:* FB/saban-v13/PROGRESS.md §1 + NOTES.md §Ket luan
- **R-BC-17** Đo địa hình sinh bằng cùng bộ chỉ số với DEM thật: lớp đỉnh/tia (300 máy bay 170 m AGL), % đỉnh cô lập (yên < 25 % cao đỉnh so nền cục bộ, prominence ≥ 30 m), tỉ số yên/đỉnh trung vị (DEM 0,63–0,71), Strahler max, mật độ thoát nước, histogram dốc (L1 tới DEM).
  *Khi:* Đánh giá địa hình thủ tục có 'thật' không · *Bằng chứng:* DEM karst thật: lớp 1,52, yên/đỉnh 0,63, Strahler 3, dốc>45° 20 %; SPL-K: 1,324 / 0,76 / 1 / 87 % · *Nguồn:* FB/saban-v14/NOTES.md §Ket luan v1.4
- **R-BC-18** DEM Copernicus GLO-30 (GeoTIFF float, deflate) đọc trực tiếp bằng Pillow mode F – không cần cài rasterio/GDAL; WorldCover COG lấy bằng HTTP range request chỉ cửa sổ cần (~0,7 MB).
  *Khi:* Đọc DEM/landcover trên máy không được pip install · *Bằng chứng:* N20E105 50,6 MB + N23E105 45,3 MB đọc được; WorldCover 0,73 MB · *Nguồn:* FB/terrain-test/PROGRESS.md §Buoc 1–2 + KET LUAN A(1)
- **R-BC-19** Lọc xói mòn kiểu runevision (numpy, tất định, ~10 s/1280²): hướng dốc lấy từ bản làm mượt σ 25 m (nếu không sẽ nhăn như giấy bạc trên nền nhiễu), bảo vệ đất bằng/sông; mức khuyến nghị A0 10–14 m, λ0 150–220 m, 3–4 octave (7 m chỉ là mức tối thiểu thấy được); xuất ridge/flow map lái shader (vệt nước, rêu, AO).
  *Khi:* Thêm khe xói, sống lởm chởm cho heightfield · *Bằng chứng:* Độ nhám Laplace v1.1d 0,94 → 1,47; DEM 0,2 → 0,8; v7 A0 14 m λ0 220 m không thấy lỗi · *Nguồn:* FB/terrain-test/PROGRESS.md §KET LUAN B + ÁP DỤNG + Bổ sung
- **R-BC-20** Địa hình núi lấy từ DEM thật (Copernicus GLO-30), chỉ biến đổi đều (cắt, xoay, lật, co giãn đều x/y/z, ghép cạnh nhau, hoà mép mềm), không sinh núi bằng noise/stream-power/AI 3D.
  *Khi:* Dựng sa bàn/địa hình núi đồi cho cảnh sông núi · *Bằng chứng:* Các hướng noise/SPL-K/Hunyuan trước đó bị thay; DEM ghép S1/S2 dựng xong trong ~32 phút đồng hồ, GPU ~7 phút · *Nguồn:* FB/saban-dem/PROGRESS.md §đầu file; EP §Ghi chú người dùng 2026-11-28
- **R-BC-21** Xử lý chân núi 'càng đơn giản càng đẹp': cắt chóp nhỏ bằng union-find theo độ cao giảm dần (độ nổi < 28 m và t < 0,5 → cắt về cao độ yên), làm mềm có điều kiện ở chân (σ 60 m tại t ≤ 0,05 giảm về 0 tại t = 0,40), remap dốc h' = Henv·g(t) (g' 0,45 ở chân → 1 tại t ≥ 0,55), t = h/Henv (bao dilation 480 m).
  *Khi:* Làm sạch chân núi sau khi sinh/ghép DEM · *Bằng chứng:* Chóp nhỏ ở chân A 20/4/0 → A2 0/0/0; dốc >45° sườn dưới 88,7 → 27,7 % · *Nguồn:* FB/range-clay/PROGRESS.md §Buoc 1b Phuong phap + Chi so
- **R-BC-22** Lòng sông khoét từ đường tâm: d = d_max(s)·(1 − w^2,2)^0,85 × nhiễu 16 %, trục sâu lệch theo độ cong (hố ở bờ lõm), d_max = clip(0,04·nửa rộng + 0,9; 2; 5) m; khối nước kín (mặt + đáy + tường, 0 cạnh non-manifold) kéo ra u = ±1,08 để bờ là giao thật với địa hình.
  *Khi:* Dựng sông có thể tích cho Cycles · *Bằng chứng:* Khối nước 341 780 mặt, 0 non-manifold, hết răng cưa 2,3 m; prep 1 s · *Nguồn:* FB/water-test/PROGRESS.md §1
- **R-BC-23** Vật liệu sông Cycles đã đủ dùng: Principled thuỷ tinh IOR 1,333 rough 0,03 trộn Transparent cho tia bóng; Volume Absorption σ = (1,0; 0,24; 0,17)/m + Scatter (0,30; 0,75; 0,62) 0,05/m; volume_bounces 2, transmission 12; dòng chảy bằng thuộc tính đỉnh sm/nm/speed + 3 lớp noise kéo dọc + flowmap hai pha theo node Value time_s; bọt bờ theo depth < 0,55 m; ruộng ngập = tấm nước kín 12 cm hấp thụ (3; 1; 1,4)/m.
  *Khi:* Sông/ruộng nước cảnh phong cảnh không mô phỏng · *Bằng chứng:* Render 1280×720 96 spp CPU +7–21 s/khung so trước; clip 48 khung 6,6 s/khung · *Nguồn:* FB/water-test/PROGRESS.md §1–2
- **R-BC-24** Mantaflow lội nước hợp cảnh xa/trung (tia, bọt, giọt) nhưng cận cảnh phim còn yếu (mặt lổn nhổn theo độ phân giải, giọt là quả cầu); Ocean modifier trên ribbon sông không hơn flowmap shader (thêm chấm trắng) → không dùng.
  *Khi:* Chọn kỹ thuật nước tương tác · *Bằng chứng:* mantaflow_wade.mp4, ocean_vs_shader.jpg · *Nguồn:* FB/water-test/PROGRESS.md §4–5
- **R-BC-25** Công thức bối cảnh matte 2.5D + khối hero: nền xa = ảnh Qwen-Image nền trắng → tách alpha theo độ tối → thẻ trụ 3 tầng (near/mid/far 2800/4200/6500 m, phủ 12,4/10,3/8,7°, chồng 8 %, luân phiên plate và lật gương) có parallax; khối hero = Hunyuan3D 2.1 từ concept; tiền cảnh dựng riêng; sương = ghép 2D theo độ sâu (mist_comp) rồi grade.
  *Khi:* Bối cảnh núi/biển mây cần nhanh, rẻ, nhìn từ vài góc máy · *Bằng chứng:* Chủ dự án duyệt cách này 2026-11-27; GPU ~12–19 phút/bối cảnh; render CPU 1920×1080 64 spp 1–2 phút/ảnh · *Nguồn:* FB/dan-te/LOCATION-RECIPE.md §0–2 + §5
- **R-BC-26** Tách nền plate trắng: alpha = clip(((1 − min(RGB)) − t0)/(1 − t0) × gain), t0 0,10, gain 1,25; màu = 55 % un-premultiply + 45 % pixel gốc (un-premultiply hoàn toàn làm đá xanh/cam gắt); cắt viền 8 px + feather cạnh 9 % (viền sáng Qwen gây vạch dọc ở chỗ nối thẻ).
  *Khi:* Key plate núi Qwen nền trắng làm thẻ matte · *Bằng chứng:* Bối cảnh mẫu v2 (thẻ matte 2.5D) đã duyệt. · *Nguồn:* FB/dan-te/LOCATION-RECIPE.md §2 Key
- **R-BC-27** Kiến trúc môi trường bay xuyên thung: xương sống = heightfield (mét) cho ánh sáng thật, đổi giờ được, đặt nhân vật/độ cao; phủ lớp: mesh MoGe cho chỗ bay sát, khối hero Hunyuan, cây/đá CC0 instancing, nước thật, nền xa 360; thời tiết/ánh sáng lớp sau. Một ảnh/một toàn cảnh KHÔNG đủ (lỗ tăng theo khoảng dịch, texture chỉ có ở hướng chụp, ánh sáng bị bake).
  *Khi:* Thiết kế pipeline môi trường 3D từ ảnh AI · *Bằng chứng:* Dịch máy trên toàn cảnh: lỗ 10,1 % (5 m) → 15,8 % (160 m, max 28 %); ≤ 20 m gần như không lỗ thêm · *Nguồn:* OUT/env360-test/PROCESS.md §Ket luan thang 1 + Do thuc te
- **R-BC-28** Vệt sóng chữ V sau thuyền = mesh phẳng mỏng shader theo toạ độ vật thể (cánh mũi 15,5°, cánh phụ, vòng bọt, vết đuôi) đi theo thuyền, không mô phỏng.
  *Khi:* Vết sóng thuyền trong cảnh rộng · *Bằng chứng:* Dùng trong flycam bước 5 (vết sóng mỏng, tương phản thấp – còn yếu) · *Nguồn:* FB/saban-dem/PROGRESS.md §Buoc 5 A4
- **R-BC-29** Định dạng heightfield chung .npz cho các bước sau: height float32 (hàng 0 = bắc, cột 0 = tây), cell_m, size_xy_m, gốc = tâm khối (x đông, y bắc, z lên), plain_level_m, plain uint8, valley_mask, z_base_m, meta_json (nguồn, tham số, credit).
  *Khi:* Truyền địa hình giữa các script numpy → Blender · *Bằng chứng:* Dùng thống nhất qua S1, S1_river, S1_riverB, step3–5 · *Nguồn:* FB/saban-dem/PROGRESS.md §Heightfield .npz
- **R-BC-30** Khoét sông/hồ vào heightfield bằng delta trừ (không đặt lại cao độ): mặt cắt chảo sâu 2–6 m dưới mức bờ, mực nước = bờ − 1 m, bờ thoải smoothstep 11–15 m; mặt nước = ribbon theo đường tâm. Phương án hồ: mực nước phẳng +0,6 m, bãi thoải dài 12–30 m (dốc ~0,07), đáy = mực − dmax·tanh(0,10·s/dmax), làm mượt Gauss 10 m mặt nạ rồi 3 m trên khoảng cách có dấu để hết răng cưa pixel 10 m.
  *Khi:* Thêm sông/hồ vào DEM đã khoá mà không đổi hình núi · *Bằng chứng:* 3,1 % ô khối bị đổi, cắt tối đa 6,0 m; ô núi H0≥10 m bị đổi chỉ 382; riverb_build.py chạy 2 s · *Nguồn:* FB/saban-dem/PROGRESS.md §Buoc 2b Thong so + §Buoc 2c Cach lam
- **R-BC-31** Texture CC0 cho địa hình: chuyển về độ sáng (RGB→BW), chia cho độ sáng trung bình rồi nhân MÀU ĐÍCH (albedo tuyến tính) – giữ chi tiết, kiểm soát màu, tránh ngả màu texture gốc. Đá chỉ ở độ dốc > ~47–56° (nhiễu ±6°, giảm 4° theo độ cao), chiếu triplanar BOX.
  *Khi:* Phủ vật liệu nhiều lớp lên heightfield lớn bằng một shader · *Bằng chứng:* Đá 9,4 % đất, rừng >0,5 ở 76,8 %, dải bờ 4,4 %; bước 3 được duyệt · *Nguồn:* FB/saban-dem/PROGRESS.md §Buoc 3 Cach lam
- **R-BC-32** Khối hero cận cảnh trên địa hình DEM: kitbash scan CC0 (rock_face_01, namaqualand_cliff_01, mountainside) + tháp procedural tower() + mat_rock (texture CC0) + hộp sương cục bộ; không sửa địa hình; still Cycles F4 ~5 s/ảnh so với style frame bằng compare luma/sat/palette.
  *Khi:* Cần chi tiết vách/tháp đá ở cự ly < ~500 m mà DEM quá trơn · *Bằng chứng:* TN/DH/LK compare ok (DH v02 −6,3/+0,2/+5,4/+10; LK v02 +2,3/+6,6/−4,3/+7,8) · *Nguồn:* FB/saban-map/NOTES.md §P2e Khoi hero
- **R-BC-33** DEM thật (Copernicus GLO-30) qua lọc xói mòn cho đồi mềm, nhiều lớp đỉnh (×1,7–1,9) nhưng không có vách; xói mòn 10–14 m áp lên thân dãy thủ tục cải thiện; nước ruộng giảm Specular IOR 0,5 → 0,12 để hết nhạt.
  *Khi:* Địa hình/nước sa bàn · *Bằng chứng:* Thử nghiệm terrain-test/water-test 2026-11-28; v1.2 dùng xói mòn amp 11 m, λ0 190 m. · *Nguồn:* EP §Nhật ký 2026-11-28 (thử công cụ, v1.2)
- **R-BC-34** Môi trường (trạm sa bàn) cần hero asset dựng theo công thức style frame (tháp/vách/khe lửa thủ tục + matte + Qwen-Edit), không dùng TRELLIS/Hunyuan cho môi trường; DEM 2 m ở điểm dừng cận không đạt chất lượng style frame.
  *Khi:* Nâng chất điểm dừng cận trong sa bàn DEM · *Bằng chứng:* P2d: số compare đạt nhưng mắt thấy sườn trơn, không vách, khe lửa vệt rời. · *Nguồn:* EP §Nhật ký 2026-11-30 (P2d, quyết định)
- **R-BC-35** Bối cảnh núi chân thực nhanh: núi xa = matte painting 2.5D (ảnh sinh hoặc ảnh thật có giấy phép, tách nền theo độ sáng) trên thẻ trụ nhiều tầng; khối hero gần = lưới 3D từ ảnh (Hunyuan3D); tiền cảnh = đá scan CC0; sương = lớp 2D theo chiều sâu (không hộp volume); grade sau.
  *Khi:* Cảnh núi sông xa/trung cảnh trong Blender · *Bằng chứng:* v1 dựng thủ tục bị đánh giá không đạt (đỉnh như tháp, dãy núi dạng ống); v2 theo công thức này được duyệt; plate Qwen ~13 phút GPU, Hunyuan ~1 phút, Blender CPU. · *Nguồn:* EP §Nhật ký 2026-11-27 (bối cảnh D v2)
- **R-BC-36** Dãy núi phải là một bề mặt liền (sống chính → sống nhánh → khe theo mạng thoát nước, chân các đỉnh nối nhau); không ghép nhiều tháp/núi đơn rời.
  *Khi:* Dựng địa hình núi · *Bằng chứng:* Sa bàn v1.1–v1.4 ghép tháp rời bị chê 'nhìn rất kỳ'; bề mặt DEM liền được duyệt. · *Nguồn:* EP §Ghi chú người dùng 2026-11-28
- **R-BC-37** Dựng môi trường lớn theo từng bước có duyệt đất sét (clay) trước: hình khối → vật liệu/rừng → mép nước → khí quyển → máy quay; khoá từng bước đã duyệt, bước sau chỉ sửa phạm vi của nó.
  *Khi:* Sa bàn/môi trường lớn nhiều thành phần · *Bằng chứng:* Dựng một lần trên sa bàn lớn (v1–v1.4) mỗi lần lỗi khác nhau; theo bước clay → bước 3 'vượt xa những lần trước', bước 4 'ĐẸP!'. · *Nguồn:* EP §Ghi chú người dùng 2026-11-28
- **R-BC-38** Sông trên DEM: đặt theo đường thoát nước thật (tích luỹ dòng chảy) + mặt nạ nước ESA WorldCover; chỉ khoét lòng sông tối thiểu cho mặt nước, không sửa hình núi.
  *Khi:* Thêm sông/hồ vào địa hình DEM · *Bằng chứng:* Bước 2/2b sa bàn được duyệt, khoá 'giữ như hiện tại, quá đẹp rồi'. · *Nguồn:* EP §Ghi chú người dùng 2026-11-28
- **R-BC-39** Mép nước chân thực cần: bờ thoải dần xuống nước (thềm nông nhìn xuyên, màu nước đậm dần theo độ sâu), đường mép không đều (vịnh, mỏm, đá cuội/tảng, lau mọc trong nước, gỗ trôi, bùn ướt, cỏ rủ); mép bờ trơn láng không có độ lài là lỗi dễ thấy.
  *Khi:* Cảnh sông/hồ trong Blender · *Bằng chứng:* Bước 3 sa bàn bị chê mép nước; bước 4 sau khi sửa được duyệt 'ĐẸP!'. · *Nguồn:* EP §Ghi chú người dùng 2026-11-28
- **R-BC-40** Bối cảnh shot phải dựng tiếp từ đúng file cảnh đã tạo ra style frame được duyệt (không dựng lại từ đầu) và so từng ảnh với style frame bằng công cụ so sánh.
  *Khi:* Nhân bối cảnh từ style frame sang shot · *Bằng chứng:* Đội dựng mới ra cảnh kém khung chuẩn; dựng tiếp từ <slug>_style.blend: hai bối cảnh v3 ngang hoặc hơn khung chuẩn thô. · *Nguồn:* EP §Nhật ký 2026-11-27 (bối cảnh đội A v3)

## R-RC · Rải instance, LOD, Geometry Nodes

- **R-RC-01** Mật độ rừng rải GN = (1 − smooth(dốc 38..53°)) × (1 − 0,7·smooth(cao 300..410 m)) × (0,07 + 0,93·smooth(khoảng cách tới nước 14..75 m)) × khoảng trống noise ~90 m; lưới jitter 8 m; không cây khi cách nước < 4 m; màu theo Object Info Random, lá translucent 35 %.
  *Khi:* Rải rừng lên địa hình DEM bằng Geometry Nodes Instance on Points · *Bằng chứng:* 214 392 instance; build .blend 188 MB, dựng scene ~5 s · *Nguồn:* FB/saban-dem/PROGRESS.md §Buoc 3 Cach lam + Chi so
- **R-RC-02** Mật độ scatter theo vùng máy quay (zones.npz: near < 160 m, mid < 480 m, far, never) tính từ đường bay + camera still; cỏ/lúa theo hàng chỉ ở vùng near.
  *Khi:* Giảm instance cho cảnh có đường bay đã biết · *Bằng chứng:* near 1,9 %, mid 17,5 %, far 80,7 % diện tích; never 0 % vì đường bay phủ hết · *Nguồn:* FB/saban-v14/NOTES.md §Diem yeu 10 + PROGRESS.md §4–5
- **R-RC-03** Không dùng Object Info Random cho màu instance khi số/ thứ tự instance có thể đổi giữa khung (LOD theo camera); dùng thuộc tính điểm ổn định (vd tint_rand) hoặc đóng băng LOD cho cả shot.
  *Khi:* Scatter GN có LOD hoặc xoá/gộp instance động · *Bằng chứng:* Đổi ngưỡng ×1,03 cùng khung, cùng seed → khác RMS khối kết cấu 2,34 (≈ nhiễu seed 2,05), 1,9 % điểm lệch > 8 mức xám · *Nguồn:* FB/saban-dem/PROGRESS.md §Flycam 2 v07 c4 (Thi nghiem tach nguyen nhan)
- **R-RC-04** Chi phí EEVEE cảnh scatter lớn nằm ở số instance (đồng bộ ~4 µs/instance), không ở pixel/số mẫu: sàn ~1,0 s/khung cho 286k instance + 0,35 s khung rỗng; muốn nhanh phải giảm instance, không giảm độ phân giải/TAA.
  *Khi:* Ước lượng/tối ưu EEVEE cho rừng scatter · *Bằng chứng:* Cây lá rộng+bụi 0,55 s, cỏ 0,4 s, cây vành xa 0,3 s, thông 0,2 s; TAA 6/8/12/16 ≈ 1,65/1,75/1,9/2,2 s · *Nguồn:* FB/saban-dem/PROGRESS.md §EEVEE Ket qua do
- **R-RC-05** Ống kính rộng (14 mm, FOV ~104°) trên đường bay dài: frustum cull cả đường bay chỉ loại ~1 % instance → không đáng bật Camera Cull; ứng viên cắt tĩnh là instance luôn < 2 px (cỏ xa), giữ lề cho bóng/phản chiếu.
  *Khi:* Tối ưu scatter cho một shot camera bay · *Bằng chứng:* 1 933/286 076 instance không bao giờ vào khung; 42 036 instance luôn < 2 px (43 % số cỏ) · *Nguồn:* FB/saban-dem/FAST_PIPELINE.md §1 Kiem toan chi phi
- **R-RC-06** Tint ổn định cho scatter: sau khi rải điểm, Set ID = hash vị trí → Random Value (ID) → Store Named Attribute 'tint_rand' (Point) → shader dùng node Attribute kiểu Instancer thay Object Info Random.
  *Khi:* Shader lá/cỏ cần biến thiên màu theo instance mà vẫn ổn định khi xoá/cắt điểm · *Bằng chứng:* [CHƯA ĐO trong file này; step6_merge dùng thuộc tính tint_rand thay Object Info] · *Nguồn:* FB/saban-dem/FAST_PIPELINE.md §3 #2
- **R-RC-07** Scatter cho path tracing: cố định LOD cho cả cú máy (chọn một lần theo đường bay) và lưu mã ngẫu nhiên ổn định vào thuộc tính; KHÔNG đổi LOD theo khoảng cách camera từng khung kiểu game (chỉ hợp raster có dither/cross-fade).
  *Khi:* Rải cây cỏ số lượng lớn render Cycles có camera chuyển động · *Bằng chứng:* c4: 0 lần đổi LOD, hết chớp, motion blur đúng, persistent data giữ BVH, nhanh 1,5–1,7× · *Nguồn:* FB/saban-dem/BAO-CAO-TOC-DO-flycam2-v07.md §2
- **R-RC-08** Tăng tốc Cycles theo đoạn: tự ẩn cỏ/lau/sỏi/đá/gỗ của khối scatter gần khi đường bay đoạn cách khối > 500 m (không ẩn cây vì lộ ô nước chữ nhật); chi phí đồng bộ Cycles tỉ lệ số instance.
  *Khi:* Render đoạn bay xa khối scatter chi tiết · *Bằng chứng:* TN 8 khung: gốc 4,0 → 3,15 s/khung, sai khác trung bình 0,02/255; file có S1 207k instance vs 15k · *Nguồn:* FB/saban-map/NOTES.md §P6 Tang toc
- **R-RC-09** Lớp sinh vật cho cảnh lớn: file nhỏ riêng mỗi trạm, link (library override) collection model LOD, mỗi con một Empty neo làm cha rig, action gán bằng NLA strip nối tiếp (lệch nhịp t_start/phase); khi render link vào file trạm chỉ trong cửa sổ cần (± 5 s), không ghi file trạm.
  *Khi:* Đặt nhiều sinh vật/nhân vật vào cảnh môi trường lớn render theo đoạn · *Bằng chứng:* 8 file ~0,1–0,2 MB, dựng CPU ~4 s · *Nguồn:* FB/saban-map/NOTES.md §P4 Da xong
- **R-RC-10** Cảnh kiến trúc thủ tục lớn: mỗi loại công trình là một mesh dùng chung (linked duplicate), lan can ~1 100 ô dùng 2 mesh (gần/xa), đèn lồng là instance Geometry Nodes đung đưa theo thời gian + empty gió; công trình/núi xa dùng bản LOD thô; ba lớp chiều sâu tiền–trung–hậu cảnh.
  *Khi:* Bối cảnh nhiều công trình lặp trong Blender · *Bằng chứng:* Demo v2 núi cung điện T0–T6 (190 → 498 m), dựng scene ~100 s. · *Nguồn:* PRJ/demo-chuc-long-v2/DESIGN.md §4
- **R-RC-11** Scatter cây/đá trên địa hình lớn bằng Geometry Nodes instance thay vì tạo object Python từng cái; dùng lại .blend nền; bản xem trước bằng Cycles GPU/EEVEE.
  *Khi:* Sa bàn/địa hình lớn có hàng chục nghìn cây · *Bằng chứng:* Bản cũ tạo 183k object bằng Python, tổng pipeline quá lâu; đích đặt ≤ 30 phút cho dựng + 5 ảnh + orbit + bay. · *Nguồn:* EP §Ghi chú người dùng 2026-11-28

## R-KK · Không khí, ánh sáng, sương

- **R-KK-01** Hiệu chuẩn HDRI Poly Haven bằng render thô để biết hướng mặt trời: qwantani_dawn có đỉnh 135° khi rot 0; xoay world để mặt trời khớp đèn sun.
  *Khi:* Dùng HDRI có mặt trời kèm đèn sun · *Bằng chứng:* Đo bằng render thô ở bước 3 · *Nguồn:* FB/saban-dem/PROGRESS.md §Buoc 3 Anh sang tam
- **R-KK-02** Sương 2D theo độ sâu (weather.py/mist_depth.py dùng pass aux depth, đổi --sun-elev) làm lớp thời tiết sau render: ~2 s/khung CPU, không cần render lại.
  *Khi:* Thêm sương/không khí cho cảnh đã render · *Bằng chứng:* PROCESS bước 8 ~2 s/khung · *Nguồn:* OUT/env360-test/PROCESS.md §Quy trinh de xuat buoc 8
- **R-KK-03** Sương thấp volume: khối 90 km × 600 m Volume Scatter anisotropy 0,3, mật độ = D0·e^(−h/55 m) × mặt nạ vệt noise kéo dọc trục thung × tăng theo khoảng cách tới camera (10 % tiền cảnh → 100 % từ ~2,8 km) + hấp nhẹ toàn cảnh 1,1e-4·e^(−z/480); tắt dưới mực nước. D0 0,0055 mỏng; 0,016 hợp flycam; 0,0035 cho góc 3/4 cao.
  *Khi:* Sương thung lũng trong Cycles khi cần chất lượng (không phải render nhanh) · *Bằng chứng:* Bước 5 flycam đạt sương ở cuối tầm nhìn · *Nguồn:* FB/saban-dem/PROGRESS.md §Buoc 4 B + §Buoc 5 A2
- **R-KK-04** Ánh sáng theo giờ trong ngày cho cú máy dài: mặt trời cao 62°·sin, sàn 6°, hướng 90° → 270°, màu theo độ cao (thấp → kem); có thể ép riêng từng trạm (vd 26°/220°); hoàng hôn el 8° phơi sáng −0,3; đêm thêm đèn SUN thứ hai xanh lạnh (trăng), trời nhân lam (Mix MULTIPLY trước Background), đổi màu/cường độ sương; giá trị đặt bằng handler mỗi 12 khung.
  *Khi:* Ánh sáng liên tục theo thời gian kịch bản trong chuỗi Cycles · *Bằng chứng:* P6 36 đoạn; đêm cần --night-expo −1.0 · *Nguồn:* FB/saban-map/NOTES.md §P6 Anh sang theo tod
- **R-KK-05** Dưới tán rừng tối: tăng phơi sáng +0,6 EV + đèn bù 2000 W (biến thể b4); chọn tự động biến thể có độ sáng khung tối gần mục tiêu ~0,20 bằng thử 5 ảnh 960×540 (12–15 s mỗi biến thể).
  *Khi:* Camera bay vào rừng dày trong Cycles · *Bằng chứng:* Độ sáng khung tối b0 0,073 → b4 0,177; không cháy trắng; được dùng cho bản đẹp · *Nguồn:* FB/saban-dem/PROGRESS.md §Cap nhat 19:25 + §KET QUA v07
- **R-KK-06** Trong Cycles, sương thể tích lớn là chi phí chính của cảnh phong cảnh; chỉnh step rate/max steps không giúp – phải bỏ/thu hẹp volume (hộp nhỏ, sương 2D theo depth) để tăng tốc.
  *Khi:* Tối ưu tốc độ render cảnh có volume toàn cảnh · *Bằng chứng:* Volume ~68 % thời gian khung; step rate 12,9 vs 13,0 s · *Nguồn:* FB/saban-dem/PROGRESS.md §Toi uu toc do Phat hien chinh
- **R-KK-07** Không key fcurve cho tham số ánh sáng/world thay đổi theo thời gian trong Cycles; đặt giá trị bằng handler render_pre mỗi 12 khung (+ mọi khung quanh bước nhảy).
  *Khi:* Ánh sáng/màu trời đổi theo thời gian trong chuỗi Cycles dài · *Bằng chứng:* Key fcurve làm Cycles đồng bộ lại shader mỗi khung: +0,45 s/khung (TN 4,0 → 3,55 s khi bỏ key) · *Nguồn:* FB/saban-map/NOTES.md §P6 Anh sang theo tod + Tang toc
- **R-KK-08** Chuyển cảnh lặn mây/sương che bước nhảy: vỏ cầu 6 m bám camera với shader Mix(Transparent, Emission kem), hệ số dốc ~2,6 s vào/ra, giữ kín quanh cụm nhảy, hide_render ngoài khoảng (không tốn).
  *Khi:* Che chỗ đổi file/thời gian trong ngày trong một cú máy liên tục · *Bằng chứng:* Dùng cho 9 chỗ nhảy tod, 8 chỗ nhảy vị trí ở P6 · *Nguồn:* FB/saban-map/NOTES.md §P6 Buoc nhay
- **R-KK-09** Hiệu ứng tác động lên mây/sương (xoáy gió xé rãnh, sóng xung kích dọn mây) khắc trực tiếp vào shader mật độ thể tích bằng empty có scale/bán kính nội suy, không mô phỏng.
  *Khi:* VFX tương tác mây thể tích thủ tục · *Bằng chứng:* Demo v1/v2 rãnh xé + vòng sóng xung kích trong biển mây. · *Nguồn:* PRJ/demo-chuc-long/DESIGN.md §4

## R-RD · Render, preset, ghép, grade, video dài

- **R-RD-01** Cảnh rất lớn tách thành file render nhẹ theo trạm: phần chung (macro, vành, matte, nước, mây, camera) + trạm hiện tại + ≤ 1 trạm kề, rừng macro chỉ trong cửa sổ x của đoạn bay ± 2,6 km, khung scene = cửa sổ thời gian; bake/cắt NGOÀI khoá GPU.
  *Khi:* Một .blend toàn tuyến quá nặng (~770 MB) để render từng đoạn · *Bằng chứng:* File trạm 235–478 MB thay 766–772 MB; dựng CPU ~30 s · *Nguồn:* FB/saban-map/NOTES.md §P2c Buoc 2-4 + §P2 Con lai 4
- **R-RD-02** File xem nhẹ cho người duyệt: Workbench + Solid màu vật liệu, ẩn viewport scatter sc_*, modifier rừng, mây, volume; giữ địa hình/nước/vành/matte; collection preview cây thưa (~1,2k) tắt sẵn; đặt ở out/_review_views/.
  *Khi:* Cho người duyệt mở cảnh khổng lồ trong GUI · *Bằng chứng:* File xem 833 MB vẫn mở được ở Solid · *Nguồn:* FB/saban-map/NOTES.md §P2 File xem cho chu lab + P2e File xem
- **R-RD-03** Ước tính render F4 cho video dài: ~1 phút render / 1 s phim (24 khung) ở đoạn thấp; đoạn bay cao LOD thấp ~0,5 phút/s; khung trong mây ~0,3 phút/s; chia đoạn ≤ 44 s phim (≤ 45 phút render mỗi đoạn), cắt tại điểm nhảy trong mây.
  *Khi:* Lập ngân sách GPU cho cú máy toàn tuyến · *Bằng chứng:* Ước ~1 220–1 407 phút; thực tế P6 676,6 phút GPU lượt đầu (xem PROGRESS) · *Nguồn:* FB/saban-map/NOTES.md §Uoc tinh render F4
- **R-RD-04** Duyệt đường bay trước khi render: bản đồ 2D có đường bay + biểu đồ độ cao/tốc độ → playblast Workbench/EEVEE (không animatic Cycles) → người duyệt xem → render F4 theo đoạn ~40 s, mã hoá theo đoạn → ghép.
  *Khi:* Mọi cú máy bay dài trong Blender · *Bằng chứng:* Áp dụng cho sa bàn toàn tuyến P1–P6 · *Nguồn:* FB/saban-map/PLAN.md §2
- **R-RD-05** Texture PBR CC0 sáng (albedo tuyến tính 0,5–0,6) phải nhân tint tối/màu cho đất rừng, nếu không địa hình trông cát nhạt; kênh alpha ảnh trọng số trong Blender không đáng tin – chỉ dùng RGB; Blender không có scipy – tính trọng số bằng Python hệ thống rồi lưu .npz.
  *Khi:* Phủ vật liệu theo bản đồ vùng trong Blender · *Bằng chứng:* Rút ra từ sa bàn v1 · *Nguồn:* FB/saban-v1/NOTES.md §Dieu da hoc 4
- **R-RD-06** Chuỗi render dài resume được: bỏ qua khung đã có, chạy lại cùng lệnh; khi xem trước chuỗi thưa (mỗi 3 khung) encode 8 fps để giữ thời lượng – nhớ nhãn thời gian = số khung/24.
  *Khi:* Render preview đường bay thưa khung · *Bằng chứng:* Nhãn thời gian trên sheet sai ×3 vì ghi 8 fps · *Nguồn:* FB/saban-v11/NOTES.md §Kiem khung trich + So do
- **R-RD-07** EEVEE chạy được trong blender -b (Blender 5.3) trên GPU, ~1 s/ảnh 1328²; render depth 16-bit bằng emission View Z Depth để căn MoGe; Python của Blender không có scipy – xử lý numpy/scipy ở Python hệ thống.
  *Khi:* Render đất sét + depth hàng loạt làm đầu vào AI · *Bằng chứng:* z(depth) − H(x,y) trung bình 0,95 m, p99 2,3 m · *Nguồn:* FB/saban-360/NOTES.md §Bai hoc van hanh + PROGRESS.md §Thiet ke
- **R-RD-08** Chuỗi render dài chia khúc (vd 48 khung) và sau khi bị ngắt kiểm mọi khung mở được, đúng kích thước, chênh lệch trung bình giữa 2 khung liền kề; xoá khung rỗng rồi chạy tiếp từ khung thiếu.
  *Khi:* Render chuỗi Cycles dài có thể bị dừng phiên giữa chừng · *Bằng chứng:* Phiên dừng ở khung 159 (file rỗng); kiểm 1–192: chênh trung bình 0,79 độ xám, không nhảy · *Nguồn:* FB/saban-dem/PROGRESS.md §Buoc 5 B
- **R-RD-09** Flycam 1080p Cycles: adaptive threshold 0,04 + OIDN GPU + persistent data, tối đa 28 spp đủ (28 vs 40 spp không khác biệt nhìn thấy sau OIDN).
  *Khi:* Render chuỗi phong cảnh dài · *Bằng chứng:* ~16,3 s/khung (khúc 48 khung 776–794 s); 192 khung ~52 phút GPU · *Nguồn:* FB/saban-dem/PROGRESS.md §Buoc 5 A5 + B
- **R-RD-10** Shot cấu hình ngoài .blend (shots_<slug>.json: camera + biến thể giờ, agl: true = z là mét trên mặt đất); render ghi _raw (beauty không sương), _aux (độ sâu + mặt nạ), _cam.json; hậu kỳ sương 2D + grade theo post_<slug>.json; bỏ qua file có sẵn.
  *Khi:* Nhiều shot trên cùng bối cảnh matte/3D · *Bằng chứng:* loc-b dựng 4 bối cảnh theo cùng bộ script · *Nguồn:* FB/loc-b/README.md
- **R-RD-11** Grade hai lớp cho phong cách nền nhạt – chủ thể đậm: lớp bối cảnh (LUT scene + sương theo độ sâu) và lớp chủ thể (LUT subject, bão hoà ×1,0, tương phản 1,18, đen 0,012, fog_keep 0,25 = chỉ nhận 1/4 sương, halo 0,3 rộng 14 px ngoài mép mặt nạ để chủ thể vẫn 'nằm trong' không khí); ghép theo mặt nạ; vân giấy + tối viền áp MỘT lần lên ảnh đã ghép.
  *Khi:* Grade cảnh có sinh vật/nhân vật cần nổi trên nền sương nhạt · *Bằng chứng:* Bộ khung chuẩn v2 được duyệt 2026-11-26 · *Nguồn:* OUT/style-frames/STYLE-FRAMES.md §Grade v2
- **R-RD-12** Khi dựng phim thuần Blender: mỗi shot render thêm pass mặt nạ từng asset (Cryptomatte hoặc object index/holdout theo collection) cùng độ phân giải, khử răng cưa; không dựng mặt nạ bằng heuristic; clip qua H3/Qwen biến dạng thì render lại mask từ rig cùng khung hoặc soát từng khung; mép mặt nạ nhấp nháy → trung bình thời gian 3 khung.
  *Khi:* Grade hai lớp cho shot 3D/clip · *Bằng chứng:* P6 thiếu pass mặt nạ nên chỉ grade được lớp cảnh · *Nguồn:* OUT/style-frames/STYLE-FRAMES.md §Grade v2 (Khi dung phim)
- **R-RD-13** Pass aux 16-bit cho hậu kỳ: R = G = ln(1+d)/ln(1+30000) (trời = 1), B = mặt nạ sinh vật (pass_index 1); sương nâng theo độ sâu từ pass này; LUT chỉ phần màu áp lên sRGB sau AgX, còn sương/vân giấy/tối viền là bước không gian phải chạy bằng script.
  *Khi:* Render style frame/shot cần sương 2D + grade · *Bằng chứng:* Dùng cho khung chuẩn, mist_comp, grade_thuymac · *Nguồn:* OUT/style-frames/STYLE-FRAMES.md §Cach lam (Pass phu, Grade thuy mac)
- **R-RD-14** Mặt nạ chủ thể offline (khi ảnh đã qua Qwen-Edit nên proxy không còn khớp): ROI = mặt nạ proxy (kênh B aux) nới dilate hoặc khung box; trong ROI chọn điểm tối hơn nền, bão hoà hơn hoặc bị đổi so raw; loại vùng exclude; mở/đóng hình thái, lấp lỗ (tắt cho thân cuộn), giữ mảng lớn, feather.
  *Khi:* Cần mặt nạ chủ thể cho ảnh đã sửa bằng AI · *Bằng chứng:* Điểm yếu: khung chuẩn ăn mảng nước, khung chuẩn lấy cả mỏm đá tối, khung chuẩn vệt sương ở bờm · *Nguồn:* OUT/style-frames/STYLE-FRAMES.md §Grade v2 (Mat na cho style frame)
- **R-RD-15** Kiểm style frame mới so khung chuẩn không khí: python tools/styleframes.py compare <chuẩn> <khung> với ngưỡng luma 8, tương phản 8, bão hoà 10, bảng màu 12; DRIFT có chủ ý (đêm, đá trần chiếm khung) phải ghi lý do và soi mắt.
  *Khi:* Trước khi trình style frame/still cảnh · *Bằng chứng:* khung chuẩn luma −9,0; khung chuẩn −35,9 (đêm, chủ ý); khung chuẩn −11,1 · *Nguồn:* OUT/style-frames/STYLE-FRAMES.md §Doi chieu khung chuan
- **R-RD-16** Grade thuỷ mặc (bối cảnh): bão hoà theo sắc (lục ×0,5, lam ×0,55, đỏ son ×1,12 điểm màu duy nhất) → kéo sắc về bảng (#5E7480, #6E8467, #C89A5A, #B02E22) → đường cong mềm (đen 0,045, trắng 0,94) → split tone (bóng #1A1714, sáng #EFE6D3) → sương theo độ sâu → vân giấy thủ tục → tối viền ấm; LUT 33³ cho bước 1–4.
  *Khi:* Grade phong cách tranh thuỷ mặc · *Bằng chứng:* v1 → v2 được duyệt · *Nguồn:* OUT/style-frames/STYLE-FRAMES.md §Cach lam (Grade thuy mac)
- **R-RD-17** Tăng 24 → 48 fps cho chuyển động chậm (1–2 px/khung): ffmpeg minterpolate=fps=48:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1 đủ sạch, không cần RIFE; ~7 phút CPU/bản 4K; H.264 High 5.2 crf 15 bt709.
  *Khi:* Nội suy khung clip camera chậm · *Bằng chứng:* Soát 3 khung kề quanh thuyền/bờ/đỉnh đá: sạch, không ma, không rách; RIFE 4.9 có sẵn trong ComfyUI nếu cần · *Nguồn:* FB/saban-dem/PROGRESS.md §Buoc 5b §3
- **R-RD-18** Render chuỗi dài trong MỘT tiến trình Blender (mở .blend một lần, persistent data, bỏ qua khung đã có, xoá PNG 0 byte lúc khởi động) giữ khoá GPU suốt; ước lượng thời gian bằng vài khung mẫu cần cộng ~25 % vì đoạn nặng (dưới tán, nước xa) chậm hơn.
  *Khi:* Render cảnh nặng hàng trăm–nghìn khung · *Bằng chứng:* Mở .blend + áp đường bay 2 s, khung 1 = 15,4 s (gồm BVH); dự báo 4,1–4,5 h vs thực 5,5 h · *Nguồn:* FB/saban-dem/PROGRESS.md §Flycam 2 render day du + KET QUA v03b
- **R-RD-19** Nhiễu còn lại ~1 mức xám trên lá xa là nhiễu mẫu cố định theo màn hình (seed 0) + răng cưa lá dưới pixel; giảm bằng 64 spp + filter_width 2,0 + clamp_indirect 3 (nhiễu kết cấu 2,05→1,53) nhưng tốn ~2× (c3 63–72 s/khung) – thường không đáng.
  *Khi:* Cân nhắc tăng spp để chống chớp lá · *Bằng chứng:* c3 64 spp thr 0,02 fw 2,0: 63,5/71,5 s/khung so với c0 16,3/19,9 · *Nguồn:* FB/saban-dem/PROGRESS.md §KET QUA v07 bao cao A/B + §c4 phan du
- **R-RD-20** Preset EEVEE cảnh phong cảnh đã dùng cho bản cuối: TAA 8, filter 1,2 px, ray tracing màn hình nửa độ phân giải (max roughness 0,5, denoise), Fast GI 2 tia 8 bước 60 m, VSM (tia 2, bước 6, độ phân giải mặt trời tối đa 0,05, tầm 3000 m), tắt transparent shadow, cỏ DITHERED, sương = volume cũ với froxel 3 km (tile 8, 32 mẫu), mblur 1 bước shutter 0,5 qua vòng loop, world sun_threshold 1e5; Indirect Light keyframe 1→0,62 dưới tán; nước đục theo độ sâu (bỏ Bump, bỏ Volume Absorption, Glossy thường).
  *Khi:* Chuyển cảnh Cycles sang EEVEE để render nhanh · *Bằng chứng:* 30 phút/1008 khung, MAE xám so Cycles 4,9–22,2 (v02), độ sáng 0,95–1,02 · *Nguồn:* FB/saban-dem/PROGRESS.md §EEVEE Cai dat da chon + v02
- **R-RD-21** PNG 1080p Blender ~8,3 MB/khung (8,4 GB / 1008 khung); khi ổ thiếu chỗ: encode theo đoạn, giải mã lại đủ khung rồi mới xoá PNG đoạn đó, nối bằng stream copy.
  *Khi:* Render chuỗi PNG dài khi ổ đĩa hẹp · *Bằng chứng:* D: còn ~2 GB; 2 đoạn 1–555 + 556–1008, nối copy, giải mã lại đủ 1008 khung · *Nguồn:* FB/saban-dem/PROGRESS.md §EEVEE v02 §4
- **R-RD-22** Ở Cycles cảnh nặng, chi phí cố định mỗi khung (sync depsgraph/BVH/shader + lưu PNG) ~1,1 s (mblur tắt) – 1,7 s (mblur bật) bất kể spp/độ phân giải; GPU rơi 2–9 % giữa hai khung → sàn ~18–29 phút cho 1008 khung.
  *Khi:* Dự báo/đặt mục tiêu thời gian render chuỗi · *Bằng chứng:* SYNC1 320×180 1 spp mblur bật 1,71 s; SYNC0 1,10 s; trace + denoise ≈ 85–90 % ở R0 · *Nguồn:* FB/saban-dem/FAST_PIPELINE.md §1 + §4.1 + bảng C
- **R-RD-23** Preset Cycles nhanh 'F4' cho phong cảnh bay: 1280×720, 8 spp, adaptive 0,06, max_bounces 4 / diffuse 2 / glossy 2 / transmission 4 / transparent 6, auto_scrambling_distance, light tree tắt, volume step 4 / 128 bước, sương rẻ (DISTANCE + khối 20 km + bỏ noise), PNG nén 1, mblur bật, rồi upscale ffmpeg scale=1920:1080:flags=lanczos,unsharp=5:5:0.6.
  *Khi:* Cần render cảnh phong cảnh dài ≤ ~45 phút/1000 khung · *Bằng chứng:* 2,56 s/khung, 42,9 phút/1008 khung; SSIM rừng 0,866 so bản 28 spp (sàn nhiễu 0,972) – chưa đạt ngưỡng chất lượng 0,90 đặt ra nhưng được chọn làm bản nhanh · *Nguồn:* FB/saban-dem/FAST_PIPELINE.md §2.5 + §5 PICKED F4
- **R-RD-24** Shader địa hình 205 node, shader lá 2 noise, OIDN, Fast GI, bounces đều chỉ tốn ≤ 3 % mỗi cái → không đáng nướng/đơn giản hoá; chỉ sương thể tích, spp, transparent bounces, nước volume, light tree mới đáng chỉnh.
  *Khi:* Ưu tiên tối ưu render Cycles cảnh phong cảnh · *Bằng chứng:* A_terr −3 %, A_leaf −1 %, A_noden −1 %, A_fastgi −1 %, A_bnc −3 % · *Nguồn:* FB/saban-dem/FAST_PIPELINE.md §4.1 Ablation + Hệ quả
- **R-RD-25** Simplify texture limit không giúp tốc độ render cảnh phong cảnh (F7 = F1); các mẹo phổ biến (OptiX, giảm mẫu+denoise, Persistent Data, giảm bounce, instancing) chỉ giảm mẫu và sương là có tác dụng lớn.
  *Khi:* Chọn mẹo tăng tốc Cycles · *Bằng chứng:* F7 4,31 vs F1 4,30 s/khung; bounces/Fast GI/denoise/shader lá ≤ 0,4 s mỗi cái · *Nguồn:* FB/saban-dem/BAO-CAO-TOC-DO-flycam2-v07.md §3
- **R-RD-26** Video dài (~23 phút, 33 765 khung) render theo đoạn ~35–45 s, mỗi đoạn MỘT file trạm; ranh giới đoạn đặt trùng chỗ đổi file/bước nhảy thời gian trong ngày (lúc camera lặn mây) để che chuyển file; đoạn phủ khung đúng một lần; ghép cuối bằng concat demuxer -c copy và kiểm số khung từng đoạn + tổng.
  *Khi:* Render một cú máy rất dài qua nhiều bối cảnh · *Bằng chứng:* 36 đoạn, 33 765 khung ghép đủ · *Nguồn:* FB/saban-map/NOTES.md §P6 Da xong (Driver)
- **R-RD-27** Đổi tông vật liệu cả cảnh sau khi dựng bằng script hậu kỳ (p2d_warm): bảng remap màu terrain/trời/thẻ matte + Mix COLOR sepia ×0,15 toàn dải + sắc theo vùng bằng mặt nạ X thế giới (dốc 600 m); không đổi sương; CPU ~10 s/file.
  *Khi:* Kéo look cảnh 3D về bảng màu style frame đã duyệt · *Bằng chứng:* Sau vòng 2, still 4 trạm compare 'ok' với khung chuẩn của từng trạm. · *Nguồn:* FB/saban-map/NOTES.md §P2d Vat lieu AM
- **R-RD-28** Sửa lỗi cục bộ trong clip đã render: render lại chỉ đoạn khung lỗi rồi ghép vào clip bằng ffmpeg filter concat một lượt; kiểm bằng so khung (chỉ khung lỗi đổi, khung khác lệch trung bình < 0,11/255).
  *Khi:* Lỗi vài khung trong cú máy dài · *Bằng chứng:* Render lại f966–982 49 s GPU; chỉ f973–974 đổi (7,8 %/11,2 % điểm ảnh lệch > 8). · *Nguồn:* EP §Nhật ký 2026-11-30 (HANDOFF 2.1)
- **R-RD-29** Grade hai lớp: bối cảnh giữ nhạt/hư ảo, sinh vật đậm màu hơn để nổi; tách bằng pass mask/<asset> của Blender (mask tự vẽ chỉ để duyệt style frame), LUT riêng cho scene và subject.
  *Khi:* Grade phong cách thuỷ mặc trên render chân thực · *Bằng chứng:* Style frame v2 grade 2 lớp được duyệt làm chuẩn tập. · *Nguồn:* EP §Sinh vật của tập 2026-11-26
- **R-RD-30** Đo DRIFT màu/bão hoà của shot so với style frame của chính bối cảnh/trạm đó, không so mọi shot với một style frame chung.
  *Khi:* Kiểm màu nhiều bối cảnh khác nhau · *Bằng chứng:* Still khung chuẩn DRIFT bão hoà +14,5 so khung chuẩn, nhưng khung chuẩn đã duyệt cũng lệch khung chuẩn +26,2. · *Nguồn:* EP §Nhật ký 2026-11-30 (R&D A)
- **R-RD-31** Số compare/DRIFT 'ok' không đủ: luôn soi bằng mắt still/clip (lỗi màu mặt dưới cánh, con vật mất khỏi khung, bị cắt góc không bắt được bằng số).
  *Khi:* QC render so style frame · *Bằng chứng:* Nhiều lần compare 'ok' nhưng mắt thấy lỗi: mặt dưới cánh trắng, sinh vật không có trong khung, 6 trạm sa bàn số đạt nhưng mắt chưa đạt. · *Nguồn:* EP §Nhật ký 2026-11-30 (t2 v2 sf04, cá t3, P2d)
- **R-RD-32** 3D thủ tục bằng code (three.js PBR) có trần chất lượng ở da/lông/đá cận cảnh ('đá như đất nặn'); né bằng máy xa/ngược sáng; muốn cận cảnh chân thực cần model điêu khắc/scan hoặc AI.
  *Khi:* Chọn phương pháp dựng cho phim chân thực · *Bằng chứng:* Báo cáo bản 600 s: đá cận như đất nặn (4 shot), mặt nhân vật thần thoại không đọc ra mặt người. · *Nguồn:* TAP/review/bao-cao-q01t03-full.md §Điểm yếu
- **R-RD-33** Chuẩn bề mặt sinh vật chân thực: da/lông/vảy có displacement/bump, roughness thay đổi, SSS cho da; lông thú bằng hair curves (asset procedural_hair_node_assets.blend có sẵn của Blender); lông vũ có phiến khép (vane) chứ không sợi rời/thẻ cứng; mắt có giác mạc phản chiếu; tránh mặt như mặt nạ đỏ, bờm/râu thành khối trắng đặc.
  *Khi:* Dựng sinh vật look chân thực Cycles · *Bằng chứng:* TEAM.md, rút từ điểm yếu demo sinh vật dài v2. · *Nguồn:* FB/TEAM.md §Chuẩn chất lượng
- **R-RD-34** Khử nhấp nháy theo thời gian cho render code/real-time bằng cộng dồn mẫu (spp ≥ 2–3, lấy mẫu tích luỹ/siêu mẫu) và render chuỗi khung kiểm tra trước khi duyệt look.
  *Khi:* Look-dev render chân thực bằng engine tự viết · *Bằng chứng:* Engine PBR v03 thêm cộng dồn mẫu --spp khử nhấp nháy; shot mẫu spp≥3 được duyệt G2. · *Nguồn:* EP §Nhật ký 2026-11-13
- **R-RD-35** Duyệt chuyển động bằng playblast Workbench/EEVEE (phút); không render animatic Cycles; đóng băng thông số render vào preset, không A/B từng shot
  *Khi:* mỗi cú máy 3D · *Bằng chứng:* flycam 10 h đầu cuối (animatic Cycles ~2 h + A/B ~1,5 h); playblast 2 814 khung 4,7 phút · *Nguồn:* MEM:shot-speed-target-2h; FB/saban-dem/FAST_PIPELINE.md §0 + §2
