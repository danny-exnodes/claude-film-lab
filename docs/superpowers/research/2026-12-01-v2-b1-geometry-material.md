# V2-B1 nghiên cứu R01–R03: phôi AI → sinh vật điện ảnh (hình học, vi hình học, vật liệu)

Ngày 2026-12-01. Chỉ đọc web và file local; không tải, không cài, không chạy model. [CXM] = chưa xác minh. Không làm lại
khảo sát trước của lab (tách bộ phận P3-SAM/Hunyuan3D-Part, UniRig, Omni, SAM3 nhiều góc, spconv trên sm_120).
Máy: Windows 11, RTX 5070 Ti 16 GB (sm_120), torch cu130 (Comfy Desktop), Blender 5.3.

## Hai phát hiện local (không cần tải)
1. **ComfyUI core có bộ xử lý lưới** (`comfy_extras/nodes_mesh_postprocess.py`): `RemeshMesh` (Narrow-Band Dual
   Contouring, chế độ `solid` = CelloCut: một vỏ kín, bỏ vỏ kép – "Normalizes messy / non-manifold / self-intersecting
   topology"), `FillHoles`, `WeldVertices`, `DecimateMesh`, `UnwrapMesh` (UV GPU), `BakeNormalMapFromMesh`,
   `BakeAmbientOcclusion`, `BakeTextureFromVoxel`. Đây là bước tiền xử lý còn thiếu trước QuadriFlow (QuadriFlow từng hỏng vì
   đầu vào không manifold). `Trellis2TextureStage` chỉ nhận `shape_latent` → sơn PBR native của TRELLIS.2 chỉ áp lên hình
   do chính TRELLIS.2 sinh.
2. **Blender 5.3 kèm tài nguyên CC0**: 8 HDRI Poly Haven 1K (`datafiles/studiolights/world/`), node hair và essentials
   (`datafiles/assets/`, LICENSE CC0 1.0).

## R01 Hình học và giải phẫu
| Hạng mục | Ứng viên | Ghi chú | Giấy phép | Khả thi máy lab |
|---|---|---|---|---|
| Dựng lại nhiều góc | Pixal3D MV (Comfy native) | nhiều góc → lưới bám pixel | MIT ([repo](https://github.com/TencentARC/Pixal3D)) | 5,58 GB tải |
| | TRELLIS.2 | model card: chỉ một ảnh ([HF](https://huggingface.co/microsoft/trellis.2-4b)); repo gốc Linux, ≥ 24 GB | MIT (+ nvdiffrast NVIDIA) | bản Comfy native được |
| | SAM 3D Objects | ≥ 32 GB, Linux ([HF](https://huggingface.co/facebook/sam-3d-objects)) | SAM License | loại |
| | Hi3D V1.0 | 96 GB | | loại |
| Tinh chỉnh hình | UltraShape 1.0 ([arXiv 2512.21185](https://arxiv.org/abs/2512.21185)) | lưới thô Hunyuan 2.1 + ảnh → chi tiết, có làm dày phần mỏng | Apache-2.0 trên thẻ nhưng fine-tune từ Hunyuan3D-2.1 → điều khoản Tencent có thể kéo theo [CXM] | cần build `cubvh` cho sm_120; ~8–12 GB |
| Sửa giải phẫu | VLM3D critic ([2511.14271](https://arxiv.org/abs/2511.14271)); VLM critique lưới người ([2602.19180](https://arxiv.org/abs/2602.19180), tác giả ghi phán đoán không ổn định) | | chưa rõ code | |
| | Hunyuan3D-Omni `point`/`bbox` (đã có trên đĩa) | ép tỉ lệ theo dáng thô vẽ trong Blender | Tencent | 0 GB |
| Sửa lưới | Comfy `RemeshMesh solid` + `FillHoles` | soup → kín | GPL-3 (công cụ) | 0 GB |
| | Blender voxel remesh, 3D Print Toolbox | kiểm non-manifold, mặt mỏng, tự cắt | GPL | 0 |
| | fTetWild | | MPL-2.0 | CPU |
| | pymeshfix / ManifoldPlus | | GPL-3 / không thấy giấy phép | |
| Retopo cổ điển | AutoRemesher 1.0 ([DP 2026-07](https://digitalproduction.com/2026/07/28/autoremesher-final-goes-mit/)) | `.exe` Windows, CLI `--target-quads`, `--adaptivity` | MIT | CPU |
| | Instant Meshes | | BSD-3 | CLI |
| | QuadWild-BiMDF | binary Windows | GPL-3 | CPU |
| | QuadriFlow (Blender) | Preserve Attributes, Symmetry, Seed | GPL | cần manifold |
| Retopo AI | QuadGPT (ICLR 2026, chưa code), NeurCross, SQuadGen, Q-MAGIC, QuadLink (paper), Hunyuan PolyGen (đóng), MeshAnything V2 (giấy phép mâu thuẫn) | | | **chưa dùng được** |
| UV / UDIM | Blender: Minimum Stretch (SLIM) có Importance Weights theo vertex group; Pack Islands Closest/Active UDIM; node GN UV Unwrap | | GPL | 0 |
| | PartUV (dựa PartField phi thương mại + UVPackmaster trả phí) | | | loại |

Phần mỏng bị dính (râu, bờm, vây): tách bằng nhãn SAM3 nhiều góc → xoá khỏi thân → dựng lại bằng hair curves; sừng, vuốt,
răng là khối cứng riêng. Không retopo phần mỏng chung với thân.

## R02 Vi hình học
| Hạng mục | Cách làm / nguồn | Ghi chú |
|---|---|---|
| Vảy thân rắn | đặt vảy theo (u, v) của đường cong sống lưng (u dọc thân, v quanh thân): lưới lục giác so le → **Sample UV Surface** đưa lên thân, xoay theo tiếp tuyến ([80.lv mecha dragon](https://80.lv/articles/insanely-cool-mecha-dragon-made-with-blender-s-geometry-nodes)) | tấm vảy bụng rộng riêng [CXM: tổng hợp] |
| Vì sao Voronoi thành "gốm nứt" | ô Voronoi phẳng chỉ có rãnh; vảy thật **lợp chồng**, có hướng dòng chảy; anisotropic CVT + "lateral line" ([Landreneau & Schaefer](https://people.engr.tamu.edu/schaefer/research/scales.pdf)); RepTile của Animal Logic ([SIGGRAPH 2014](http://s2014.siggraph.org/attendees/talks/sessions/creature-feature.html)) | mỗi vảy cần profile chiều cao nghiêng, mép sau nhô chồng vảy kế |
| Cỡ vảy theo vùng | Scale Armor: hướng theo pháp tuyến + UV tangent, cỡ theo diện tích mặt ([80.lv](https://80.lv/articles/grab-this-free-scale-armor-setup-demo-for-blender-4-0/)) + vertex group đầu/cổ/bụng/khớp | cỡ theo độ cong: đề xuất [CXM] |
| Đa tầng | khối (phôi) → vảy (instance/displacement) → vi bề mặt (bump, roughness) | |
| Nướng | Bake from Multires: Normals / Displacement / Vector Displacement; Selected→Active có cage ([manual](https://docs.blender.org/manual/en/5.1/render/cycles/baking.html)) | lỗi chính xác multires cũ ([#87830](https://projects.blender.org/blender/blender/issues/87830)) – thử lại trên 5.3 |
| Adaptive subdivision | hết experimental từ 5.0, thêm Object space ([notes 5.0](https://developer.blender.org/docs/release_notes/5.0/cycles/)); đã xác nhận trên 5.3 local (`use_adaptive_subdivision` trên Subsurf, không còn `feature_set`) | chỉ Cycles |
| Nếp nhăn động | Blender Studio: tỉ lệ diện tích biến dạng/gốc → mask nén và hướng nhăn ([blog](https://studio.blender.org/blog/procedural-wrinkles/)); `rest_position` | script được hoàn toàn |
| AI + thủ tục | màu AI → albedo; vảy thủ tục → displacement + mask; vùng vảy bám **nhãn bộ phận**, không bám màu AI | |

## R03 Vật liệu và lookdev
| Ứng viên | Làm gì | Giấy phép | Khả thi |
|---|---|---|---|
| Hunyuan3D-Paint 2.1 | sơn PBR lên lưới có sẵn | Tencent | 21 GB VRAM ([GitHub](https://github.com/Tencent-Hunyuan/Hunyuan3D-2.1)) → không chạy 16 GB nếu không offload [CXM] |
| TRELLIS.2 texture (Comfy) | base color, roughness, metallic + bake normal/AO | MIT | chỉ hình do TRELLIS.2 sinh |
| Material Anything (CVPR 2025) | lưới → albedo/roughness/metallic/bump | code MIT, weights chưa ghi giấy phép | PyTorch3D trên Windows/sm_120 rủi ro |
| Marigold IID Appearance v1-1 | ảnh → albedo + roughness + metallic (khử sáng) | OpenRAIL++-M ([HF](https://huggingface.co/prs-eth/marigold-iid-appearance-v1-1)) | nhẹ (SD2) [CXM] |
| Phân vùng vật liệu | Material Magic Wand, MatCLIP: chưa code → dùng SAM 3.1 nhiều góc → material index | | |
| Shader nhiều lớp | Principled: Random Walk (Skin), Coat, Sheen, Thin Film | GPL | Random Walk "works best for closed meshes" → lưới phải kín sau R01 |
| Mắt, răng, sừng, vuốt, ướt | giác mạc trong (IOR) + mống mắt riêng; ướt = Coat theo mask | | thực hành phổ biến [CXM] |
| Turntable lookdev | 8 HDRI CC0 kèm Blender (1K) + HDRI 4K Poly Haven qua `tools/assets.py` cho phản chiếu mắt | CC0 | 0 GB |

sRGB hai lần: glTF quy định `COLOR_0` tuyến tính ([spec](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html)) → kiểm
và giải mã một lần khi nhập.

## Kho mẫu miễn phí / mã nguồn mở (R01–R03)
| Nguồn | Liên quan | Giấy phép | Tải bằng script | Cỡ |
|---|---|---|---|---|
| Blender bundled (đã có) | HDRI, node hair, essentials | CC0 (đã kiểm local) | không cần | ~5 MB |
| Human Base Meshes ([demo files](https://www.blender.org/download/demo-files/)) | đầu/thân người – mẫu topo mặt | CC0 | zip trực tiếp | 49 MB |
| Blender Studio Snow / Rain / Storm | mẫu rig, mắt, shader nhân vật | CC-BY | tay | Snow ~106 MB |
| Blender Studio "Scales" (rồng Sintel) | shader/texture vảy, rig rồng | CC-BY | cần thuê bao [CXM] | ? |
| Poly Haven | HDRI, texture | CC0 (điều khoản API thương mại mâu thuẫn) | API, cần User-Agent | 1K–16K |
| ambientCG | PBR (da, đá cho sừng) | CC0 [CXM] | API | |
| Smithsonian 3D | xương sọ, mẫu vật | CC0 theo mục | API cần khoá → tay | glTF |
| MorphoSource | CT bò sát | phần lớn phi thương mại | | **tránh** |
| Sketchfab (lọc CC0/CC-BY) | tham chiếu | theo model; ND/NC loại | Download API cần OAuth → chủ lab tải tay | |
| BlenderKit free | vật liệu vảy, brush | RF/CC0 | add-on cần API key → tay | |
| Quaternius / Kenney | low-poly blockout | CC0 | | nhỏ |
| OpenGameArt / 3dtextures.me | da bò sát 512 px, Lizard Skin 1K | CC0 | | chất lượng thấp |
| aitextured.com | texture vảy AI | giấy phép riêng | | **tránh** |

## Xếp hạng thử trên máy
1. Comfy `RemeshMesh solid` → `FillHoles` → `DecimateMesh` (0 tải) · 2. Multires reproject + Bake Vector
Displacement/Normal (0) · 3. AutoRemesher 1.0 CLI (MIT, [CXM] cỡ) · 4. Instant Meshes / QuadWild-BiMDF (vài MB) ·
5. vảy GN theo (u, v) đường cong + lợp chồng (0) · 6. nếp nhăn GN theo `rest_position` (0) · 7. Omni `point/bbox` (0) ·
8. SAM 3.1 nhiều góc → nhãn bộ phận/vật liệu (1,75 GB) · 9. Pixal3D MV (5,58 GB) · 10. Marigold IID (~5 GB [CXM]).

## Rủi ro
Giấy phép Tencent (không áp dụng EU/Anh/Hàn), OpenRAIL++-M có hạn chế cách dùng, MeshAnything V2 / ManifoldPlus / weights
Material Anything chưa rõ; PartUV kéo theo PartField phi thương mại; extension CUDA (`cubvh`, PyTorch3D, nvdiffrast) phải tự
build cho sm_120; VRAM: Paint 2.1 21 GB, TRELLIS.2 gốc 24 GB, SAM 3D 32 GB; SSS Random Walk hỏng trên lưới hở/chồng mặt.

## Cập nhật phiên bản model (kiểm 2026-12-01, chỉ đọc web + máy lab)
| Model đang có | Bản mới hơn | Kết luận |
|---|---|---|
| TRELLIS.2 int8 (Comfy-Org) | không có checkpoint mới; **Pixal3D** (TencentARC, MIT, nền TRELLIS.2, bám ảnh tốt hơn theo [blog Comfy](https://blog.comfy.org/p/trellis2-and-pixal3d-are-now-native)), có bản nhiều góc (≤ 4 view). ComfyUI 0.43.1 trên máy **đã có** node `Pixal3DConditioning` và `Pixal3DMultiViewConditioning` | thử (E1 phôi): 1 ảnh ~6,8 GB, + nhiều góc 5,6 GB |
| Hunyuan3D 2.1 | 2.5/3.0/3.1 chỉ có API, không có trọng số mở | giữ |
| MoGe-3 ViT-L | MoGe-3 **ViT-g** (1,25 tỷ tham số, `moge_3_vitg_fp16`, MIT) | thử khi cần hình học từ ảnh: 2,5 GB |
| DA3 Mono-Large | bản 1.1 chỉ cho Giant/Large/Nested và là CC BY-NC | giữ |
| Hunyuan3D-Part, Omni | không có bản mới; spconv vẫn chưa có wheel cu128/cu130 chính thức | giữ; Part vẫn chặn trên sm_120 (#102) |
| UniRig | **SkinTokens** (VAST, MIT, kế nhiệm: xương + skin một chuỗi, tác giả báo skin tốt hơn 98–133 %) – cần flash-attn, ≥ 14 GB VRAM | thử ở R05 (E5.2): 1,6 GB + venv riêng; rủi ro flash-attn trên Windows/sm_120 |
| Qwen-Image 2512 / Edit 2511 + LoRA | **Qwen-Image 2.1** (07/2026→09/2026, gộp t2i + edit, alpha) nhưng **giấy phép Qwen Research: cấm thương mại** | giữ 2512/2511 (Apache-2.0); không dùng 2.1 cho phim |
| Mới, native Comfy | **UltraTex** (PBR cho lưới có sẵn, nền FLUX.2-klein) – giấy phép flux-non-commercial → loại; **Idol** (ảnh → Gaussian splat, Apache-2.0) – không ra lưới, ít hợp Blender | không dùng |
Gói tải đề xuất khi tới lượt thí nghiệm (in kế hoạch `comfy.py models --fetch` cho chủ lab duyệt): Pixal3D đủ bộ ~12,4 GB
(+ `moge_2_vitl_normal` 0,66 GB, `birefnet`), MoGe-3 ViT-g 2,5 GB, SkinTokens 1,6 GB → ~16,5 GB trên C:.
