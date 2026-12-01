# V2-B1 nghiên cứu R04–R06: lông bờm, rig, chuyển động, ánh sáng sinh vật rắn-rồng

Ngày 2026-12-01. Chỉ nghiên cứu; không tải, không cài, không chạy model. [CXM] = chưa xác minh. Dữ kiện Blender kiểm qua
manual đi kèm Blender MCP, nguồn developer-docs trên projects.blender.org, và file của bản cài 5.3 trên máy.

## Phát hiện chính
1. **Blender 5.2 LTS (2026-07-14) có mô phỏng node native**: `XPBD Solver` + asset `Hair Dynamics`, `Cloth Dynamics`
   (thử nghiệm) ([5.2 physics](https://projects.blender.org/blender/blender-developer-docs/raw/branch/main/docs/release_notes/5.2/physics.md)).
   Bản 5.3 trên máy: `datafiles/assets/nodes/geometry_nodes_dynamics_assets.blend` (55–57 group: Hair Dynamics, Cloth
   Dynamics (Experimental), XPBD Simulation/Solver, Collider, Pin Positions, Rod Bend/Twist, Rod Stretch/Shear, Custom
   Force, Object/Collection Effector, Tearing Effector…). Chưa có node gió sẵn ("no ready-to-use forces yet" ngoài gravity)
   → tự dựng bằng Custom Force.
2. **Collider phải là lưới kín** ([manual XPBD](https://docs.blender.org/manual/en/5.3/modeling/geometry_nodes/simulation/xpbd_solver.html))
   → phôi soup không làm collider được; cần proxy kín (voxel remesh).
3. **Node hair đều cần `Surface UV Map`** → phôi soup cần UV liền ở vùng da đầu/bờm; gọn nhất là gắn tóc vào proxy da.
4. **Rigify 5.3**: `limbs.spline_tentacle` (thân rắn), mặt dạng module (`face.skin_jaw`, `face.skin_eye`,
   `skin.stretchy_chain/anchor/glue`, `upgrade_face`), `limbs.paw/front_paw/rear_paw`, metarig Animals (bird, cat, horse,
   shark, wolf). Không có metarig rồng/rắn.
5. **Video → chuyển động cho skeleton tuỳ ý**: MoCapAnything (CVPR 2026) video đơn mắt + asset đã rig → BVH
   ([arXiv 2512.10881](https://arxiv.org/html/2512.10881v1)); giấy phép code chưa rõ [CXM]. Mở đường biến clip H3 thành
   keyframe Blender.

## R04 Lông
| Mục | Hiện trạng 5.x | Cho Chúc Long |
|---|---|---|
| Node hair đi kèm | 32 group (đã liệt kê trên máy): Generate, Interpolate, Clump, Curl, Frizz, Noise, Braid, Roll, Rotate, Smooth, Straighten, Trim, Shrinkwrap, Displace, Duplicate, Blend, Redistribute Points, Restore Segment Length, Set Profile, Attach to Surface, Create Guide Index Map… | đủ chuỗi guide → interpolate → clump → curl → frizz, không cần add-on |
| Guide từ lưới | không có node "guide theo dòng chảy"; Generate có Density Mask / Mask Texture theo UV | tự viết: hướng từ trường tiếp tuyến dọc trục thân (độ dài cung) + pháp tuyến; vùng theo mask SAM 3.1 |
| Bờm "rễ cây" của TRELLIS | – | xoá khối bờm nướng sẵn theo mask, điêu khắc lại da, mọc curve thật |
| Shader | Principled Hair Chiang / Huang (tiết diện elip) | ria và bờm dùng Huang (ít nhiễu); roughness thấp → chậm |
| Kiểu curve Cycles | Rounded Ribbons / 3D Curves / Linear 3D Curves (phần cứng GPU) | Linear 3D cho OptiX |
| Bộ nhớ | không có số chuẩn; tham chiếu cũ ~1–2 M sợi ≈ 351 MB; OptiX fast-trace ~2× bộ nhớ curve | ước [CXM] 0,5–1 GB / 1 M sợi × 8 điểm; 200–500 k sợi vừa 16 GB |
| Động lực | Hair Dynamics XPBD: Animation/Physics, Substeps, Constraint Iterations, Stretchiness/Bendiness, Mass, Damping, Surface Collision (Deforming, Edge Contacts, Friction), Gravity | mô phỏng 1–5 k guide rồi interpolate; tóc–tóc [CXM]; hiệu năng [CXM] |
| Gió | Custom Force, Set Effector, GN modifier trên empty (5.2) | tự viết node gió nhiễu |
| Add-on | HairFlow (trả phí), GroomFlow (thử nghiệm) | không cần |
| Headless | `bpy.ops.object.simulation_nodes_cache_bake`, `geometry_node_bake_single` | cần context override [CXM]; Python API thuộc tính GN modifier đổi ở 5.2 |

## R05 Rig và chuyển động
| Mục | Lựa chọn | Đánh giá |
|---|---|---|
| Thân rắn/rồng | Rigify `spline_tentacle`; Spline IK (xương điều khiển ở armature riêng) | giữ cách lab: đường theo độ dài cung + B-spline 3–4 + Preserve Volume; Curve modifier / Spline IK khi cuộn chặt |
| Đi kiểu rắn | serpenoid (Hirose): κ(s) = −2Knπα₀/L · sin(2Knπs/L), không trượt ngang ([tổng hợp](https://core.ac.uk/download/357521975.pdf)) | sóng độ cong tích phân dọc thân → bám đường, không trượt; tự động hoàn toàn |
| Chân/vuốt | `limbs.paw`, `front_paw`, `rear_paw` + IK | |
| Biến dạng | LBS + Preserve Volume (DQS) phình khi scale+xoay ([PR #108134](https://projects.blender.org/blender/blender/pulls/108134)); Corrective Smooth có thể hụt thể tích | soup phải weld (merge by distance) hoặc proxy → Surface Deform sang phôi |
| Mặt | Rigify face skin; Faceit (GPL, trả phí ~60 USD, 3.0–5.2) | tối thiểu: hàm (`skin_jaw`), môi (stretchy_chain), mí + mắt (`skin_eye`), mày, lỗ mũi 2–4 shape key, ria = chuỗi lò xo |
| AI rig mặt | RigAnyFace (NeurIPS 2025, giấy phép ?), RegHead (chưa code), OmniFaceRig, Audio2Face-3D (NVIDIA Open Model License, khẩu hình theo giọng người) | chưa có cái dùng ngay cho mặt rồng |
| Cơ và da | X-Muscle (trả phí), hệ cơ GN miễn phí cho 5.2 của Cartesian Caramel (giấy phép ?), MuSkeMo | với rắn: thở bằng scale xương sườn, da trượt bằng Cloth XPBD ghim vào thân (thử nghiệm) |
| Mắt | Damped Track / Track To; saccade tự sinh ([UCI](https://www.cecs.uci.edu/~papers/icme06/pdfs/0000521.pdf)); extension Eye Animation (giấy phép ?) | saccade 20–40 ms, nghỉ 0,3–2 s, chớp kèm mí |
| Chuyển động phụ | Wiggle 2, Wiggle Bones (GPL-3) | lab đã có `rigs/core.spring_chain` |
| Tóc theo thân | Hair Dynamics Physics, `Deforming=on`; Deform Curves on Surface cần rest position | uốn gắt: nhiều substep + collider proxy kín |
| AI chuyển động thú | AniMo (CVPR 2025, giấy phép ?), OmniZoo (dữ liệu Planet Zoo – rủi ro bản quyền), MoCapAnything (video → BVH), AnyAct (NC-ND, loại) | không có dữ liệu rắn; thân rắn giữ thủ tục; MoCapAnything đáng thử cho đầu/bốn chân |

## R06 Ánh sáng và máy quay (ngắn, [CXM] thực hành nghề)
Vảy: key mềm lớn 45°, rim cứng sau bắt mép vảy, kicker thấp mặt tối. SSS: đèn nền xuyên vây/ria/màng. Bờm: rim mạnh. DOF:
sợi mảnh hơn pixel gây nhiễu → tăng sample hoặc ép bán kính sợi tối thiểu theo khoảng cách. Motion blur: bake sim dư một
khung; tóc GN cần velocity hoặc deformation steps.

## Kho mẫu miễn phí / mã nguồn mở (R04–R06)
| Nguồn | Liên quan | Giấy phép | Tải | Cỡ |
|---|---|---|---|---|
| Blender 5.3 (đã cài) | Rigify (5 metarig thú, spline_tentacle, face skin), 32 node hair, XPBD | GPL / CC0 | có sẵn | 0 |
| Human Base Meshes 1.4.1 | lưới người, mặt | CC0 | zip trực tiếp | ? |
| Animal Base Meshes (Blender Studio) | có thư mục trong asset-bundles, chưa phát hành | ? | – | – |
| Blender Studio Scales (rồng Sintel) v2, Einar (Spring, cần BlenRig), Snow v4 | rig rồng/sinh vật/người tham khảo | CC-BY | cần đăng nhập/thuê bao [CXM] | Snow ~106 MB |
| Demo hair GN (blender.org) | ví dụ lông GN | CC0 | zip trực tiếp | ? |
| CloudRig | hệ sinh rig (Studio), mặt bằng Action system | GPL-3 | Extensions | nhỏ |
| Wiggle Bones / Wiggle 2 | lò xo xương | GPL-3 | Extensions | < 1 MB |
| BlendSwap "Rigged Eastern Dragon" | rig rồng phương Đông (2.7x) | CC-BY | cần tài khoản | 1,7 MB |
| Vienna Horse Data | mocap ngựa | CC-BY-SA 3.0 | web | ? |
| Truebones Zoo | > 75 thú FBX/BVH | nay trả phí ~45 USD | | |
| Bandai Namco mocap | người | CC BY-NC-ND | | **loại** |
| Poly Haven | HDRI | CC0 | API | 10–300 MB |

Rig rồng làm sẵn chỉ để học bố trí xương; danh tính từ concept đã duyệt; mọi thứ dùng ghi `ASSETS.md`.

## Xếp hạng thử
1. Hair Dynamics XPBD trên guide bờm/râu + collider proxy kín (0 tải) · 2. Groom node bundled, guide theo trường độ dài
cung + mask vùng (0) · 3. Rigify `spline_tentacle` + paw + face skin (0) · 4. serpenoid theo độ cong vào `rigs/core.py`
(0) · 5. proxy weld + Corrective Smooth → Surface Deform sang phôi (0) · 6. mắt look-at + saccade/chớp thủ tục (0) ·
7. MoCapAnything clip H3 → BVH (giấy phép ?) · 8. Cloth XPBD cho da/vây trượt (0) · 9. Faceit (mua) / RigAnyFace (khi rõ
giấy phép) · 10. rig Scales/Einar CC-BY để tham khảo.

## Rủi ro
XPBD thử nghiệm (node/tham số có thể đổi; ghim phiên bản Blender); phôi soup: collider không kín, không UV liền,
Corrective Smooth không tác dụng → bắt buộc proxy; hiệu năng XPBD và VRAM strand chưa có số đo; giấy phép chưa rõ
(MoCapAnything, RigAnyFace, Eye Animation, hệ cơ Cartesian Caramel, Truebones); OmniZoo (Planet Zoo), Bandai Namco,
AnyAct loại; tài sản Blender Studio có thể cần thuê bao, CC-BY bắt buộc ghi công; bake GN headless cần context override.
