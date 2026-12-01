# V2-B1 High-Fidelity Creature Production Research – audit và đề xuất

Ngày: 2026-12-01 · Nhánh con của V2-B (spec `2026-12-01-film-lab-v2-design.md`) · Trạng thái: **ĐÃ DUYỆT (chủ lab, 2026-12-01)**,
kèm quy tắc lưu model (mục 5.1). Quyết định 2026-12-01: concept Chúc Long **làm lại theo quy trình mới** (khâu 3a:
iconographer → DESIGN-OPTIONS → concept → chủ lab chọn → ảnh sản xuất → critic + chủ lab duyệt; chi tiết issue #135), danh
tính không đặt trước; **không mua** công cụ trả phí; GPU: `bench-v2` (#127) trước V2-B1; kit CC0 chỉ tải khi tới lượt, mỗi
lần in kế hoạch cho chủ lab duyệt.
Chỉ nghiên cứu, audit, đề xuất. Không đổi pipeline đang chạy.
Nghiên cứu nền (có nguồn từng mục): `docs/superpowers/research/2026-12-01-v2-b1-character-sheet.md` (hợp đồng đầu vào của từng model + chuẩn character sheet), `docs/superpowers/research/2026-12-01-v2-b1-geometry-material.md` (R01–R03),
`docs/superpowers/research/2026-12-01-v2-b1-groom-rig-motion.md` (R04–R06). Kinh nghiệm V1: `out/_v2-audit/harvest-creature.md`.

## 0. Mục tiêu và nguyên tắc
Biến base mesh TRELLIS.2/Hunyuan thành **sinh vật cấp sản xuất có chất lượng điện ảnh**. Có mesh + texture + rig **không** có
nghĩa là asset xong: asset xong khi qua đủ thang 10 công đoạn (mục 3) với bằng chứng và cổng chủ lab.

1. **Bằng chứng trước kết luận.** Mỗi khẳng định "làm được" phải có ảnh/clip + số đo trên máy lab. Claude viết được script
   Blender không có nghĩa là làm được công đoạn đó.
2. **Tận dụng kho mẫu miễn phí/mã nguồn mở trước khi tự dựng** (chủ lab, 2026-12-01): rig, base mesh, kit bộ phận, texture,
   shader, node group, lông, motion. Danh tính sinh vật lấy từ **concept đã duyệt**; mẫu làm sẵn chỉ là kit/tham chiếu.
   Chỉ giấy phép cho dùng thương mại (không NC; không ND khi sửa); ghi `ASSETS.md`; hỏi trước mỗi lần tải, kèm dung lượng.
3. **Native trước, AI sau:** Blender 5.3 + node đi kèm + ComfyUI core (không tải) trước; model mới chỉ khi native không đạt.
4. Ràng buộc V2 giữ nguyên: GPU OptiX qua `gpu_run`, không lùi CPU; ổ D: ~53 GB; không xoá dữ liệu; tương thích V1;
   cổng G1–G4 và cổng mắt; mỗi thí nghiệm có luật dừng (trần thời gian, ≤ 2 vòng sửa); video thử 5 giây.
5. Thí nghiệm chạy trong vùng riêng (`out/_v2-lab/b1/`, script ở `out/_v2-lab/b1/scripts/`), **không** sửa lõi; cái gì
   chứng minh được mới thành issue triển khai vào lõi.

## 1. Audit: năng lực hiện có cho sinh vật

### 1.1 Đã kiểm trên máy lab hôm nay (không tải gì)
| Có sẵn | Ở đâu | Ý nghĩa |
|---|---|---|
| Mô phỏng node native: `Hair Dynamics`, `Cloth Dynamics (Experimental)`, `XPBD Solver`, `Collider`, ràng buộc rod bend/twist/stretch, effector | `Blender 5.3/datafiles/assets/nodes/geometry_nodes_dynamics_assets.blend` | lông động, da/vây trượt có lời giải native; V1 tưởng "không có mô phỏng lông" |
| 32 node hair (Generate, Interpolate, Clump, Curl, Frizz, Noise, Braid, Trim, Attach to Surface, Guide Index Map…) | `procedural_hair_node_assets.blend` | bờm, râu, ria dựng bằng script |
| Adaptive subdivision chính thức (Subsurf `use_adaptive_subdivision`, không còn feature set experimental), displacement thật, SSS Random Walk (Skin), hair BSDF Chiang/Huang, UDIM, QuadriFlow, voxel remesh | API Blender 5.3 | vi hình học và lookdev có nền native |
| Rigify: `spline_tentacle`, `paw`, mặt dạng module skin (`skin_jaw`, `skin_eye`, `stretchy_chain`), metarig bird/cat/horse/shark/wolf | add-on đi kèm | rig archetype không cần tự viết từ đầu |
| ComfyUI core: `RemeshMesh` (Dual Contouring, `solid` = một vỏ kín), `FillHoles`, `WeldVertices`, `DecimateMesh`, `UnwrapMesh`, `BakeNormalMapFromMesh`, `BakeAmbientOcclusion`, `BakeTextureFromVoxel` | `comfy_extras/nodes_mesh_postprocess.py` | bước làm kín soup trước retopo (QuadriFlow từng hỏng vì không manifold) |
| 8 HDRI CC0 (1K) | `datafiles/studiolights/world/` | lookdev nhiều điều kiện sáng không cần tải |
| Model trên đĩa: TRELLIS.2 (4,9 GB), Hunyuan3D 2.1 + Omni, Qwen-Image/Edit, MoGe, DA3, H3, SeedVR2, clip_vision | Comfy-Desktop | đủ cho R01 cơ bản |

### 1.2 Lõi lab (đã commit hoặc WIP round 4)
`creature.py`, `phoi.py`, `meshclean.py`, `autorig.py` (phôi là chính: sạch, vùng, gắn xương lên phôi); `paintproj.py` +
`comfy/project_paint.py` (sơn nhiều góc); `rigs/` (wing, leg, serpent, spring) + `motion-check/test`; `meshcheck.py` (báo
cáo lưới, IoU bóng); `comfy/trellis2.py`, `mesh3d.py` (Hunyuan), `geometry.py` (MoGe/DA3).

### 1.3 Kinh nghiệm V1 (tóm tắt, chi tiết `harvest-creature.md`)
Thành công: TRELLIS.2 cho hình + màu tốt nhất; chuyển động thủ tục theo độ dài cung (được khen); groom hair curves cho thú
có lông (Huỷ). Thất bại: remesh/opening phôi rồi dựng lại bằng thẻ; lông vũ thẻ cứng; bờm/râu nướng thành khối; vảy Voronoi
"gốm nứt"; bake displacement từ phôi hi; weight thẳng trên súp 947k (giãn 4–11 %); không rig mặt; đuôi xuyên ~86 %; Qwen-Edit
nhiều góc không xoay thật; sRGB TRELLIS mã hoá hai lần.

### 1.4 Khoảng trống chính
Không có: proxy kín + UV liền cho sinh vật (điều kiện của collider, hair, SSS, Corrective Smooth); retopo sinh vật có vòng
cạnh mặt; vảy lợp chồng theo giải phẫu; nếp nhăn động; thư viện shader sinh vật (da, vảy, mắt, răng, sừng, vuốt, ướt); rig
mặt; va chạm thân–đuôi–tóc; kiểm giải phẫu tự động đáng tin; quy trình đánh giá chất lượng độc lập theo công đoạn.

## 2. Kiến trúc đề xuất: "hai lớp" thay cho "một lưới làm mọi việc"
Bài học xuyên suốt (V1 + nghiên cứu): phôi soup không thể đồng thời là lưới render, collider, bề mặt mọc tóc và lưới biến
dạng. Đề xuất tách:

| Lớp | Là gì | Dùng cho |
|---|---|---|
| **Hero sculpt** (từ phôi, sau R01 sửa/kín) | lưới chi tiết cao, giữ hình phôi | nguồn bake normal/displacement; tham chiếu IoU |
| **Production mesh** (retopo quad, UV/UDIM, 30–150k mặt) | lưới chính để rig, deform, mọc tóc, SSS | render (adaptive subdiv + displacement từ hero), skin weights |
| **Proxy kín** (voxel remesh thô) | collider cho XPBD, khung cho Surface Deform | va chạm tóc/da/đuôi |
| **Khối cứng tách riêng** | sừng, răng, vuốt, mắt (kit mẫu nếu có) | shader riêng, không deform |
| **Groom** | hair curves gắn production mesh qua UV | bờm, râu, ria, lông |
| **Vi hình học thủ tục** | vảy GN (instance hoặc displacement), nếp nhăn theo `rest_position` | chi tiết, có mask theo nhãn bộ phận |

Nếu retopo không đạt (giả thuyết R01), phương án dự phòng: weld + làm kín phôi → proxy deform → Surface Deform sang phôi
(như V1) và chấp nhận giới hạn ở khớp.

## 3. Benchmark Chúc Long: thang 10 công đoạn
Mỗi công đoạn tạo một **thẻ công đoạn** (`stage card`): ảnh preview (turntable stills + 1 cận), thông số kỹ thuật, số đo, đánh
giá chất lượng (chủ lab + bằng chứng số + critic độc lập), giới hạn hiện tại, cách cải thiện, mức tự động hoá **đo được**
(số bước người can thiệp, phút). So sánh V1 ↔ V2 trên cùng góc máy, cùng ánh sáng.

| # | Công đoạn | Đầu vào → đầu ra | Phương pháp ứng viên (native → kho mẫu → AI) | Số đo | Giả thuyết tự động hoá |
|---|---|---|---|---|---|
| 1 | Original AI Concept | prompt + chuẩn thiết kế → concept nhìn ngang đủ thân nền trắng + 3/4 + cận mặt | `concept.py` (Qwen-Image), Qwen-Edit | chủ lab duyệt; đếm bộ phận đúng mô tả | bán tự động (chủ lab chọn) |
| 1b | Character sheet (thêm 2026-12-01) | concept đã duyệt → 4 góc front/left/back/right nền trắng, FOV 20°, góc nâng 0°, cùng tỉ lệ + bảng duyệt (3/4, cận chi tiết, biểu cảm) | proxy Blender render clay đúng góc → Qwen-Edit vẽ lại (ref = concept); A/B: bảng t2i nhiều góc | chiều cao bóng lệch ≤ 2 %, IoU front↔back lật / left↔right lật ≥ 0,9, không lỗ trắng, IoU vẽ lại↔clay ≥ 0,85 | bán tự động (duyệt mắt) |
| 2 | Raw AI Mesh | character sheet → phôi | **Pixal3D-MV** (`--fov 20`, ≥ 2 seed, mặc định); TRELLIS.2 dự phòng cho màng mỏng; Hunyuan hi cho khối đặc (2.1 không nhận nhiều góc) | IoU bóng phối cảnh ≥ 0,85, số mảnh, độ rỗ, kín?, thời gian, VRAM | tự động |
| 3 | Refined Geometry | phôi → hero kín + production mesh + proxy + khối cứng | Comfy `RemeshMesh solid`/`FillHoles`; Omni `point/bbox` sửa tỉ lệ; AutoRemesher / Instant Meshes / QuadWild / QuadriFlow; SAM 3.1 nhãn bộ phận (1,75 GB); SLIM + UDIM | manifold, self-intersection = 0, giãn UV, Hausdorff hero↔production, vòng cạnh quanh mắt/miệng (đếm), IoU | bán tự động; **sửa giải phẫu tự động: chưa có giải pháp** (giả thuyết) |
| 4 | Micro Geometry | production mesh → vảy, nếp, chi tiết đa tầng | vảy GN theo (u, v) đường cong thân, lợp chồng, cỡ theo vùng; Bake from Multires (normal/vector disp); adaptive subdiv; nếp nhăn GN | cận 85 mm so V1; s/khung; bộ nhớ; chủ lab xem cận | bán tự động (mật độ/hướng vảy cần duyệt) |
| 5 | PBR LookDev | → thư viện shader + vật liệu Chúc Long | Principled đa lớp (Random Walk Skin, Coat, Sheen); mắt/răng/sừng/vuốt/ướt; albedo từ texture TRELLIS (sửa sRGB) hoặc Marigold IID (~5 GB); kit Blender Studio CC-BY | turntable dưới ≥ 4 HDRI đi kèm; nhất quán màu so concept (ΔE); nhiễu | cần người (lần đầu), tự động (dùng lại thư viện) |
| 6 | Grooming | → bờm, râu, ria, lông thật | node hair đi kèm; guide theo trường độ dài cung + mask vùng; Huang BSDF; Linear 3D curves | số sợi, VRAM, s/khung, so V1 (khối đặc) ở cận | bán tự động |
| 7 | Rigging & Deformation | → rig archetype + mặt tối thiểu | `rigs/serpent` + Rigify `spline_tentacle`/`paw`; mặt `skin_jaw`/`skin_eye`/`stretchy_chain`; Corrective Smooth; proxy → Surface Deform | motion-check (giãn, kink, pop, xuyên); thể tích khớp | thân: tự động; **mặt: cần người**; cơ/da: chưa có giải pháp đủ tốt |
| 8 | Animation | → chu trình bơi/trườn, quay đầu, thở, mắt, chuyển động phụ | serpenoid theo độ cong; `spring_chain`; saccade + chớp thủ tục; Hair Dynamics XPBD + gió Custom Force; (thử) MoCapAnything từ clip H3 | trượt, jerk, xuyên đuôi/tóc, flicker; chủ lab xem clip 5 s | thân/mắt/thở: tự động; tóc theo thân: bán tự động |
| 9 | Lighting & FX | → dàn đèn + không khí + hạt | preset key/rim/kicker cho vảy + SSS; hybrid-local volume; FX loại A | contrast, s/khung; chủ lab xem 3 khung | bán tự động |
| 10 | Final Composite | → shot 5 s | profile Cycles hi-fi, EXR chọn lọc, Cryptomatte, Light Groups, grade (M2-A) | toàn bộ tiêu chí V2 5.1; critic độc lập; chủ lab xem mù V1 ↔ V2 | bán tự động |

Thứ tự phụ thuộc: 1 → 1b → 2 → 3 → (4, 5, 6 song song trên production mesh) → 7 → 8 → 9 → 10. Công đoạn 9–10 dùng kết quả
M2-A (pass, ghép), không làm lại.

## 4. Câu hỏi nghiên cứu và thí nghiệm theo nhánh
Mỗi thí nghiệm `E<nhánh>.<n>`: giả thuyết, cách làm, số đo, ngưỡng đạt, trần GPU. Ưu tiên thí nghiệm không cần tải.

### R01 Geometry & Anatomy
- E1.1 Làm kín soup: Comfy `RemeshMesh solid` vs Blender voxel vs fTetWild trên phôi Chúc Long → manifold, mất chi tiết
  (Hausdorff), thời gian. *0 tải (fTetWild cần hỏi).*
- E1.2 Retopo sinh vật: QuadriFlow (sau E1.1) vs AutoRemesher vs Instant Meshes vs QuadWild → mật độ theo vùng, vòng cạnh mắt
  /miệng, giãn khi gập trong motion test. *Tải vài MB, cần duyệt.*
- E1.3 Tách bộ phận: `mesh-regions` (lõi) vs SAM 3.1 nhiều góc (1,75 GB) → nhãn đầu/thân/chân/bờm/râu/sừng; độ chính xác
  ranh (đếm sai, chủ lab soi).
- E1.4 Sửa giải phẫu: (a) Omni `point/bbox` với dáng thô; (b) critic đa phương thức (Claude độc lập) phát hiện lỗi giải phẫu
  trên turntable, so với lỗi chủ lab từng nêu (tập nhãn V2-40). Kết luận chỉ từ tỉ lệ bắt đúng/báo động giả.
- E1.5 UV/UDIM: seam theo ranh nhãn → SLIM → pack UDIM; giãn UV, texel density đều.
- E1.6 Kiểm định production mesh: bộ chỉ số tự động (manifold, tự cắt, mặt mỏng, giãn UV, IoU, Hausdorff) → `mesh-validate`.

### R02 Micro Geometry
- E2.1 Vảy GN theo (u, v) đường cong + lợp chồng + cỡ theo vùng/độ cong vs Voronoi V1 → cận 85 mm, chủ lab xem.
- E2.2 Instance vảy vs bake displacement + adaptive subdiv → chất lượng cận, s/khung, VRAM.
- E2.3 Bake from Multires (normal, vector disp) hero → production; kiểm lỗi chính xác đã biết.
- E2.4 Nếp nhăn động theo `rest_position` ở cổ/khớp khi uốn; so tĩnh.
- E2.5 Kết hợp texture AI (albedo) + vảy thủ tục (hình) theo nhãn bộ phận.

### R03 Advanced Material & LookDev
- E3.1 Thư viện shader sinh vật (da SSS, vảy, mắt, răng, sừng, vuốt, ướt) dạng node group dựng bằng builder Python; kit
  Blender Studio (CC-BY) làm tham chiếu nếu chủ lab duyệt tải.
- E3.2 Albedo: texture TRELLIS (sửa sRGB) vs Marigold IID khử sáng (~5 GB) vs màu thủ tục theo nhãn → ΔE so concept.
- E3.3 Lookdev turntable dưới 8 HDRI đi kèm + 1 HDRI 4K → nhất quán, nhiễu SSS (lưới phải kín).

### R04 Grooming
- E4.1 Xoá khối bờm/râu nướng sẵn theo nhãn → mọc hair curves (guide theo trường độ dài cung + mask) → so V1 ở cận.
- E4.2 Hair Dynamics XPBD: 1k → 5k guide, collider proxy kín, gió Custom Force; đo thời gian bake, ổn định, xuyên.
- E4.3 Chi phí render: 100k → 500k sợi, Linear 3D curves, Huang vs Chiang; VRAM, s/khung.

### R05 Rigging & Creature Animation
- E5.1 Archetype thân rắn: `rigs/serpent` vs Rigify `spline_tentacle` → giãn, cuộn chặt, điều khiển.
- E5.2 Biến dạng: weight thẳng phôi (V1) vs production mesh + Corrective Smooth vs proxy → Surface Deform → motion-check.
- E5.3 Mặt tối thiểu: `skin_jaw` + `skin_eye` + môi + mày + lỗ mũi; đếm giờ người, chủ lab đánh giá biểu cảm.
- E5.4 Serpenoid theo độ cong (κ(s)) vs sóng góc V1 → trượt, tự nhiên (chủ lab).
- E5.5 Thở, mắt (saccade/chớp), chuyển động phụ (`spring_chain`) → clip 5 s.
- E5.6 Va chạm đuôi/thân/tóc (XPBD collider) → % xuyên so 86 % V1.
- E5.7 (tuỳ giấy phép) MoCapAnything: clip H3 → BVH lên rig lab.

### R06 Cinematic Lighting & Atmosphere
- E6.1 Preset đèn sinh vật (key mềm 45°, rim cứng bắt mép vảy, kicker, đèn nền xuyên SSS vây/ria) → 3 khung chủ lab chấm.
- E6.2 Hybrid local volume quanh sinh vật (dùng kết quả V2-25) + DOF/motion blur với sợi mảnh (nhiễu, sample).

### R07 Rendering & Final Composite
- E7.1 Profile Cycles hi-fi cho cận sinh vật (sample, bounce, SSS, strand) trên `bench-v2` + Chúc Long.
- E7.2 EXR chọn lọc + Cryptomatte (khối cứng, groom, thân) + Light Groups (key/rim/fill) → ghép (V2-21/24).
- E7.3 Đánh giá độc lập: critic + chỉ số thời gian (flicker, drift) + chủ lab xem mù.

## 5. Kho mẫu miễn phí: danh sách xin duyệt tải
Không tải gì cho tới khi chủ lab duyệt từng dòng. Danh tính Chúc Long từ concept; mẫu chỉ là kit/tham chiếu.

| # | Nguồn | Dùng cho | Giấy phép | Cỡ | Cách tải |
|---|---|---|---|---|---|
| 1 | Human Base Meshes 1.4.1 (blender.org) | mẫu topo mặt người (Chúc Long mặt người) | CC0 | 49 MB | zip trực tiếp |
| 2 | Demo hair GN (blender.org) | ví dụ groom | CC0 | ? | zip trực tiếp |
| 3 | Poly Haven HDRI 4K (1–2 cái) | phản chiếu mắt, lookdev | CC0 | 10–300 MB | `tools/assets.py` |
| 4 | ambientCG (da, đá sừng) | vật liệu | CC0 [kiểm lại] | vài chục MB | `tools/assets.py` |
| 5 | Blender Studio Scales (rồng Sintel), Einar, Snow | tham khảo rig/shader vảy/mắt | CC-BY (ghi công) | ~100 MB+ | có thể cần thuê bao – chủ lab tải tay |
| 6 | BlendSwap "Rigged Eastern Dragon" | học bố trí xương rồng phương Đông | CC-BY | 1,7 MB | cần tài khoản – chủ lab tải tay |
| 7 | Smithsonian 3D (xương sọ bò sát) | tham chiếu giải phẫu | CC0 theo mục | glTF | tay |
| 8 | CloudRig, Wiggle Bones (Extensions) | rig, lò xo (đối chiếu) | GPL-3 | < 5 MB | Extensions |
Loại: MorphoSource (phi thương mại), Bandai Namco mocap / AnyAct (NC-ND), OmniZoo (dữ liệu Planet Zoo), aitextured.com,
Truebones (trả phí), PartUV/PartField (phi thương mại).

Model/công cụ AI cần xin tải (khi thí nghiệm tương ứng tới lượt): SAM 3.1 (1,75 GB), Pixal3D MV (5,58 GB), Marigold IID
(~5 GB), AutoRemesher / Instant Meshes / QuadWild (vài MB), fTetWild. Chờ rõ giấy phép: MoCapAnything, RigAnyFace, UltraShape
(Tencent?). Không chạy được 16 GB: Hunyuan3D-Paint 2.1 (21 GB), SAM 3D (32 GB), TRELLIS.2 gốc (24 GB).

### 5.1 Quy tắc lưu và quản lý model (chủ lab, 2026-12-01)
"Các model cần thiết nên download về ổ C và quản lý tập trung cùng các model của ComfyUI để dễ tìm lại."
- **Mọi model AI** (kể cả model không chạy qua workflow Comfy, ví dụ Marigold, SAM 3.1, MoCapAnything) nằm trong thư mục
  model dùng chung của Comfy Desktop: `%LOCALAPPDATA%\Comfy-Desktop\ComfyUI-Shared\models\<họ>\` (= `comfy.py models_dir()`,
  đổi bằng `FILM_COMFY_MODELS`). Không rải model sang `D:`, `~/.cache/huggingface` hay thư mục dự án.
- **Đăng ký tập trung:** mỗi model là một bộ (`sets`) trong `tools/comfy/comfy.lock.json` (URL, sha256, kích thước, giấy
  phép, đường dẫn đích) → tải chỉ bằng `comfy.py models --fetch <bộ>` (không `--yes` = in kế hoạch cho chủ lab duyệt; có
  `--yes` sau khi duyệt), kiểm kê bằng `comfy.py models --inventory`. Công cụ ngoài Comfy đọc model qua đường dẫn này
  (biến `FILM_COMFY_MODELS`), không tự tải (tắt auto-download của Hugging Face/torch hub).
- **Lệch hiện tại:** model của `tools/geo3d/` (Hunyuan3D-Part 8,9 GB, Hunyuan3D-Omni 13 GB, UniRig 6,0 GB, DINOv2-large
  1,2 GB ≈ 29 GB) đang ở kho riêng `%LOCALAPPDATA%\film-lab-models` (`FILM_GEO3D_MODELS`, lock riêng `geo3d.lock.json`) →
  chuyển vào `ComfyUI-Shared\models\geo3d\<repo>\` (cùng ổ: đổi tên, không chép) và đổi mặc định `FILM_GEO3D_MODELS`; hai
  lock vẫn đọc chung qua `comfy.py models --inventory`.
- Công cụ CLI không phải model (AutoRemesher, Instant Meshes, QuadWild, fTetWild): đề xuất
  `%LOCALAPPDATA%\Comfy-Desktop\ComfyUI-Shared\lab-tools\<tên>-<phiên bản>\`, cũng ghi trong lock (khoá `tools`).
- Kit/asset không phải model (base mesh, HDRI, texture CC0): giữ ở `D:` (`out/_v2-lab/assets/`, `ASSETS_MANIFEST.csv` qua
  `tools/assets.py`); `ASSETS.md` ghi giấy phép.
- C: hiện trống ~75 GB; các model dự kiến của V2-B1 (SAM 3.1 1,75 GB, Pixal3D 5,58 GB, Marigold ~5 GB) ≈ 12 GB. Trước mỗi
  lần tải: `--inventory --suggest-clean` (chỉ đọc) và giữ ≥ 40 GB trống trên C: (dump TDR từng làm đầy C:).

## 6. Ma trận tự động hoá (giả thuyết – sẽ thay bằng số đo)
| Mức | Công đoạn / việc |
|---|---|
| Tự động hoàn toàn | phôi từ concept; làm kín soup; kiểm định lưới; UV/UDIM khi có nhãn; bake; adaptive subdiv; nếp nhăn động; clump/curl/shader lông; xương thân rắn + serpenoid; mắt/thở/chuyển động phụ; turntable lookdev; đo chi phí render |
| Bán tự động | concept (chủ lab chọn); retopo (vòng cạnh mặt); tách bộ phận (duyệt ranh); vảy (mật độ/hướng); groom guide + động lực; biến dạng khớp; tóc theo thân; ánh sáng; ghép cuối |
| Cần người | sửa giải phẫu có chủ đích; shader lần đầu; rig mặt + shape key biểu cảm; đánh giá chất lượng cuối (cổng) |
| Chưa có giải pháp đủ chất lượng | sửa giải phẫu tự động; retopo bằng AI; PBR AI trên 16 GB cho lưới có sẵn; cơ–da; AI chuyển động cho rắn; rig mặt AI cho mặt rồng–người |

Mức tự động hoá được **đo** bằng số lần người can thiệp và số phút trên mỗi thẻ công đoạn, không bằng tuyên bố.

## 7. Phụ thuộc, rủi ro, giới hạn phần cứng
- Phụ thuộc V2: `bench-v2` (#127) cho số đo render; Pass Contract/Compositing API (M2-A) cho công đoạn 10; tập nhãn + critic
  (M2-C) cho E1.4 và E7.3; storage guard (#129) trước thí nghiệm nặng.
- Concept Chúc Long: media V1 đã xoá; công đoạn 1 phải tạo concept mới và chủ lab duyệt (chuẩn thiết kế SHK là mức tối thiểu).
- VRAM 16 GB: một việc nặng một lúc (TRELLIS +8 GB, Hunyuan hi 9,8 GB); strand 200–500k sợi ước vừa [chưa đo].
- XPBD thử nghiệm trong 5.2/5.3: ghim phiên bản Blender cho thí nghiệm; bake headless cần context override.
- Extension CUDA tự build (`cubvh`, PyTorch3D, nvdiffrast) cho sm_120: tránh, hoặc chạy `tools/cuda_check.py` trước (#102).
- Giấy phép Tencent không áp dụng EU/Anh/Hàn; CC-BY phải ghi công; mọi thứ vào `ASSETS.md`.

## 8. Issue đề xuất (chưa tạo)
| ID | Loại | Nội dung | Phụ thuộc |
|---|---|---|---|
| V2-B1-00 | R+I | Sandbox `out/_v2-lab/b1/` + mẫu thẻ công đoạn + quy ước đo người-phút; khung đăng ký model/công cụ V2-B1 trong `comfy.lock.json` (mục 5.1) | – |
| V2-B1-01 | R | Công đoạn 1–2: concept Chúc Long mới + phôi TRELLIS/Hunyuan (E1.x nền) | #128 |
| V2-B1-02 | R | R01: E1.1–E1.6 (làm kín, retopo, tách bộ phận, sửa giải phẫu, UV/UDIM, kiểm định) | B1-01 |
| V2-B1-03 | R | R02: E2.1–E2.5 (vảy lợp chồng, displacement, nếp nhăn) | B1-02 |
| V2-B1-04 | R | R03: E3.1–E3.3 (thư viện shader sinh vật, albedo, lookdev) | B1-02 |
| V2-B1-05 | R | R04: E4.1–E4.3 (groom, XPBD, chi phí strand) | B1-02 |
| V2-B1-06 | R | R05: E5.1–E5.7 (archetype, biến dạng, mặt, serpenoid, va chạm) | B1-02 |
| V2-B1-07 | R | R06–R07: E6.x, E7.x + công đoạn 9–10 + so sánh V1 ↔ V2 | M2-A, M2-C |
| V2-B1-08 | R | Báo cáo tổng: giới hạn thật của Claude / Blender / TRELLIS / Hunyuan / Qwen / H3 cho sinh vật, ma trận tự động hoá đo được | tất cả |
Issue triển khai vào lõi chỉ tạo sau khi thí nghiệm tương ứng đạt (ví dụ `mesh-validate`, builder vảy, thư viện shader,
serpenoid trong `rigs/core.py`).

## 9. Cần chủ lab quyết
1. Duyệt V2-B1 và cách tổ chức "hai lớp" (hero / production / proxy / khối cứng / groom / vi hình học).
2. Duyệt danh sách tải ở mục 5 (từng dòng) – trước mắt đề xuất chỉ #1–#4 (CC0, ~0,1–0,4 GB).
3. Concept Chúc Long mới: chuẩn danh tính (thân rắn đỏ, mặt người, ngọn đuốc…) theo mô tả nào.
4. Có mua công cụ trả phí không (Faceit ~60 USD cho rig mặt; Quad Remesher ~110 USD chỉ để đối chiếu) – mặc định: không.
5. Thứ tự GPU giữa V2-B1 và M0/M1 (#127 `bench-v2` trước, hay song song).
