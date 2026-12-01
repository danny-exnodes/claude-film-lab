# Số đo V1 (mốc lịch sử)

Mọi số đo của sản xuất V1 có nguồn. Máy: máy chủ lab Windows 11, Intel Ultra 9 285K, 128 GB RAM, **RTX 5070 Ti 16 GB**
(driver 610.88), Blender 5.3 (Cycles OptiX), ComfyUI Desktop (torch cu130), trừ khi cột điều kiện ghi khác.
Số của V2 đo trên cảnh chuẩn: bench-v2.md cùng thư mục (#127); preset đóng băng: `tools/blender/render_presets.json`.
Nguồn và tiền tố: `docs/knowledge/README.md`. Số có ghi "ước" là ước lượng của nguồn, không phải đo.

## Hạ tầng: GPU, CUDA, Windows, đường dẫn, đĩa

| Hạng mục | Số đo | Điều kiện | Ngày | Nguồn |
|---|---|---|---|---|
| Sa bàn v1.2 (CPU Cycles) → v1.3 (OptiX + GN) | Dựng scene 748 s → 14 s; 5 ảnh 1600×900 ~7,5 phút → 53 s (9–12 s/ảnh 96 spp adaptive 0,02); orbit 72 khung 628 s → 210 s (2,9 s/khung 48 spp); bay 144 khung 2945 s → 397 s (2,6–2,8 s/khung); tổng ~1 h 20 → ~12 phút (tổng các bước, chưa gồm khởi động/chờ khoá/hậu kỳ – thực tế đo lại ~30 phút) | RTX 5070 Ti OptiX vs CPU 22 luồng; 354k instance; 960×540 cho chuỗi; VRAM app khác giữ 9,4 GB | 2026-11-28 | FB/saban-v13/PROGRESS.md §KET QUA v1.3 |
| Dọn đĩa máy chủ lab | C: 24,5 → 77 GB trống; D: 17,2 → 19 GB | người duyệt duyệt danh sách xoá | 2026-11-28 | EP §Nhật ký 2026-11-28 |
| Đĩa PNG Blender 5.3 mỗi khung 1080p | beauty 8-bit RGB ~8,3 MB · depth 16-bit ~2,1 · normal 16-bit ~6,2 | cảnh flycam đầy chi tiết, nén 1 | 2026-11-30 | tools/blender/fastrender.py |
| Dọn đĩa theo CLEANUP-2026-11-30 | ổ D: 23 → 43 GB trống | cleanup_2026-11-30.py --defer-agents --apply | 2026-11-30 | EP §Nhật ký 2026-11-30 |
| Dung lượng PNG khung 1080p Blender | ~8,3 MB/khung → 1008 khung ~8,4 GB | PNG 1080p Blender | 2026-11-30 | TAP/HANDOFF.md §0 |

## Quy trình, agent, duyệt, tải, giấy phép

| Hạng mục | Số đo | Điều kiện | Ngày | Nguồn |
|---|---|---|---|---|
| Tốc độ đọc lời bình tiếng Việt (VieNeu) | 2,6–2,75 âm tiết/s; 101 câu ≈ 1 047 âm tiết → 357,4 s tổng | VieNeu-TTS giọng Đức Trí, v3turbo, seed 1234 | 2026-11-14 | EP §Nhật ký 2026-11-14 (2, 5) |
| Cycles 1080p chân thực (demo sinh vật thân dài v2) | 18,6 s/khung; mục tiêu tối ưu ≈ 10 s/khung (adaptive sampling, OptiX denoise, shot xa ít sample); 12 528 khung ≈ 35–65 giờ GPU; H3 10 clip ≈ 3 giờ + 1 giờ nháp 480p | RTX 5070 Ti 16 GB, Blender 5.3 | 2026-11-26 | TAP/review/ke-hoach-blender.md §5 |
| Viewer GLB web | 164 M tam giác render/khung (lag) → 4,9 M, 135 fps sau sửa | three.js r186, ANGLE RTX 5070 Ti | 2026-11-28 | #105 |
| Blender MCP | ~2 s/lệnh nhỏ; Workbench still ~1,3 s; trần 300 s/lệnh | phiên headless --online-mode | 2026-11-30 | MEM:show-work-in-blender-gui |
| Quickcheck sa bàn EEVEE qua MCP | 6 góc trong 9,4 s | Blender EEVEE, MCP nền, sa bàn P1 | 2026-11-30 | EP §Nhật ký 2026-11-30 (quickcheck) |

## Sinh vật: ảnh → 3D, phôi, màu, giải phẫu

| Hạng mục | Số đo | Điều kiện | Ngày | Nguồn |
|---|---|---|---|---|
| Hunyuan3D 2.1 std (30 bước, octree 256) | 38–43 s/mesh; VRAM đỉnh 8,5–8,8 GB; GLB 2–5 MB; 137–278k tam giác | RTX 5070 Ti 16 GB, ComfyUI offline, máy ấm | 2026-11-26 | FB/hunyuan3d/README.md |
| Hunyuan3D 2.1 hi (50 bước, octree 512) | 173–183 s/mesh (VAE decode 114–118 s); VRAM 9,8 GB; GLB 13–18 MB; 773k–1 045k tam giác | như trên | 2026-11-26 | FB/hunyuan3d/README.md |
| Sa bàn v1.1 render Cycles CPU (161k instance) | 1600×900 80 spp 58–77 s/khung; dựng scene Python 441 s; orbit 960×540 8 spp 5,8–6 s/khung; đường bay 960×540 8 spp ~16,6–17 s/khung (144 khung ~40 phút); Hunyuan 7 núi + 3 nhà 41,3 phút, Qwen 12,5 phút; prep mesh ~1 phút/model | Cycles CPU 22 luồng + OIDN (cố ý tránh GPU sau TDR/BSOD), RTX 5070 Ti cho ComfyUI, octree 512/40 bước | 2026-11-27 | FB/saban-v11/NOTES.md §So do + v1.1c + v1.1d |
| Dọn phôi Hunyuan bằng công cụ Blender có sẵn | xoá 122/125 mảnh vụn (14 782 đỉnh) trong 5 s; Voxel Remesh 20 k ô; Subdivision ×3 + Shrinkwrap giữ gần đủ chi tiết (mất một phần tóc mảnh); lưới khung + Shrinkwrap trên phôi rồng làm mất 15 % đỉnh (tóc/râu) | Blender 5.3 không add-on, phôi hi 737 k tam giác | 2026-11-27 | EP §Nhật ký 2026-11-27 (thử công cụ phôi, sinh vật thân rắn p1) |
| Phôi thuyền Hunyuan3D 2.1 + concept Qwen-Image | Hunyuan3D octree 512, 40 bước: 192 s GPU; 2 ảnh concept Qwen-Image ~5 phút GPU | RTX 5070 Ti, ComfyUI local | 2026-11-28 | FB/saban-dem/PROGRESS.md §Buoc 5 B |
| TRELLIS.2 phôi sinh vật | 15–53 s/con, +8 GB VRAM, 0 sự cố driver; lưới thô 2–11 M → remesh udf 768 + decimate 0,7 M; chỉ màu đỉnh, chưa UV; ~19 phút GPU cả thử nghiệm | TRELLIS.2 int8 node lõi ComfyUI, thuần torch, RTX 16 GB | 2026-11-30 | EP §Nhật ký 2026-11-30 (R&D B) |

## Rig, chuyển động, lông, FX sinh vật

| Hạng mục | Số đo | Điều kiện | Ngày | Nguồn |
|---|---|---|---|---|
| Rig chim TRELLIS.2 t2 | 947 k tam giác + LOD1 200 k; rig 96 xương; trượt ngón ≤ 0,001 mm, 0 key LINEAR, đuôi trễ 3 khung; giãn cánh 4,3–5,8 % (đỉnh vỗ/hãm 11 %); ~10,5 phút GPU | Blender 5.3, phôi TRELLIS.2 remesh udf, chưa UV | 2026-11-30 | EP §Nhật ký 2026-11-30 (t2) |
| Rig sinh vật thân dài từ phôi TRELLIS.2 | t2: LOD0 983 k / LOD1 200 k, rig 163 xương (36 sống B-spline, 73 tóc/râu lò xo), trượt chân ≤ 0,16 mm, ~34 phút GPU; t3: 994 k, 5 action, ~23 phút GPU; cạnh bờm giãn 14–87× khi quay đầu | Blender 5.3, RTX 16 GB | 2026-11-30 | EP §Nhật ký 2026-11-30 (sinh vật thân rắn t2, t3) |

## Ảnh/video AI: Qwen-Image/Edit, H3, MoGe/DA3, SeedVR2

| Hạng mục | Số đo | Điều kiện | Ngày | Nguồn |
|---|---|---|---|---|
| MiniMax H3 (ước đo tay) | ~9–10 s/bước, 20 bước; clip 10 s ≈ 205–220 s | RTX 5070 Ti | 2026-11-25 | MEM:local-ai-tools |
| Qwen-Image-Edit 2511 thời gian/ảnh (1 MP) | Lightning 4: 17–22 s · Lightning 8: 27–34 s · 40 bước cfg 4: 240–250 s · + ảnh tham chiếu: +5–15 s | RTX 5070 Ti, máy ấm | 2026-11-26 | FB/qwen-edit/README.md |
| Qwen-Edit nhất quán khung liền nhau (MAD 0–255, 960×540, turntable lệch 5°/khung) | Blender gốc 3,5 · denoise 1.0: 6,5–8,1 · 0,75: 4,4–4,7 · 0,6: 3,9–4,3 | cùng seed/prompt | 2026-11-26 | FB/qwen-edit/README.md §Kết quả 5 |
| Qwen-Image (qwen-t2i) 1664×928 30 bước | ~135 s/ảnh; ảnh đầu phiên lâu hơn (nạp 20 GB) | RTX 5070 Ti | 2026-11-26 | docs/RUNBOOK.md §ComfyUI |
| H3 768p 8 s 20 bước | > 40 phút (bị ngắt ở 2 400 s) | RTX 5070 Ti, TdrDelay mặc định → sau đó 60 s | 2026-11-27 | #100 |
| Phối cảnh 3D từ một ảnh: MoGe-3 vs Depth Anything 3 | MoGe-3 ViT-L fp16 ~3 s/lần, VRAM đỉnh 2,3–3,2 GB, GLB d2 ~13 MB; DA3 Mono-Large ~2 s/lần, VRAM ~2,1 GB; 18 lần MoGe+DA3 tổng 40,7 s; Qwen 4 ảnh 423 s | RTX 5070 Ti, ComfyUI node lõi, ảnh 1664×928/1672×941 | 2026-11-27 | FB/geometry-test/PROGRESS.md §Nhat ky |
| Lấp lỗ một vòng cho panorama MoGe (fill_loop) | lỗ 7,68 % → 1,48 % ở dolly 60 m | panorama a3501, MoGe pano qua ComfyUI | 2026-11-27 | FB/env360/PROGRESS.md §DA XONG |
| GPU mỗi bối cảnh matte 2.5D | 3 plate + 1–2 plate hero Qwen ≈ 10–15 phút (~2–2,5 phút/ảnh 1664×928); Hunyuan 1–3 seed ≈ 2–4 phút (~40 s/seed + nạp model); Blender CPU 1920×1080 64 spp 15 s–2 phút/ảnh | RTX 5070 Ti cho Qwen/Hunyuan; render Cycles CPU | 2026-11-27 | FB/dan-te/LOCATION-RECIPE.md §1, §5 + FB/loc-b/README.md |
| MoGe-3 panorama + perspective | Perspective 2,0–3,1 s, VRAM 2,3–3,2 GB; panorama 2048×1024 (split 1024, refine 3) 61 s, 4,2 GB, d1 2,0 M đỉnh (85 MB GLB), d2 0,51 M (24 MB); lấp lỗ một vòng: Qwen-Edit 28 s + MoGe 2 s + render CPU 4 s | RTX 5070 Ti, ComfyUI | 2026-11-27 | OUT/env360-test/PROCESS.md §Do thuc te + Ket luan 4 |
| H3 r2v 480p 8 s | 420 GPU s | MiniMax H3 local ComfyUI, RTX 16 GB, sau TdrDelay=60, có mốc 0/4/7,9 s | 2026-11-27 | EP §Nhật ký 2026-11-27 (s64 v5.2 nháp) |
| Qwen-Edit khung khoá pilot | 28 ảnh ~15 phút GPU (~32 s/ảnh); 56 dòng ledger comfy:qwen-edit | Qwen-Image-Edit 2511 fp8mixed local ComfyUI, RTX 16 GB | 2026-11-27 | EP §Nhật ký 2026-11-27 (thử cách 1) |
| MoGe-3 ViT-L vs Depth Anything 3 Mono-L dựng lưới từ ảnh | lưới ~1 M đỉnh, 1,5–3 s/ảnh, VRAM ~2–3 GB; MoGe-3: biên sắc, có FOV + normal + mask trời, orbit ±5° + dolly 8 % sạch, ≥ 8° lộ lỗ sau vách; DA3: biên mềm, kéo vệt, mask trời nhầm biển mây, không FOV | ComfyUI local RTX 16 GB, ảnh ~1672×941; tổng ~7,8 phút GPU cả thử nghiệm | 2026-11-27 | EP §Nhật ký 2026-11-27 (MoGe vs DA3) |
| Qwen-Edit + LoRA Multiple Angles | ~19 s/ảnh | Lightning 4 bước, ComfyUI local RTX 16 GB | 2026-11-27 | EP §Nhật ký 2026-11-27 (sinh vật chim p2) |
| Sa bàn v0 từ ảnh Qwen qua MoGe | heightfield 3 km (ô 2,3 m, cao ≤ 337 m), chỉ 44,5 % ô có ảnh thật; vách đứng còn 2 %; texture nhoè 30–90 lần khi bay thấp; MoGe panorama 61 s; 1 vòng lấp lỗ giảm lỗ 7,7 % → 1,5 %; dịch máy ≤ 20 m gần như không lộ thêm; ~35–40 phút GPU | Qwen-Image + MoGe local, Blender; ảnh 'nhìn từ trên' thực ra xiên ~31° | 2026-11-27 | EP §Nhật ký 2026-11-27 (sa bàn 3D v0) |
| Clip H3 r2v cận cảnh – cấu hình đạt | 768p, 20 bước, không turbo, seed 4242; 6,58 s ~21,8 phút GPU; 5,17 s ~13,9 phút | MiniMax H3 local ComfyUI, RTX 5070 Ti 16 GB; ref = concept cắt cận + ảnh Qwen + turntable + ảnh bối cảnh | 2026-11-27 | TAP/HANDOFF_2026-11-27.md §2 Clip cận cảnh; EP §Nhật ký 2026-11-27 (thử H3 thuần) |
| Quét 360 Qwen-Edit + MoGe trên nền 3 km | RMSE tần số thấp so bố cục: 1 view 28,6 m → vòng 1 29,1 m → vòng 2 29,7 m; độ nhám cao tần 0,57 → 0,82 → 1,02 m (bố cục 0,45 m); sai số MoGe RMS sau căn affine 32 m (1 view), 22–84 m (vòng 1), 13–38 m (vòng 2); độ phủ ô thấy rõ 94,7 % → 99,7 %; địa hình tháp 52,2 % → 96,2 % | RTX 5070 Ti; 34 qwen-edit (30 s/ảnh), 30 MoGe (2 s, VRAM 2,5–2,8 GB), ~110 render EEVEE (~1 s); ≈ 19 phút GPU, 24 phút giữ khoá; camera cách tâm 4,8 km, 1328² | 2026-11-28 | FB/saban-pipeline/PIPELINE.md §6 |
| Thời gian GPU từng bước quét đất sét | EEVEE render 1,1 s/ảnh 1328²; Qwen-Edit lightning 8 ~30 s/ảnh; MoGe ~2 s/ảnh (VRAM 2,5 GB); một vòng 10 view ~361–364 s GPU | RTX 5070 Ti, ComfyUI offline, Blender 5.3 EEVEE headless | 2026-11-28 | FB/saban-360/PROGRESS.md §Trang thai + Tong GPU |
| Nội suy MiniMax H3 khung đầu + khung cuối cho flycam 8 s | 1601,5 s GPU (26,7 phút) cho 192 khung 1344×768, 768p 20 bước (ước của comfy.py 18,1 phút: thực tế chậm ~1,5×) | RTX 5070 Ti, ComfyUI local h3-i2v --seconds 8 --res 768p --steps 20 | 2026-11-29 | FB/saban-dem/PROGRESS.md §Buoc 5b §1 |
| Upscale SeedVR2 3B int8 1080p → 4K | chunk 9 khung = 100 s (~10,6 s/khung); chunk 21 = 272 s (13 s/khung, tràn VRAM sang RAM); auto chunk chỉ 1 khung/chunk (145 s/9 khung); bản A 4 đoạn × ~598 s = 39,9 phút (12,5 s/khung) cho 192 khung; PSNR (4K thu nhỏ vs gốc 960×540) 37,6–38,2 dB; năng lượng tần số cao gấp ~20–30× Lanczos | RTX 5070 Ti, ComfyUI node lõi nodes_seedvr.py (seedvr2_3b_int8_convrot + seedvr2_ema_vae_fp16), 1 bước euler cfg 1, VAE tiled 512/128, mẫu lab; 101 GB RAM | 2026-11-29 | FB/saban-dem/PROGRESS.md §Buoc 5b §2 |

## Máy quay, đường bay, bố cục

| Hạng mục | Số đo | Điều kiện | Ngày | Nguồn |
|---|---|---|---|---|
| Phân bố cỡ cảnh/chuyển động sau DoP (71 shot, 600 s) | crane 11, dolly 17, pan 7, pull-out 5, push-in 10, static 6, tilt 12, track 3; close 10, extreme-close 4, extreme-wide 26, insert 2, medium 12, wide 17; 39/71 shot đổi | Phim tài liệu-thần thoại núi sông 10 phút | 2026-11-26 | TAP/review/dop-pass.md §Số liệu |
| Flycam sa bàn đầy đủ (rừng, nước, sương volume 90 km, thuyền) 1920×1080 | ~16,3 s/khung, 192 khung ~52 phút; 4K 128 spp 240 s (flycam) / 149 s (3/4); encode libx264 crf 14 ~5 s | RTX 5070 Ti, Cycles OptiX 28 spp adaptive 0,04 OIDN, ~4,7 M tam giác + instance | 2026-11-28 | FB/saban-dem/PROGRESS.md §Buoc 5 B |
| Flycam FPV 917 khung 1080p Cycles (v03b) | 20 021 s = 5 h 34 ph; trung bình 21,8 s/khung (trung vị 20,4; min 9,2; max 44,4); dưới tán/nước nặng hơn mẫu ~25 % (dự báo 4,1–4,5 h) | RTX 5070 Ti, Cycles OptiX 28 spp adaptive 0,04, OIDN, motion blur shutter 0,5, một tiến trình Blender persistent data, 286k instance + volume sương | 2026-11-29 | FB/saban-dem/PROGRESS.md §KET QUA Flycam 2 v03b |
| EEVEE flycam 1008 khung 1080p (286k instance) | v01 1797 s = 29,95 phút (1,78 s/khung); v02 1823 s = 30,4 phút (1,81 s/khung); --anim không mblur TAA 8 1,15–1,3 s/khung (19–22 phút); --loop không blur 1,63, có blur 1,80; mỗi mẫu TAA ~0,05 s; 480×270 chỉ nhanh hơn 1080p 8 %; Cycles R0 15,2 s/khung = 4,3 h (EEVEE nhanh ~8,6×) | RTX 5070 Ti, Blender 5.3 EEVEE, TAA 8, VSM, Fast GI, froxel sương 3 km, shader cache nóng (lạnh +24 s khung đầu) | 2026-11-30 | FB/saban-dem/PROGRESS.md §EEVEE Ket qua do + KET QUA BAN CUOI + v02 §4 |
| Spine flycam toàn tuyến | tỉ lệ 6 m/里: FAST 192 s đỉnh 557 m/s; MID 291 s; theo cấu hình tốc độ v07 17 phút → xương sống 120 s không khả thi; spine_v02 = 1 407 s, 9 lần lặn biển mây (7 giấu bước nhảy), roll max 12,7°, yaw p95 16,7°/s; ước render F4 ~1 220–1 407 phút GPU, 35 đoạn ≤ 45 phút; macro 10 m 44 × 10 km dựng 39 s CPU | Sa bàn DEM ghép nhiều ô, preset F4 | 2026-11-30 | EP §Nhật ký 2026-11-30 (P0, P1) |
| Render sa bàn toàn tuyến preset F4 theo đoạn | 36 đoạn ~40 s, 3,2 s/khung (đoạn thử) → ~1,5 s/khung hàng đợi, VRAM 6,9 GB; ước 15 h GPU; ghép 23:26,88 (33 765 khung 1080p); 36/36 OK 0 FAIL | Blender Cycles F4 (720p 8 spp phóng 1080p), RTX 16 GB, sa bàn DEM 42 × 10 km | 2026-12-01 | EP §Nhật ký 2026-11-30/12-01 (P6) |

## Bối cảnh: địa hình, DEM, nước, matte 2.5D

| Hạng mục | Số đo | Điều kiện | Ngày | Nguồn |
|---|---|---|---|---|
| Ước tính một bối cảnh theo quy trình ảnh → heightfield → Blender | ~20–25 phút GPU (không tính chờ khoá) + ~15 phút CPU; clean plate 3×2,0 phút; ảnh bản đồ 2×3,3 phút; pano 16 view ~9 phút; dựng Blender ~1,5 s/khung 960×540 20 spp; thời tiết ~2 s/khung | RTX 5070 Ti, Qwen-Image 1664×928 / 1536², [ước] cho một số bước | 2026-11-27 | OUT/env360-test/PROCESS.md §Quy trinh de xuat |
| Render clay sa bàn DEM 3×3 km (4,5 M tam giác) | 4 ảnh 1600×900 96 spp + turntable 144 khung 960×540 40 spp = 138 s (~0,9 s/khung turntable); nháp 640×360 0,6 s/ảnh | RTX 5070 Ti, Cycles OptiX, qua khoá gpu_run | 2026-11-28 | FB/saban-dem/PROGRESS.md §Nhat ky 19:55-19:59 |
| Lọc xói mòn heightfield (erosion_filter) ảnh hưởng chỉ số lớp đỉnh | amp0 11 m, λ0 190 m: +0,09 lớp/tia; tổng v1.1d 0,809 → v1.2 1,302 lớp đỉnh/tia; dốc > 45° 29,4 → 58,8 % | 300 máy bay 170 m AGL seed 4 (layers_report/layers_quick), heightfield 3 km | 2026-11-28 | FB/saban-v12/NOTES.md §So do v1.1d -> v1.2 |
| Sinh núi SPL-K (stream-power trạng thái dừng + điểm hút cockpit) và render sa bàn v1.4 | SPL-K 2048² 71 s; dựng scene + lưu .blend 16 s (524k instance); 5 ảnh 1600×900 48 s; orbit 72 khung 232 s (3,2 s/khung); bay 144 khung 449 s (3,1 s/khung); tổng ~14 phút; .blend 520 MB; VRAM Blender 6,2–6,7 GB; 4,0 s/khung so với 2,9 của v1.3 do lưới 4,19 M đỉnh | RTX 5070 Ti Cycles OptiX, 960×540 cho chuỗi, heightfield 2048² (cell 1,46 m) | 2026-11-28 | FB/saban-v14/NOTES.md §Ket luan v1.4 |
| Chỉ số 'trùng điệp' (số đường đỉnh nhìn thấy/tia) DEM thật vs địa hình AI/thủ tục | heightfield AI v1.1d 0,81; +xói mòn 0,83; DEM Tràng An 1,52 (+xm 1,59); DEM Hà Giang 1,35 (+xm 1,45) = DEM gấp 1,7–1,9 lần; dốc >45°: v1.1d 30,9 %, DEM TA 18,4 %, DEM HG 11,4 %, TA+hàm vách 23,1 % | 300 máy bay 170 m AGL như nhau, nhìn trong 1,5 km, heightfield 3 km | 2026-11-28 | FB/terrain-test/PROGRESS.md §KET LUAN |
| Sinh + render dãy núi đất sét | Sinh địa hình lưới 2001×801 ô 1 m (3,2 M tam giác) 10–15 s CPU; nháp 4 góc 800×450 ~3 s GPU; render cuối 4 ảnh 1600×900 96 spp + turntable 144 khung 960×540 40 spp ~130 s/dãy (0,8 s/khung turntable); GLB web 805 602 tam giác 19,4 MB | RTX 5070 Ti, Cycles OptiX, qua gpu_run | 2026-11-28 | FB/range-clay/PROGRESS.md §Nhat ky |
| Sóng chân/vệt nước numpy_wake | 0,2 s cho 84 khung (lưới 521×281 ô 5 cm, c = 1,7 m/s); clip 84 khung 960×540 20 spp 164 s (1,9 s/khung) | CPU numpy; render Cycles CPU 22 luồng | 2026-11-28 | FB/water-test/PROGRESS.md §3 |
| Mantaflow lội nước cận cảnh | Miền 12×6×3 m res_max 224 (ô ~5,4 cm), bake 72 khung 112 s CPU, cache 0,65 GB (OpenVDB + BOBJECT); render 960×540 20 spp 2,2 s/khung | Blender 5.3, CPU 22 luồng; spray + foam | 2026-11-28 | FB/water-test/PROGRESS.md §4 |
| Sa bàn v1.1 thủ tục | 98 nhà sàn Hunyuan, 42 đỉnh Hunyuan, 5 dãy karst; GPU ComfyUI ~54 phút (Qwen + Hunyuan 7 núi + 3 nhà); kiểm va chạm đường bay min 170 m tới khối, 138 m tới địa hình | ComfyUI local + Blender CPU | 2026-11-28 | EP §Nhật ký 2026-11-28 (sa bàn v1.1) |
| Thử nước Blender | Mantaflow 12×6×3 m bake 112 s, cache 0,65 GB: đạt xa/trung cảnh, cận cảnh cần FLIP Fluids; nước shader (lòng sông + hấp thụ theo độ sâu + gợn theo dòng + bọt/bờ ướt) đủ dùng không cần add-on trả tiền | Blender 5.3 máy chủ lab | 2026-11-28 | EP §Nhật ký 2026-11-28 (thử công cụ miễn phí) |
| So 3 bộ sinh dãy núi thủ tục | lớp đỉnh: SPL-K stream-power 1,324 (sống liền có yên ngựa); mạng sống Poisson+MST 1,10 (chỏm tròn rời); DEM + hàm vách 0,75 (mềm). Núi một mesh 2048²; GLB web 2,6 M tam giác | Blender + numpy, render OptiX | 2026-11-28 | EP §Nhật ký 2026-11-28 (sa bàn v1.4) |
| Dãy núi đất sét thủ tục | sinh địa hình 10–16 s/dãy, render 130 s/dãy OptiX, ~32 phút cả phiên agent; A: đỉnh cô lập 0 %, yên/đỉnh 0,69, sống liền 86 %; A2 cắt chóp chân: dốc > 45° sườn dưới 88,7 → 27,7 % | Blender OptiX RTX 16 GB | 2026-11-28 | EP §Nhật ký 2026-11-28 (bước 1, 1b) |
| Sa bàn DEM đất sét + sông | S1 thung lũng thật co 1/1,8, đỉnh 423 m; render OptiX ~7 phút GPU, ~32 phút đồng hồ; bước sông ~19 phút đồng hồ, GPU 2,7 phút; khoét 2–6 m chỉ trong dải sông (3,1 % ô) | DEM Copernicus N22E103 + ESA WorldCover, Blender OptiX | 2026-11-28 | EP §Nhật ký 2026-11-28 (bước 2, 2b) |
| Sa bàn bước 4 mép nước + khí quyển | thềm nông 10–32 m sâu 0,7–1,4 m, lòng hồ 3,8–5,8 m; 511 đá tảng, 3 135 cuội, 36 thân cây đổ, 5 106 cụm lau; sương Volume Scatter theo độ cao, nắng 11° ngược sáng; OptiX ~23 phút GPU, ~55 phút phiên; GLB 3,93 M | Blender Cycles OptiX RTX 16 GB | 2026-11-28 | EP §Nhật ký 2026-11-28 (bước 4) |

## Rải instance, LOD, Geometry Nodes

| Hạng mục | Số đo | Điều kiện | Ngày | Nguồn |
|---|---|---|---|---|
| Render sa bàn có 214k instance cây (bước 3) | 5 ảnh 1600×900 96 spp 5–10 s/ảnh; turntable 960×540 32 spp 2,2 s/khung (lod1 cố định); 4K 128 spp 28–41 s/ảnh; chạy cuối 490 s | RTX 5070 Ti, Cycles OptiX, 4,51 M tam giác địa hình + 214k instance, không volume | 2026-11-28 | FB/saban-dem/PROGRESS.md §Buoc 3 Chi so |
| Sa bàn bước 3 vật liệu + rừng | 214k instance GN (88,6k cây tán tròn, 5,1k thông, 33k bụi, 87,5k cỏ/lau), đá lộ 9,4 % sườn dốc; OptiX ~10,5 phút GPU, ~40 phút phiên; GLB 3,77 M tam giác | Blender Cycles OptiX RTX 16 GB, asset CC0 Poly Haven | 2026-11-28 | EP §Nhật ký 2026-11-28 (bước 3) |
| A/B chống chớp LOD (24 khung 1080p) | c0 (LOD theo cam) 18,1/19,9 s/khung, đổi LOD 16,3/khung; c1 (ngưỡng ×3) 41,5/40,5 s; c4 (LOD đóng băng) 11,4/14,2 s/khung, 0 đổi LOD; VRAM max ~10,2 GB cả ba (gồm ~5,8 GB app khác) | RTX 5070 Ti, Cycles OptiX 28 spp thr 0,04, mblur, seed 0, 286 076 instance | 2026-11-29 | FB/saban-dem/PROGRESS.md §A/B lan 2 |
| Sàn chi phí đồng bộ instance mỗi khung | 286 076 instance ~1,0–1,7 s/khung ở mọi engine (Cycles/EEVEE) | Blender 5.3, sa bàn S1 v07, RTX 16 GB | 2026-11-30 | TAP/HANDOFF.md §3 |

## Không khí, ánh sáng, sương

| Hạng mục | Số đo | Điều kiện | Ngày | Nguồn |
|---|---|---|---|---|
| Render sa bàn có volume sương 90 km (bước 4) | 7 ảnh 1600×900 96 spp + turntable 144 khung 960×540 32 spp = 691 s; 4K 128 spp 111–120 s/ảnh; nháp 7 góc 960×540 ~31 s | RTX 5070 Ti, Cycles OptiX, Volume Scatter 90 km × 600 m | 2026-11-28 | FB/saban-dem/PROGRESS.md §Buoc 4 (tiêu đề) |
| Chi phí volume nước trên GPU | 4 khung bay 960×540 48 spp: 2,75 s/khung (không volume) vs 3,0 s/khung (có volume) = ~8 % | RTX 5070 Ti OptiX; trên CPU v1.2 volume là nút cổ chai (bay 30 s/khung) | 2026-11-28 | FB/saban-v13/PROGRESS.md §Bo sung cuoi phien |
| Ablation chi phí Cycles flycam (R0 15,2 s/khung) | sương thể tích ~8,8 s/khung (−68 % khi bỏ); spp 28→10 −53 %; transparent bounces 16→6 −17 %; nước đơn giản −15 %; light tree tắt −9 %; mblur tắt −8 %; địa hình/lá/bounces/Fast GI/denoise ≤ 3 %; step rate/max steps sương không đổi (12,9 vs 13,0 s); sàn đồng bộ 1,1–1,7 s/khung | RTX 5070 Ti, 1080p, 24 khung rải đều, 286k instance, 407 M tam giác instance, sương 90 km × 600 m | 2026-11-30 | FB/saban-dem/PROGRESS.md §Toi uu toc do Phat hien chinh; FB/saban-dem/FAST_PIPELINE.md §4.1 bảng Ablation |
| Biến thể sương thể tích Cycles (so R0 12,9 s/khung) | DISTANCE sampling đơn lẻ 231,9 s/khung (+1691 %, SSIM 0,997); step 4/128 12,0 (SSIM 1,000); khối 20 km 11,6 (0,994); DISTANCE+bỏ noise+step 2/256 8,5 (0,987); DISTANCE+20 km+step 4/128 11,0; bỏ tia bóng 12,6; mật độ hằng 5,8 (0,938); M_aggr_nn (DISTANCE+20 km+bỏ noise+step 4/128) 8,3 s (−36 %, SSIM 0,986); sàn nhiễu seed SSIM 0,972 | RTX 5070 Ti, 1080p 28 spp, 4 khung 110/330/410/625 | 2026-11-30 | FB/saban-dem/FAST_PIPELINE.md §5 bảng B ablation |
| Thể tích Cycles biased vs unbiased | unbiased cho mây sắc nét hơn nhưng chậm gấp ~7 lần; dùng biased step rate 0,2 (v1) / 1,0 (v2), volume bounce 1 | Cycles OptiX RTX 5070 Ti, biển mây thủ tục ~7,5 × 7,2 km |  | PRJ/demo-chuc-long/DESIGN.md §6; demo-chuc-long-v2/DESIGN.md §7 |

## Render, preset, ghép, grade, video dài

| Hạng mục | Số đo | Điều kiện | Ngày | Nguồn |
|---|---|---|---|---|
| Thời gian render khung three.js PBR (headless Chrome) | ~6,8 s/khung 960×540; ~29 s/khung 1080p siêu mẫu 1,5; shot 10 s ≈ 27 phút nháp, 1–2 giờ bản cuối | Engine PBR code (HDR+ACES, IBL, bóng PCF, SSAO, sương, nước phản xạ, cỏ/thông instanced), máy cloud CPU | 2026-11-12 | EP §Nhật ký 2026-11-12 (thử kỹ thuật) |
| Render shot mẫu three.js có cộng dồn mẫu | ~20 s/khung (120 khung 960×540 spp≥3); 1080p gốc ≈ 45 s/khung ≈ 27 giờ cho 90 s; 2 tiến trình song song spp 1 ≈ 8 s/khung hiệu dụng | three.js 0.186.1 headless Chrome, container cloud | 2026-11-14 | EP §Nhật ký 2026-11-13/14 |
| Bản dựng 600 s three.js | 14 400 khung 960×540 spp 2 (12 240 mới + 2 160 tái dùng); mỗi shot ~2–4 giờ máy; final 1920×1080 phóng từ 960×540 (lanczos + unsharp), −14,2 LUFS, đỉnh −1,2 dBFS | Container cloud, 16 đợt ≤ 100 phút | 2026-11-15 | EP §Nhật ký 2026-11-15 |
| three.js headless Chromium không GPU | render gốc 1080p ≈ 45 s/khung → ≈ 180 giờ cho 14 400 khung (không khả thi); bản cuối 960×540 spp 2 phóng 1080p; ≈ 30 giờ render cho 12 240 khung | 4 nhân CPU container cloud | 2026-11-15 | TAP/review/bao-cao-q01t03-full.md §Kỹ thuật |
| Blender xử lý mesh image-to-3D (nhập + thống kê + giảm mặt + 5 ảnh 1080p + turntable 72 khung) | 88–102 s/mesh (still ~4 s, turntable ~66 s, decimate 1M → 200k 10 s) | Blender 5.3, Cycles GPU | 2026-11-26 | FB/hunyuan3d/README.md |
| Still thử look realistic Blender | ≈ 15 s/khung 1080p | Blender Cycles, look realistic (HDRI, PBR), máy chủ lab RTX | 2026-11-26 | EP §Nhật ký 2026-11-26 (1 công cụ) |
| Video thử sinh vật rồng Blender Cycles | 8 s clip: v01 37 phút GPU; v02 ~90 phút GPU | Blender Cycles, sương volume, RTX 16 GB máy chủ lab | 2026-11-26 | EP §Nhật ký 2026-11-26 (demo sinh vật thân rắn) |
| Sa bàn v1 dựng + render Cycles CPU | 1280×720 48 spp 30–38 s/khung; dựng + 5 khung 247 s; 91 429 instance; .blend 226 MB; GPU ComfyUI: Qwen-edit 162 s + Qwen-t2i 495 s + MoGe 16 s + Hunyuan 694 s = 1 366 s | Cycles CPU (Blender chạy CPU qua khoá GPU), RTX 5070 Ti cho ComfyUI | 2026-11-27 | FB/saban-v1/PROGRESS.md §Da xong 5–6 |
| Modular Tree 5.6 quick_generate headless | Chạy được trong nền nhưng ra mesh 42 triệu tam giác | bpy.ops.mtree.quick_generate(preset=RANDOM/OAK/PINE/WILLOW) mặc định | 2026-11-27 | FB/asset-kit/PROGRESS.md §CON LAI 4(b) |
| Model chim lớn Blender v4.1/v4.2 | 773 k tam giác, LOD1 339 k (v4.1) / 167 k (v4.2); turntable ~10 phút GPU; v4.2 dựng + clip ~22 phút GPU | Blender Cycles RTX máy chủ lab | 2026-11-27 | EP §Nhật ký 2026-11-26/27 |
| EEVEE vs Cycles OptiX với 350k instance (v1.3) | EEVEE 27–47 s/khung; Cycles OptiX 960×540 32 spp 2,6–3,3 s/khung | RTX 5070 Ti, Blender 5.3, LOD theo camera (chưa đóng băng) | 2026-11-28 | FB/saban-v13/NOTES.md §Ket luan + PROGRESS.md §6 |
| Scatter Geometry Nodes vs object Python | 354k instance GN Instance on Points: dựng 748 s → 14 s; cả pipeline sa bàn v1.2 ~1 giờ 20 → v1.3 ~12 phút (con số 12 phút sau đó ghi là không phải wall-clock, cần đo lại) | Blender 5.3, Cycles OptiX GPU RTX 16 GB máy chủ lab | 2026-11-28 | EP §Nhật ký 2026-11-28 (sa bàn v1.3, v1.4) |
| Flycam sa bàn chất lượng đầy đủ | 192 khung 1920×1080 24 fps OptiX ~52 phút (16,3 s/khung), tổng GPU ~76 phút; FPV 917 khung 1080p ≈ 15 s/khung, 5 giờ 34 phút một tiến trình | Blender Cycles OptiX RTX 16 GB, sa bàn ~200–290k instance | 2026-11-29 | EP §Nhật ký 2026-11-29 (bước 5, flycam 2) |
| Preset Cycles nhanh F0–F9 cho flycam 1008 khung | F1 1080p 10 spp 4,30 s/khung (72 phút, SSIM rừng 0,881); F2 720p 14 spp+upscale 3,23 s (54 phút, 0,877); F3 1080p 6 spp 3,34 s (56 phút); F4 720p 8 spp+upscale 2,59 s (43,5 phút, SSIM 0,866); F5/F6 1080p 16 spp adaptive cao 5,7 s (95 phút, 0,888); F7 F1+texture limit 1024 4,31 s; F8 720p 12 spp mblur tắt Fast GI 2,55 s nhưng SSIM 0,576; F9 không sương 1,38 s (SSIM 0,567); F0 1080p 10 spp không sương 2,17 s (SSIM 0,813) | RTX 5070 Ti, VRAM nền 7,5–10,2 GB, Cycles OptiX, bounces 4/2/2/4, tp6, LT tắt, sương M_aggr_nn, lod path, seed 0, mblur bật trừ F8/F9 | 2026-11-30 | FB/saban-dem/FAST_PIPELINE.md §5 bảng A |
| Render đầy đủ preset F4 (720p 8 spp + upscale) 1008 khung | trung bình 2,56 s/khung (trung vị 2,50, min 2,00, max 3,80), tổng 42,9 phút, wall 2578 s, 0 cảnh báo topology; mp4 110,2 MB | RTX 5070 Ti, Cycles OptiX 1280×720 8 spp thr 0,06, hooks mist_cheap+mist_box, step 4/128, PNG nén 1, upscale Lanczos+unsharp | 2026-11-30 | FB/saban-dem/FAST_PIPELINE.md §5 Render day du v07 preset best |
| Nội suy 12→24 fps trên khung rừng (so khung thật) | ffmpeg minterpolate mci: SSIM 0,907, PSNR 31,9 dB, 0,54 s/cặp; blend đơn giản: SSIM 0,759, 26,3 dB, 0,05 s/cặp | CPU, 10 khung R0 liên tiếp dưới tán 1080p | 2026-11-30 | FB/saban-dem/FAST_PIPELINE.md §5 bảng E |
| So sánh tốc độ render cú flycam 1008 khung 1080p | Cycles R0 28 spp ~4 h 15 phút (15,2 s/khung); Cycles nhanh F4 43 phút (6×); EEVEE v01 30 phút (8,5×); EEVEE v02 30,4 phút (8,4×); mục tiêu 15 phút (0,89 s/khung) không đạt | RTX 5070 Ti 16 GB, Blender 5.3, 286 076 instance, tính từ khi cảnh + vật liệu xong tới video cuối | 2026-11-30 | FB/saban-dem/BAO-CAO-TOC-DO-flycam2-v07.md §1 |
| Tăng tốc từng yếu tố trên trạm TN (8 khung, F4 720p) | gốc 4,0 · bỏ key fcurve 3,55 · tắt mblur 3,4 · ẩn cỏ/lau/sỏi 3,6 · ẩn cả cây 3,15 · tất cả 2,4 s/khung | RTX 5070 Ti, Cycles OptiX 1280×720 8 spp, 207k instance | 2026-11-30 | FB/saban-map/NOTES.md §P6 Tang toc |
| Playblast EEVEE 960×540 4 spp toàn tuyến (x12) | ~2,6 s/khung; 1 091 khung ~47 phút | RTX 5070 Ti, Blender 5.3 EEVEE, file toàn tuyến ~490 MB | 2026-11-30 | FB/saban-map/NOTES.md §P2 Con lai 1 + Phut GPU |
| Playblast Workbench x12 toàn tuyến 960×540 | 2 814 khung trong 4,7 phút (~0,1 s/khung); stills Cycles 64 spp 1280×720 ~0,7–1 phút/lần; MCP Workbench ~1,3 s/ảnh | RTX 5070 Ti, file P1 143 MB (macro 4,13 M đỉnh), qua gpu_run | 2026-11-30 | FB/saban-map/NOTES.md §NOTES v02 Phut GPU + .blend P1 MCP |
| P6 đoạn đầu (TN_a) qua hàng đợi | 960 khung, 49,9 phút GPU, 3,23 s/khung, VRAM đỉnh 6,9 GB tổng máy, GPU util tb 54 %, mp4 68 MB; TN_b 852 khung 34,8 phút 2,44 s/khung; thử 14 điểm: TN 2,9 · DQ 1,3–2,4 · DH 1,8 · CH 0,5 · KE 0,9 · LK 1,2 · LG 1,1 · NN 0,5–0,9 · DT 0,9 · KẾT 0,4 s/khung | RTX 5070 Ti, Cycles OptiX F4 720p 8 spp, file trạm 235–478 MB, 207k instance (trạm có S1) vs 15k | 2026-11-30 | FB/saban-map/PROGRESS.md §P6 21:17 + 21:18 + 21:56 |
| Render style frame 1920×1080 96 spp (gồm khởi động/dựng) | khung chuẩn 25 · khung chuẩn 272 (có hộp sương) · khung chuẩn 63 (dựng lại 88) · khung chuẩn 201 · khung chuẩn 21 · khung chuẩn 20 · khung chuẩn 27 s; r2: khung chuẩn 44 · khung chuẩn 39 · khung chuẩn 136 s (dựng 88 s: 22 đảo + GN rừng); Qwen-Edit 8 bước 27–31 s/ảnh, Lightning 4 12–20 s; MCP EEVEE 960×540 1–5 s/ảnh | RTX 5070 Ti, Cycles OptiX adaptive, OIDN, AgX Medium High Contrast, seed 3101 | 2026-11-30 | OUT/style-frames/STYLE-FRAMES.md §File + Lam lai r2 |
| Tăng tốc render flycam 42 s / 1008 khung | Cycles nhanh F4 (720p 8 spp, sương rẻ, phóng 1080p) 43 phút; EEVEE v01 30 phút, v02 30,4 phút; cách cũ (1080p chất lượng) ~4 h 15; sàn đồng bộ 286 nghìn instance ~1 s/khung | Blender 5.3, RTX 16 GB, sa bàn S1 v07 | 2026-11-30 | EP §Nhật ký 2026-11-30 (đêm tăng tốc) |
| Video dài P6 ghép cuối | 36 đoạn, 33 765/33 765 khung, 23:26,88, 2 831–2 833 MB (mp4 1080p crf 14); preview 360p 26 MB | concat demuxer -c copy, đoạn F4 720p upscale 1080p | 2026-12-01 | FB/saban-map/PROGRESS.md §P6 10:35 + 12:10 (1/12) |
| Render demo sinh vật thân dài v1 (15 s, 360 khung) | 8 876 s (2 h 28 phút), TB 24,7 s/khung (cảnh rộng ~16 s, cận mặt có tóc + DOF ~35 s); turntable 1080p 32 spp: rồng ~12 s/khung, chim ~6 s/khung; keyframe 1344×768 32 spp ~30 s/khung; dựng scene ~40 s | Cycles OptiX RTX 5070 Ti, 1920×1080, 16 spp, adaptive 0,03, OIDN GPU, motion blur 0,5, volume biased, hair THICK, bounce 6; một phần chạy song song việc khác |  | PRJ/demo-chuc-long/DESIGN.md §6 |
| Render demo sinh vật thân dài v2 (15 s, 360 khung, núi cung điện) | TB 18,6 s/khung, tổng 6 729 s (1 h 52 phút); keyframe 1344×768 ~13 s/khung; still 1080p 64 spp 30–52 s; turntable 1080p 16 spp 192 khung: rồng 362 s, chim 73 s; dựng scene ~100 s | Cycles OptiX RTX 5070 Ti, 1920×1080, 24 spp, adaptive 0,03, OIDN, motion blur 0,5, DOF f/16, volume biased step 1,0, AgX Medium High Contrast |  | PRJ/demo-chuc-long-v2/DESIGN.md §7 |
