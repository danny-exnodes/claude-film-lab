# AI Film Lab V2 — Local AI Model Ecosystem & Cinematic Production Research

**Bản bàn giao R&D cho Claude Code | 02/12/2026**

Repo: https://github.com/danny-exnodes/claude-film-lab

## 0. Phạm vi và nguyên tắc bằng chứng

Tài liệu tổng hợp các đề xuất và nguồn tham khảo trong cuộc nghiên cứu trước đó, không phải báo cáo benchmark đã chạy. Các URL là đầu mối để Claude kiểm tra lại phiên bản, checkpoint, license và điều kiện inference; chưa được tái xác minh độc lập trong lần tổng hợp này. Paper của tác giả và README của cùng nhóm không phải hai bằng chứng độc lập. Phân biệt kết quả công bố, triển khai cộng đồng và kết quả đo tại lab. Không coi hình minh họa concept là sản phẩm render thực tế.

Mục tiêu V2: **Proof of Quality**, không chỉ tăng tốc V1. Local-first, không phí API/inference, ưu tiên weights công khai, Python/CLI/ComfyUI/headless, Blender-native, kiểm tra giấy phép thương mại của code, weights và dependency. Không phí API không có nghĩa không tốn điện, phần cứng hoặc lưu trữ. Không thay model đang tốt nếu chưa có đối chứng.

## 1. Ràng buộc hiện trạng

Theo báo cáo audit của Claude và mô tả chủ lab (cần cập nhật trước khi chạy): RTX 5070 Ti 16 GB VRAM; GPU lock, không chạy ComfyUI và Blender đồng thời; không tự fallback CPU; D: còn 7,3 GB, C: 76 GB; out/son-hai-kinh 46 GB; 990 script Python trong film3d-blender ngoài Git chưa đồng bộ đầy đủ. Pixal3D cho hình học tốt theo chủ lab nhưng bờm/râu/lông chưa chuyển động tự nhiên. Shot sinh vật V1 dùng Blender → Qwen-Edit → H3; không mặc định pass Blender còn khớp pixel sau AI. H3 là tên backend hiện hữu, cần audit chính xác phiên bản/model.

Giữ G1–G4, JSON shot cũ, PNG 16-bit depth/normal/mask và MP4; EXR opt-in. Backup trước mọi thao tác dọn dữ liệu. Không tự cài dependency, tải weights lớn, xóa file hay thay asset production khi chưa được duyệt.

## 2. Kiến trúc theo phân đoạn

| Công đoạn | Backend ưu tiên | Đối chứng / R&D |
|---|---|---|
| Concept | Qwen Image / Edit hiện có | Multi-view, clean body, groom map |
| Geometry | Pixal3D hiện có | Pixal3D MV, TRELLIS.2, TripoSG |
| Part segmentation | Blender connected components; SAM 2.1 + projection | PartField, SAMPart3D, SAM 3 |
| Retopo / UV | BMesh, QuadriFlow, xatlas, bake | Retopo theo giải phẫu |
| PBR / micro-detail | Blender shader/GN + texture hiện có | Hunyuan3D Paint, TRELLIS.2 |
| Groom | Guide Curves, Hair Curves, spline | SAFE-Hair, Im2Haircut, PC-Skeletor |
| Rig | UniRig + rig factory | RigAnything, FlowRig |
| Motion | Procedural, action library, IK/NLA | HY-Motion cho người, Kirin cho thú |
| Environment / FX | Blender GN, native solvers, VDB | Hybrid local volume, 2.5D |
| Render | Cycles + OIDN/OptiX | EXR chọn lọc, light groups |
| Video enhancement | H3 baseline | VACE 1.3B, Wan2.2, HunyuanVideo 1.5 |
| QA | Qwen3-VL, Blender QA | DINOv2, SAM, depth, optical flow |
| Post | FFmpeg | Real-ESRGAN, RIFE khi cần |

## 3. Registry và nguồn tham khảo

Các mức VRAM dưới đây là số liệu được nêu trong nghiên cứu trước hoặc yêu cầu công bố, không phải đo trên RTX 5070 Ti. Dấu ? nghĩa là cần kiểm chứng. Giấy phép ghi theo thông tin sơ bộ, phải đọc license của đúng revision và weights trước khi sử dụng.

| Model | Vai trò | VRAM / trạng thái | License sơ bộ | Quyết định | Nguồn chính |
|---|---|---|---|---|---|
| Qwen Image Edit 2511 | Concept/edit | Quantization/offload cần đo | Apache 2.0 | Giữ | [Weights](https://huggingface.co/Qwen/Qwen-Image-Edit-2511), [ComfyUI](https://docs.comfy.org/tutorials/image/qwen/qwen-image-edit) |
| Pixal3D / MV | Geometry | Low-VRAM/MV cần xác minh đúng checkpoint | MIT | Giữ; thử MV | [Code](https://github.com/TencentARC/Pixal3D), [Weights](https://huggingface.co/TencentARC/Pixal3D) |
| TRELLIS.2 4B | Geometry/PBR | Chính thức 24 GB theo nghiên cứu trước; cộng đồng 16 GB cần đo | MIT | R&D | [Code](https://github.com/microsoft/TRELLIS.2), [Weights](https://huggingface.co/microsoft/TRELLIS.2-4B), [Espalier](https://github.com/overyonder/espalier) |
| TRELLIS 1 | Geometry | Khoảng 16 GB, tùy pipeline | MIT, kiểm dependency | Giữ nếu có | [Code](https://github.com/microsoft/TRELLIS) |
| TripoSG | Shape | 8 GB công bố | MIT | Dự phòng | [Code](https://github.com/VAST-AI-Research/TripoSG), [Weights](https://huggingface.co/VAST-AI/TripoSG) |
| TripoSR | Proxy mesh | Khoảng 6 GB | MIT | Dự phòng thấp | [Code](https://github.com/VAST-AI-Research/TripoSR), [Weights](https://huggingface.co/stabilityai/TripoSR) |
| TripoSF | Thin structures | Checkpoint đầy đủ chưa xác minh | MIT code | Theo dõi | [Code](https://github.com/VAST-AI-Research/TripoSF) |
| Hunyuan3D 2.1 Paint | PBR | Shape 10 GB; paint 21 GB; cả hai 29 GB công bố | Community | R&D có điều kiện | [Code](https://github.com/Tencent-Hunyuan/Hunyuan3D-2.1) |
| PartField | 3D part segmentation | ? | Non-commercial theo nghiên cứu trước | R&D phi thương mại | [Code](https://github.com/nv-tlabs/PartField), [NVIDIA](https://research.nvidia.com/labs/toronto-ai/partfield-release/), [ICCV](https://openaccess.thecvf.com/content/ICCV2025/html/Liu_PartField_Learning_3D_Feature_Fields_for_Part_Segmentation_and_Beyond_ICCV_2025_paper.html) |
| SAMPart3D | 3D segmentation | Tác giả thử trên 4090 24 GB | Kiểm weights | Đối chứng | [Code](https://github.com/Pointcept/SAMPart3D), [Weights](https://huggingface.co/yhyang-myron/SAMPart3D), [Paper](https://arxiv.org/abs/2411.07184) |
| SAM 2.1 | Mask/tracking | Thử bản nhỏ | Apache 2.0 | Ưu tiên | [Code](https://github.com/facebookresearch/sam2) |
| SAM 3 | Semantic mask | ? | SAM License | R&D | [Code](https://github.com/facebookresearch/sam3) |
| SAFE-Hair | Strand reconstruction | ? | Kiểm weights | R&D tóc người | [Code](https://github.com/SAFE-Hair/Code), [Project](https://safe-hair.github.io/) |
| Im2Haircut | Strand reconstruction | ? | Kiểm weights | R&D tóc người | [Code](https://github.com/Vanessik/Im2Haircut), [Project](https://im2haircut.is.tuebingen.mpg.de/), [Paper](https://arxiv.org/abs/2509.01469) |
| Neural Haircut | Strand reconstruction | ? | Kiểm | R&D | [Code](https://github.com/Vanessik/NeuralHaircut) |
| DiffLocks | Hair reconstruction | ? | Kiểm | R&D | [Paper](https://arxiv.org/abs/2505.06166) |
| Gaussian Haircut | Hair representation | ? | Kiểm | R&D, không mặc định xuất curves | [Code](https://github.com/eth-ait/GaussianHaircut) |
| PC-Skeletor | Centerline extraction, không phải AI model | CPU/RAM cần đo | Kiểm | Râu dạng ống | [Code](https://github.com/meyerls/PC-Skeletor) |
| UniRig | Skeleton + skinning | ? | MIT code | Ưu tiên | [Code](https://github.com/VAST-AI-Research/UniRig), [Weights](https://huggingface.co/VAST-AI/UniRig), [Community](https://github.com/PozzettiAndrea/ComfyUI-UniRig) |
| HY-Motion 1.0 Lite | Human motion | 24 GB công bố | Kiểm | R&D người | [Code](https://github.com/Tencent-Hunyuan/HY-Motion-1.0) |
| Kirin | Quadruped motion | ? | Kiểm | R&D thú bốn chân | [Project](https://kirin-ani.github.io/), [Model](https://huggingface.co/briannlongzhao/kirin) |
| Qwen3-VL 4B/8B | Visual critic | Quantization cần đo | Apache 2.0 | Ưu tiên | [Code](https://github.com/QwenLM/Qwen3-VL) |
| DINOv2 Small | Feature similarity | Nhẹ tương đối, cần đo | Apache 2.0 | Ưu tiên | [Code](https://github.com/facebookresearch/dinov2) |
| Depth Anything V2 Small | Depth QA | Cần đo | Apache 2.0 bản Small | Ưu tiên | [Code](https://github.com/DepthAnything/Depth-Anything-V2) |
| RAFT / SEA-RAFT | Optical flow | Cần đo | Kiểm | Ưu tiên | [RAFT](https://github.com/princeton-vl/RAFT), [SEA-RAFT](https://github.com/princeton-vl/SEA-RAFT) |
| LPIPS | Perceptual distance | Cần đo | Kiểm | QA ảnh căn chỉnh | [Code](https://github.com/richzhang/PerceptualSimilarity) |
| Wan VACE 1.3B | Controlled video | Cần đo | Kiểm | Ưu tiên thử hybrid | [Code](https://github.com/ali-vilab/VACE), [Diffusers](https://huggingface.co/docs/diffusers/main/api/pipelines/wan) |
| Wan2.2 TI2V-5B | Video | 16 GB có thể cần offload/quant | Kiểm | Dự phòng | [Code](https://github.com/Wan-Video/Wan2.2) |
| HunyuanVideo 1.5 | Video | Khoảng 14 GB cấu hình tối ưu theo công bố trước | Community | Đối chứng H3 | [Code](https://github.com/Tencent-Hunyuan/HunyuanVideo-1.5) |
| Real-ESRGAN | Upscale | Cần đo | Kiểm | Tùy shot | [Code](https://github.com/xinntao/Real-ESRGAN) |
| RIFE | Interpolation | Cần đo | Kiểm | Tùy shot | [Code](https://github.com/Soooda/RIFE) |

Tripo thương mại (H3.1, Texture V3.5, P2.0, Rigging V3) chưa có bằng chứng weights local công khai trong nghiên cứu trước; không đưa vào production. Tên Tripo 3.6 chưa được xác nhận. Không nhầm tải file mesh với tải model weights. RigAnything/FlowRig: chỉ theo dõi tới khi xác minh code, weights và license. Qwen Image 2.1: kiểm Research License trước khi thay bản hiện tại. Kiểm dependency như BRIA RMBG trong các pipeline 3D.

## 4. Quy trình creature chất lượng cao

1. Qwen tạo hero concept, 4 góc trực diện cách 90 độ cùng pose/camera orthographic, clean body, groom reference, region/direction map, material sheet. Kiểm consistency; AI turnaround không mặc nhiên là phép chiếu chính xác.
2. Pixal3D single-view/MV tạo base mesh. Giữ bản gốc, đo silhouette và vùng khuất.
3. Connected components/material ID trước, sau đó PartField hoặc SAM + multi-view projection với camera calibration, triangle ID, visibility và voting. Segmentation không tự tạo topology kín; sửa vùng da bị thiếu khi bỏ groom.
4. Refine anatomy, retopo theo vùng, UV/UDIM, high-poly bake, proxy/LOD. Không coi voxel remesh hay QuadriFlow tự động là topology diễn hoạt đạt chuẩn.
5. PBR: macro scales/displacement, medium normal/folds, micro roughness/pores; shader library cho da, mắt, sừng, móng, lông. Kiểm ánh sáng trung tính và điện ảnh; không bake bóng concept vào albedo nếu tránh được.
6. Groom: phân loại mesh rời, hair cards, tubular, solid merged, texture-only. Râu dạng ống → centerline/spline, pin root, spring/length constraints; bờm/râu cằm → guide curves, root binding, clump/curl/noise, interpolate strands. Lông vũ → mesh instance/rig riêng, không coi là tóc. Dùng clean body nếu mesh hợp nhất quá khó sửa. AI tóc người chưa chứng minh generalization cho rồng.
7. UniRig làm baseline skeleton/skinning, thêm control IK/FK, facial, corrective shapes, secondary rig. Rồng thân dài dùng spline IK, arc-length preservation, phase lag, collision; chim dùng flight cycle, thú dùng IK/action library. Không coi text-to-human-motion là motion model sinh vật.
8. Lighting + FX + Cycles + compositing + QA lặp có giới hạn.

### Groom backend và benchmark

Xác minh build Blender thực tế, tài liệu và API Hair Dynamics/XPBD trước khi dùng; tham khảo https://code.blender.org/2026/07/geometry-nodes-physics/ và https://docs.blender.org/manual/en/latest/ . Kiểm headless, cache/bake, collision và reproducibility. Nếu không hỗ trợ hoặc không ổn định, dùng procedural spline/secondary bones.

| Profile thử nghiệm | Guides | Render strands | Points/guide |
|---|---:|---:|---:|
| Draft | 32 | 2000 | 8 |
| Standard | 128 | 20000 | 16 |
| Hero | 512 | 100000 | 32 |

Chỉ là điểm bắt đầu, không phải cấu hình đã đo. Ưu tiên mô phỏng guides và nội suy sợi. Test 8 giây đầu/cổ Chúc Long: 0–2 idle/thở; 2–4 quay đầu; 4–6 gió mạnh; 6–8 giảm gió. So sánh mesh gốc, mesh + bones, curves procedural, curves physical. Đo root drift, length error, penetration, silhouette, flicker, VRAM, cache, thời gian; chủ lab duyệt chuyển động và frame cận.

## 5. Environment, FX, render và video

Dựng master world dùng lại nhiều camera: terrain procedural, kiến trúc modular, Pixal3D cho hero props, GN vegetation/LOD, matte painting xa. FX A stateless deterministic (lá, bụi, embers); B stateful GN simulation; C native solver/cloth/groom/VDB. Cùng vocabulary tham số 2.5D/3D. Stable IDs, motion blur, seed, cache và VRAM budget.

Atmosphere: 2D mist mặc định cho shot phù hợp, cheap volume, full volume, hybrid local volume. Số đo Claude báo 13s/frame có volume vs 4,1s không volume trên một cảnh; không suy rộng mọi shot. Mist pass, EXR opt-in, Cryptomatte bổ sung không thay mask AOV film_m<k>. Kiểm vector/motion blur theo phiên bản. Light groups cho hero khi có đủ samples; giữ beauty chuẩn. Không alpha-over các layer tùy tiện làm mất shadow/reflection/occlusion.

Một Compositing API Python, backend numpy hiện hữu và Blender compositor khi cần. Scene-linear HDR, alpha premultiplication, color management, pass alignment. Ba production backend: A Native Blender/Cycles; B Blender → Qwen-Edit → H3; C Layered Hybrid VFX. VACE thử dùng depth/pose/mask/flow theo đúng input pipeline hỗ trợ, không giả định nhận trực tiếp EXR hay đồng thời mọi condition. So sánh cùng camera, action, concept; AI không bảo đảm geometry/identity. Re-estimate masks/depth hoặc kiểm alignment sau AI.

## 6. Visual intelligence

Qwen3-VL 4B/8B cho critique có cấu trúc; DINOv2 đặc trưng; SAM tracking; Depth Anything cho ảnh AI (relative depth, không coi là metric ground truth); RAFT/SEA-RAFT flow; LPIPS chỉ khi căn chỉnh phù hợp; Blender QA cho mesh/rig/collision. Không dùng điểm LLM hoặc một metric làm bằng chứng cinematic quality. Closed loop: concept → preview → independent critique + QA → sửa đúng module → rerender → human gate; giới hạn vòng lặp, rollback và lưu failure cases. Không dùng upscale/interpolation che lỗi rig.

## 7. Benchmark đối chứng và protocol

Bốn asset: Chúc Long (serpentine/groom), Phượng Hoàng (feathers/flight), Kỳ Lân (quadruped), cung điện (architecture/PBR). Engineering benchmark flycam2 v07 riêng với cinematic benchmark. Cùng input, camera, ánh sáng, resolution, seed khi hỗ trợ; nhiều seed cho model stochastic; lưu raw output, không cherry-pick. Mỗi test ghi version/commit/checkpoint SHA, command, dependency, license, thời gian, peak VRAM/RAM, weights/cache/output, failure, ảnh/video và quyết định chủ lab. Không cài mọi model cùng lúc.

| Nhóm | Tiêu chí |
|---|---|
| Geometry | Silhouette IoU trên view căn chỉnh, anatomy, mặt khuất, topology |
| Segmentation | IoU trên vùng human-label, boundary errors, mesh repair |
| Material | UV seam, detail, phản ứng nhiều ánh sáng |
| Groom | Root stability, length, collision, silhouette, temporal stability |
| Rig/motion | Joint deformation, foot sliding, penetration, secondary motion |
| Video | Identity, camera adherence, flicker, flow consistency, editability |
| Engineering | Wall time, VRAM/RAM, disk, offline/headless, resume |
| Cinematic | Human side-by-side review ở wide, close-up, motion và continuity |

Duyệt preview 480p và frame hero trước full video 5–8s. Không cần sản xuất phim 20 phút để chứng minh V2. Ngưỡng nghiệm thu cần chốt từ baseline thật; lỗi xuyên mesh nghiêm trọng là hard fail dù điểm thẩm mỹ cao.

## 8. Roadmap và điều kiện dừng

- M0 Preserve & Harvest: backup 990 scripts, inventory, harvest preset/failure/decision rules; storage guard. Không xóa tự động.
- M1 Foundation: profile F4/r0 đã đo, GPU guard, resume journal, spec/profile hash, legacy golden tests. Đối chiếu issues #85 #108 #109 #110 #115 #119 #120.
- M2-A Render/composite: mist, EXR opt-in, codec/pass storage benchmark, validator. Dừng khi vượt quota hoặc regression.
- M2-B Creature: Pixal3D MV, segmentation, groom, PBR, rig; ưu tiên Chúc Long. Thử baseline không cần AI trước.
- M2-C Intelligence: Qwen3-VL + technical QA, independent review, bounded refinement.
- M3 FX/environment library: stateless trước, simulation sau; reusable node groups.
- M4 Compare three production backends; VACE đối chứng H3.
- M5 Cinematic proof: short high-quality shots, breakdown có pass thật, multi-camera consistency.

M0/M1 là nền an toàn; M2-A/B/C nghiên cứu song song về thiết kế, GPU chạy tuần tự. Không trì hoãn chất lượng sinh vật cho tới khi mọi cải tiến render hoàn tất.

## 9. Yêu cầu Claude Code thực thi (research-first)

1. Audit module hiện hữu và 990 script trước khi đề xuất module mới; tìm những thử nghiệm đã có.
2. Với mỗi ứng viên, mở repo chính thức, model card/checkpoint, paper và ít nhất một nguồn triển khai/benchmark độc lập nếu có. Nếu không có, ghi rõ. Kiểm ngày/revision, license code/weights/dependencies, commercial use, offline inference, Windows/WSL/CUDA/Blackwell compatibility, VRAM và RAM/offload, disk download/extraction. Không suy diễn code công khai = weights công khai.
3. Tạo registry có trạng thái `verified_local`, `official_only`, `community_only`, `research_only`, `blocked`, kèm nguồn và ngày xác minh. Ghi lý do loại cloud/paid API.
4. Lập ngân sách lưu trữ và GPU trước khi tải. Đề xuất tối đa một ứng viên mới mỗi thử nghiệm; giữ baseline, đo rồi mới quyết định giữ/xóa theo phê duyệt.
5. Đề xuất schema additive, preset versioned, Python API/CLI, deterministic tools; không viết script mới cho mỗi shot nếu đã có module. Lưu knowledge base gồm phương pháp thành công/thất bại và điều kiện áp dụng.
6. Viết spec vào docs/superpowers/specs/ theo quy ước repo, dependency map, issues theo milestones, research vs implementation, acceptance tests và rollback. Chỉ đề xuất thay đổi trước khi được duyệt.
7. Deliverables: source verification matrix; model registry; benchmark manifests; visual comparison; GPU/storage report; failure catalogue; recommendation per stage (primary/fallback/reject); implementation roadmap. Nêu rõ phần tự động, bán tự động, cần người và chưa giải quyết được.

**Quyết định trọng tâm:** giữ Pixal3D nếu tiếp tục thắng baseline; đầu tư segmentation + groom + rig + LookDev + visual QA trước khi tải thêm nhiều Image-to-3D model. V2 thành công khi chất lượng điện ảnh tăng có đối chứng, không chỉ khi render chạy thành công.
