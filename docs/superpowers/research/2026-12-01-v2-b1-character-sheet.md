# V2-B1: hợp đồng đầu vào của model 3D và chuẩn character sheet cho sinh vật

Ngày 2026-12-01. Chỉ đọc mã node ComfyUI 0.43.1 trên máy lab, wrapper của lab và web; không tải, không chạy GPU.
Viết tắt: `NT` = `comfy_extras/nodes_trellis2.py`, `NH` = `nodes_hunyuan3d.py`, `NI` = `nodes_images.py`, `NQ` = `nodes_qwen.py`
(thư mục `%LOCALAPPDATA%\Comfy-Desktop\ComfyUI-Installs\ComfyUI\ComfyUI\comfy_extras\`). [CXM] = chưa xác minh.

## Bốn điểm chính
1. **Pixal3D-MV cần ảnh phối cảnh FOV 20°, góc nâng 0°, bốn góc cách đúng 90°, cùng tỉ lệ** – bảng góc vẽ tay/AI lệch góc là
   chiếu sai đặc trưng vào voxel.
2. Wrapper lab coi điểm ảnh có cả ba kênh ≥ 235 là nền → phần trắng trên con vật (lông trắng, điểm bóng cháy) thành **lỗ**.
3. Bóng đổ dưới chân thành "tấm đế" trong mesh (đã thấy ở cả TRELLIS.2 và Pixal3D).
4. **Hunyuan3D 2.1 không dùng được nhiều góc**: `Hunyuan3Dv2ConditioningMultiView` cần checkpoint riêng `hunyuan3d-dit-v2-mv`
   (kiến trúc `hunyuan3d2`, khác `hunyuan3d2_1`) – máy chưa có; hỏi chủ lab trước khi tải.

## 1. Hợp đồng đầu vào
### Pixal3D
- 1 ảnh: `ImageCropToMask` crop vuông theo mask, pad ×1,1, nền **đen**, 1024² (`NI:192-243`); camera phối cảnh, FOV mặc định
  49,13° (`NT:779-783`); lab ước FOV bằng MoGe-3 hoặc nhận `--fov`.
- Nhiều góc (`Pixal3DMultiViewConditioning`, `NT:805-869`): khe front 0° (camera −Y) · left 90° (camera +X, **thấy sườn trái con
  vật**) · back 180° · right 270°; thiếu front thì góc đầu tiên thành front; alpha nhân vào RGB (nền đen); ảnh khác 1024² bị
  **kéo giãn**, không giữ tỉ lệ; góc nâng cố định 0°; khoảng cách camera = 1,1·0,5/tan(FOV/2) (≈ 3,12 ở 20°); token toàn cục lấy
  trung bình, đặc trưng điểm ảnh (DINOv3 + NAF) chiếu ngược vào voxel theo đúng rig. Upstream: "views never cropped or
  rescaled", "same scale in every view" ([TencentARC/Pixal3D](https://github.com/TencentARC/Pixal3D)).
- Wrapper lab (`tools/comfy/pixal3d.py:67-95`): đóng khung mọi góc ở **một** tỉ lệ chung (cạnh lớn nhất ×1,1), canh giữa theo khung bao.

### Tham số Pixal3D / TRELLIS.2 (cùng graph)
| Tham số | Mặc định lab | Khoảng | Tác dụng |
|---|---|---|---|
| `--steps` | 20 | 1–100 | chỉ pass hình 512; các pass khác cố định 12 bước |
| `--cfg` | 7,5 | 0–30 | node 15, 18, 20; texture cfg 1 cố định |
| `--voxel-res` | 1536 | lab 1024\|1536 (node 1024–2048) | chi tiết, VRAM (13,3–15,1 GiB cả card ở 1536) |
| `--faces` | 200 000 | 1 000–5 000 000 | độ mịn sau decimate |
| `--texture-size` | 2048 | 1024\|2048\|4096 | atlas PBR |
| `--fov` | 1 ảnh: MoGe; MV: 20 | 1–170 | phải khớp ảnh (FOV đúng: Chamfer 0,47 → 0,35) |
| `--seed` | ngẫu nhiên | | Pixal3D dao động theo seed (rỗ / liền) |
| pad | Pixal3D 1,1; TRELLIS.2 1,0 | cố định | |

### TRELLIS.2
Chỉ 1 ảnh; DINOv3 mã hoá ở 512 và 1024; crop vuông pad 1,0, nền đen; không tham số camera; mesh Z-up → Y-up. Tốt hơn Pixal3D cho
màng mỏng (cánh) trong thí nghiệm của lab.

### Hunyuan3D 2.1
steps 30 (50 khi octree 512), cfg 5, octree 256\|512 (512 ≈ 3 phút, ~9,8 GB), nền **trắng**, chủ thể 85 % cạnh; DINOv2-large ở
**518 px** → chi tiết dưới mức đó mất. Nhiều góc: cần checkpoint 2mv (chưa có).

### Hunyuan3D-Omni
1 ảnh + một điều khiển: `--skeleton bones.json` (N×6, Y-up, chuẩn hoá 0,95), `--bbox W,H,D`, `--points` N×3; mặc định steps 50,
octree 512, guidance 4,5. Chưa chạy trên máy lab (venv chưa có).

### Qwen-Image 2512 / Qwen-Image-Edit 2511
Edit: tối đa **3 ảnh** (ảnh sửa + 2 `--ref`); bộ mã hoá VL nhìn mỗi ảnh ~384²; latent tham chiếu ~1 MP; cỡ ra = cỡ ảnh vào hoặc
`--size`; Lightning 4 ≈ 17–22 s, Lightning 8 ≈ 27–34 s; `--denoise 0,75` giữ dáng, đổi bề mặt. t2i: khung huấn luyện 1328²,
1664×928, 1472×1104, 1584×1056; tối đa 2048, bội số 16.

## 2. Thực hành tốt và lỗi thường gặp
| Chủ đề | Khuyến nghị |
|---|---|
| Phép chiếu | Pixal3D: phối cảnh FOV 20°, góc nâng 0 (Wonder3D/Era3D/MV-Adapter: trực giao) |
| Khung | không cắt mép; cùng tỉ lệ mọi góc |
| Tư thế | trung tính, chi tách khỏi thân; sinh vật dài: nhìn ngang, thân duỗi |
| Ánh sáng | phẳng, khuếch tán; bóng cứng thành hình học / nướng vào texture |
| Bóng đổ | thành tấm đế mỏng dưới thân |
| Phần mỏng sát thân | dùng chung lớp voxel → lỗ, non-manifold ở gốc ([Cinevva](https://app.cinevva.com/blog/2026-09-24-where-the-holes-in-generated-meshes-come-from)) |
| Mặt sau | 1 ảnh = bịa; 2 góc trước + bên ngang 4 góc trên mẫu có đáp án |
| Ảnh 3/4 | Pixal3D giữ tư thế camera → mesh nằm chéo |

### Sinh bảng nhiều góc (chỉ giấy phép cho thương mại)
| Cách | Giấy phép | Kết luận |
|---|---|---|
| **Proxy Blender → render clay 4 góc FOV 20 → Qwen-Edit vẽ lại (ref = concept)** | Apache-2.0; `tools/comfy/project_paint.py` có sẵn kiểm IoU bóng | **Chọn**: góc chính xác tuyệt đối |
| Qwen-Image 2512 một ảnh có 3–4 góc | Apache-2.0 | A/B; góc/FOV không bảo đảm |
| Qwen-Edit + LoRA Multiple-Angles | Apache-2.0 | V1 đo: không xoay thật → loại (trừ khi thử lại cú pháp prompt chuẩn của fal) |
| MV-Adapter SDXL | Apache-2.0, ~14 GB, node ngoài core | dự phòng, phải xin cài |
| Zero123++, Hunyuan3D-1, Kiss3DGen | phi thương mại | loại |
| Era3D (AGPL), SV3D/SV4D (điều kiện doanh thu) | | tránh |

## 3. Chuẩn character sheet cho sinh vật (đường Pixal3D-MV / TRELLIS.2)
- **Cho model:** 4 file `<slug>_front|left|back|right_v<NN>.png`, vuông 1536–2048 px (model hạ về 1024).
- **Cho người duyệt** (không vào model): hàng 1 bốn góc; hàng 2 góc 3/4 (az 45°, QA), cận đầu trước/ngang, chân/vuốt, vảy, đuôi;
  hàng 3 biểu cảm (miệng mở, gầm) cho texture/rig.
- **Camera:** phối cảnh FOV ngang 20° (Blender: 102,1 mm trên cảm biến 36 mm), góc nâng 0°, ngắm tâm khung bao, khoảng cách
  ≈ 3,1 × kích thước lớn nhất; left = camera ở +X; truyền `--fov 20`.
- **Tư thế:** nghỉ, đứng thẳng, chân thẳng hơi dạng (thấy khe ở cả góc trước lẫn ngang); đuôi duỗi ra sau, không cuộn, không chạm
  đất; cổ/đầu thẳng, **miệng khép**, mắt mở; cánh khép sát hẳn hoặc xoè có khe khí ≥ ~3 % chiều dài thân [CXM]; râu/sợi mảnh bỏ
  hoặc vẽ thô (lông làm bằng hair curves sau).
- **Ánh sáng, nền:** #FFFFFF trơn, ánh sáng phẳng; không bóng đổ, không mặt đất, không sương; không màu nào trên con vật có cả ba
  kênh ≥ 235 (albedo ≤ ~225, không điểm bóng cháy).
- **Lề:** ≥ 5 % mỗi phía; viền 2 % phải trắng ≥ 98 %.
- **Kiểm nhất quán (numpy, tự động):** chiều cao bóng lệch ≤ 2 % giữa các góc, đáy chân cùng dòng y; IoU(front, back lật) ≥ 0,9,
  IoU(left, right lật) ≥ 0,9; không lỗ trắng trong bóng; đường proxy: IoU vẽ lại ↔ clay ≥ 0,85.

### Tham số đề xuất
| Model | Thiết lập |
|---|---|
| Pixal3D-MV | `--fov 20`, steps 20, cfg 7,5, voxel 1536, faces 200k, texture 2048; ≥ 2 seed; tối thiểu front + left |
| Pixal3D 1 ảnh | góc trước hoặc ngang (sinh vật dài: ngang); `--fov 20` nếu render, MoGe nếu ảnh vẽ |
| TRELLIS.2 | dự phòng cho cánh/màng mỏng, ảnh ngang |
| Hunyuan3D 2.1 | chỉ khối đặc: octree 512, steps 50 |
| Qwen-Edit (vẽ lại proxy) | image1 = clay nền trắng, ref = concept; Lightning 8; denoise 0,7–0,85; `--ref-mode vl` |

Vòng lặp: Pixal3D 1 ảnh → phôi v0 → render clay 4 góc FOV 20 → Qwen-Edit vẽ lại → Pixal3D-MV → phôi v1.

## 4. Thí nghiệm đề xuất (~40 lượt ≈ 1 giờ GPU; 2 vật: thú đứng + sinh vật có cánh; 2 seed)
| # | So sánh | Chỉ số |
|---|---|---|
| E1 | 1 ảnh / MV2 proxy-vẽ-lại / MV4 proxy / MV4 từ bảng t2i | IoU bóng từng góc (FOV 20), mảnh + cạnh hở, độ rỗ, điểm mắt so concept |
| E2 | `--fov` 10 / 20 / 30 trên bảng t2i | IoU, Chamfer so phôi proxy |
| E3 | có bóng đổ / đã xoá bóng | thể tích tấm đế |
| E4 | ngưỡng 235 / albedo nén ≤ 225 | số lỗ |
| E5 | cánh khép / xoè có khe / xoè sát thân | mảnh, non-manifold gốc cánh |
| E6 | voxel 1024/1536; steps 20/30 | GPU s, VRAM, chi tiết mặt |
Mẫu có đáp án hình học (giot, `out/_v2-lab/b1/scripts/render_giot_views.py`) làm chuẩn kiểm định cho E1–E2.

Chưa xác minh: quy ước "left" của Hunyuan 2mv; giấy phép trọng số Wonder3D/CharacterGen; khe cánh tối thiểu; Multiple-Angles với
cú pháp prompt chuẩn của fal.
