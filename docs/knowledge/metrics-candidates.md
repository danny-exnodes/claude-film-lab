# Số đo mới cho `evidence.json`: kiểm chứng giấy phép và điều kiện chạy local (#225)

Ghi chú **nghiên cứu**, ngày 2026-12-02. Không tải, không cài, không chạy GPU. Nguồn đọc bằng công cụ lấy trang web
(một model nhỏ tóm tắt trang rồi trả lời câu hỏi, không phải người mở bằng trình duyệt): mỗi dòng ghi
`đã-đọc` (trang mở được, có câu trích) hoặc `chưa-kiểm` (không mở, trang không ghi, hoặc chỉ là suy luận).
Thứ `chưa-kiểm` **không** được dùng để quyết định tải; phải đọc lại trước khi lập kế hoạch tải cho chủ lab.

Giới hạn của lần kiểm này, nói thẳng:
- Chưa ghi được revision/commit của repo nào (trang GitHub trả về không hiện ngày commit).
- Chưa có số VRAM/RAM đo trên máy lab cho ứng viên nào; chưa chạy `tools/cuda_check.py` cho venv nào vì chưa có venv mới.
- "Nguồn độc lập" mới có cho RAFT (tài liệu torchvision, khác nhóm tác giả). Với LPIPS, Depth Anything và Qwen3-VL, nguồn
  thứ hai vẫn là trang của chính nhóm tác giả (PyPI, Hugging Face): **chưa đạt** yêu cầu hai nguồn độc lập của #225.
- Trạng thái registry dưới đây là **đề xuất**, chưa ghi vào `tools/comfy/comfy.lock.json`.

## 1. Có gì sẵn trên máy lab
Từ `python tools/comfy/comfy.py models --inventory` (chỉ đọc) và liệt kê thư mục `site-packages` của venv ComfyUI
(không import, không chạy):

| Thứ | Có sẵn | Ghi chú |
|---|---|---|
| Depth Anything 3 | có: `geometry_estimation/depth_anything_3_mono_large.safetensors` 1,34 GB, `verified_local`, workflow `da3` | lock ghi nguồn `Comfy-Org/Depth-Anything-3` (bản đóng gói lại của Comfy-Org, không phải repo gốc) |
| MoGe | có: `geometry_estimation/moge_3_vitl_fp16.safetensors` 0,74 GB, workflow `moge`, `moge-pano` | depth + điểm 3D; đã dùng ở V1 |
| RAFT (mã) | có mã: venv ComfyUI có `torchvision 0.27.1+cu130` với `torchvision/models/optical_flow/raft.py` | **trọng số chưa có**: không thấy thư mục cache `torch/hub/checkpoints` |
| LPIPS | không: không có gói `lpips` trong venv ComfyUI | venv có `kornia 0.8.3` (chưa kiểm kornia có LPIPS hay không: `chưa-kiểm`) |
| Qwen3-VL (critic) | không có bản chat. Có `text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` 15,7 GB và `qwen_2.5_vl_7b_fp8_scaled.safetensors` 9,4 GB | hai file này là **text encoder** đóng gói cho H3 và Qwen-Image trong ComfyUI; dùng chúng làm critic hỏi–đáp: `chưa-kiểm`, không giả định là được |
| transformers | `transformers 5.20.2` trong venv ComfyUI | model card Qwen3-VL chỉ nói cần bản mới hơn 4.57.0 |

## 2. Bảng kiểm chứng

### RAFT / SEA-RAFT (optical flow)
| Điều | Kết quả | Trạng thái | Nguồn (đọc 2026-12-02) |
|---|---|---|---|
| Giấy phép mã RAFT | BSD 3-Clause, "Copyright (c) 2020, princeton-vl" | đã-đọc | https://raw.githubusercontent.com/princeton-vl/RAFT/master/LICENSE |
| Giấy phép mã SEA-RAFT | BSD 3-Clause, "Copyright (c) 2024, Princeton Vision & Learning Lab" | đã-đọc | https://raw.githubusercontent.com/princeton-vl/SEA-RAFT/main/LICENSE |
| Trọng số torchvision `raft_large` | 6 bộ (`C_T_V1/V2`, `C_T_SKHT_V1/V2`, `C_T_SKHT_K_V1/V2`), mỗi bộ 20,1 MB, 5 257 536 tham số; mặc định = `C_T_SKHT_V2` | đã-đọc (nguồn độc lập với nhóm tác giả) | https://docs.pytorch.org/vision/stable/models/generated/torchvision.models.optical_flow.raft_large.html |
| Dữ liệu huấn luyện | FlyingChairs + FlyingThings3D; bản `SKHT` tinh chỉnh thêm trên Sintel, KittiFlow, HD1K | đã-đọc | như trên |
| Giấy phép **trọng số** | trang torchvision không ghi giấy phép cho trọng số; README torchvision: "The pre-trained models provided in this library may have their own licenses or terms and conditions derived from the dataset used for training. It is your responsibility to determine whether you have permission…" | đã-đọc | https://raw.githubusercontent.com/pytorch/vision/main/README.md |
| Dùng thương mại | **chưa rõ**: mã BSD-3, nhưng điều khoản của Sintel/KITTI/HD1K với trọng số huấn luyện từ chúng chưa đọc. Bản `C_T_V2` chỉ dùng dữ liệu tổng hợp FlyingChairs/FlyingThings3D (điều khoản hai bộ này cũng chưa đọc) | chưa-kiểm | – |
| Chạy offline | được khi file trọng số đã có (torchvision tải về cache ở lần gọi đầu: cần mạng một lần, tức là một lần **tải** phải xin phép) | chưa-kiểm (hành vi tải lần đầu là hiểu biết chung, chưa đọc lại tài liệu) | – |
| Windows / sm_120 | RAFT của torchvision là PyTorch thuần (không extension CUDA tự biên dịch) | chưa-kiểm (chưa đọc `raft.py`; kiểm bằng `python tools/cuda_check.py check --python <venv python>` trước khi chạy) | – |
| SEA-RAFT: trọng số, VRAM | chưa đọc | chưa-kiểm | – |

### LPIPS
| Điều | Kết quả | Trạng thái | Nguồn |
|---|---|---|---|
| Giấy phép mã | BSD 2-Clause, "Copyright (c) 2018, Richard Zhang, Phillip Isola, Alexei A. Efros, Eli Shechtman, Oliver Wang" (giả định của #225 "BSD": đúng, bản 2 điều khoản) | đã-đọc | https://raw.githubusercontent.com/richzhang/PerceptualSimilarity/master/LICENSE |
| Gói PyPI | `lpips` 0.1.4, phát hành 2021-08-25, "BSD License" | đã-đọc (cùng tác giả, không độc lập) | https://pypi.org/project/lpips/ |
| Đầu vào | RGB chuẩn hoá về [-1, 1], `Nx3xHxW`; README **không** nói về căn chỉnh không gian | đã-đọc | https://github.com/richzhang/PerceptualSimilarity |
| Lớp tuyến tính có nằm trong gói không | README và PyPI không ghi | chưa-kiểm | – |
| Backbone AlexNet/VGG tải từ torchvision ở lần chạy đầu | không trang nào ghi; nếu đúng thì lần chạy đầu cần mạng và trọng số ImageNet có điều khoản riêng (câu README torchvision ở trên) | chưa-kiểm | – |
| Dùng thương mại | mã: được (BSD-2). Trọng số backbone huấn luyện trên ImageNet: chưa rõ | chưa-kiểm | – |
| VRAM, dung lượng | chưa đọc (ước lượng ngoài: nhỏ) | chưa-kiểm | – |

Luật dùng (từ #225, giữ nguyên): LPIPS chỉ có nghĩa khi hai khung **đã căn chỉnh** (cùng máy quay, cùng khung hình);
không dùng để so render với khung Qwen-Edit đã đổi bố cục (F-073).

### Depth (Depth Anything V2, Depth Anything 3)
| Điều | Kết quả | Trạng thái | Nguồn |
|---|---|---|---|
| DA V2 theo biến thể | "Depth-Anything-V2-Small model is under the Apache-2.0 license. Depth-Anything-V2-Base/Large/Giant models are under the CC-BY-NC-4.0 license." (giả định của #225: đúng) | đã-đọc | https://github.com/DepthAnything/Depth-Anything-V2 |
| DA V2 kích thước | Small 24,8 M · Base 97,5 M · Large 335,3 M tham số · Giant 1,3 B ("coming soon") | đã-đọc | như trên |
| DA V2 Small model card | thẻ `apache-2.0` | đã-đọc (cùng nhóm, không độc lập) | https://huggingface.co/depth-anything/Depth-Anything-V2-Small |
| DA3 theo biến thể | Apache 2.0: `DA3-BASE`, `DA3-SMALL`, `DA3METRIC-LARGE`, `DA3MONO-LARGE`. CC BY-NC 4.0: `DA3-LARGE(-1.1)`, `DA3-GIANT(-1.1)`, `DA3NESTED-GIANT-LARGE(-1.1)`. Mã: Apache-2.0 | đã-đọc | https://github.com/ByteDance-Seed/Depth-Anything-3 |
| DA3MONO-LARGE model card | thẻ `apache-2.0`, 0,35 B tham số, F32; không có câu riêng về thương mại | đã-đọc (cùng nhóm) | https://huggingface.co/depth-anything/DA3MONO-LARGE |
| File trên máy lab có đúng là DA3MONO-LARGE không | tên file `depth_anything_3_mono_large` và nguồn `Comfy-Org/Depth-Anything-3` gợi ý vậy; giấy phép ghi trên trang đóng gói lại của Comfy-Org chưa đọc | chưa-kiểm | `tools/comfy/comfy.lock.json` |
| Điều khoản dữ liệu huấn luyện | chưa đọc | chưa-kiểm | – |
| VRAM | chưa có số (V1 đã chạy `da3` trên máy lab; số đo không nằm trong ghi chú này) | chưa-kiểm | – |

### Qwen3-VL (critic đa phương thức thứ hai)
| Điều | Kết quả | Trạng thái | Nguồn |
|---|---|---|---|
| Giấy phép 8B | thẻ `apache-2.0` | đã-đọc | https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct |
| Giấy phép 4B | thẻ `apache-2.0` | đã-đọc | https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct |
| Kích thước | 8B: metadata safetensors ghi 9 B tham số, BF16. 4B: 4 B tham số, BF16 | đã-đọc | hai trang trên |
| transformers | card khuyên cài từ nguồn; nói bản 4.57.0 "chưa phát hành" lúc viết card. Venv ComfyUI có 5.20.2 (mới hơn) | đã-đọc (card) · chưa-kiểm (chạy được với 5.20.2 hay không) | như trên |
| Video | card nói model xử lý "hours-long video"; ví dụ nhanh chỉ có ảnh | đã-đọc | trang 8B |
| GGUF | repo `Qwen/Qwen3-VL-8B-Instruct-GGUF` (namespace Qwen; trang không tự gọi là "official"), thẻ `apache-2.0`; LLM: F16 16,4 GB · Q8_0 8,71 GB · Q4_K_M 5,03 GB; `mmproj` FP16 và Q8_0 (không ghi dung lượng); cần llama.cpp bản mới (trang dẫn b6907) | đã-đọc | https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct-GGUF |
| VRAM | card không ghi | chưa-kiểm | – |
| Chạy trên Windows, sm_120 | chưa đọc; đường transformers dùng torch của venv (phải qua `tools/cuda_check.py`); đường GGUF cần llama.cpp (một **app mới**: phải hỏi trước) | chưa-kiểm | – |
| Độ tin làm critic | chưa đo. #225: phải đo trên tập nhãn V2-40 trước khi tin | chưa-kiểm | – |

## 3. Đề xuất (chờ chủ lab; chưa tải gì)
| Vai trò | Primary | Fallback | Loại / chưa xếp | Trạng thái registry đề xuất |
|---|---|---|---|---|
| Depth của khung sau AI so với pass depth Blender | workflow `da3` đã cài (DA3MONO-LARGE, Apache 2.0 theo repo gốc) | MoGe đã cài | DA V2 Base/Large/Giant, DA3-LARGE/GIANT/NESTED: CC BY-NC, không dùng cho phim kiếm tiền | `da3`: giữ `verified_local`; thêm ghi chú giấy phép sau khi đọc trang Comfy-Org |
| Optical flow (flicker theo vùng, trượt chân, flow trước/sau AI) | RAFT của torchvision đã có mã trong venv; cần tải **một** file trọng số 20,1 MB (xin phép trước) | SEA-RAFT (chưa kiểm trọng số) | – | `official_only` cho tới khi đọc xong điều khoản dữ liệu huấn luyện của bộ trọng số được chọn (ưu tiên bộ chỉ dùng dữ liệu tổng hợp) |
| Khoảng cách cảm nhận trên khung đã căn chỉnh | LPIPS (`lpips` 0.1.4, BSD-2) | SSIM đã có (`jobs.py compare`, `benchmetrics`) | – | `official_only`; còn phải kiểm: trọng số nằm đâu, có tải lúc chạy đầu không |
| Critic đa phương thức local | chưa chọn | Qwen3-VL-4B hoặc 8B (Apache-2.0); GGUF Q4_K_M 5,03 GB nếu chấp nhận thêm llama.cpp | – | `research_only`: chưa có số VRAM, chưa có số đo trên tập nhãn V2-40 |

Thứ tự hợp lý, mỗi thí nghiệm tối đa một ứng viên mới (#225): (1) depth bằng `da3` đã cài, không tải gì;
(2) RAFT torchvision sau khi đọc điều khoản dữ liệu và được duyệt tải 20 MB; (3) LPIPS; (4) Qwen3-VL sau khi có tập
nhãn V2-40.

Nhắc lại luật của spec mục 7.1: điểm của LLM hay một số đo đơn lẻ không bao giờ là bằng chứng duy nhất về chất lượng
điện ảnh; số đo mới vào `evidence.json` như một `kind` mới (schema chỉ cộng thêm, `docs/CONVENTIONS.md` mục 12).
