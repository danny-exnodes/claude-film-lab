# tools/geo3d – model 3D ngoài ComfyUI

Hunyuan3D-Part (P3-SAM tách bộ phận, X-Part dựng phần bị che), UniRig (khung xương + skin), Hunyuan3D-Omni (ảnh → 3D
theo khung xương / hộp bao / điểm). Miễn phí, chỉ máy chủ lab (Windows, RTX). Mỗi model một venv, một checkout chính thức.
Lệnh đầy đủ: `python tools/geo3d/geo3d.py --help`.

Viết lại 2026-12-01 (#153): bản round 4 của README, `runners/{smoke,unirig_run,omni_run}.py`, `bones_dump.py` và
`shims/` chưa từng được commit và đã mất. `shims/` chép lại nguyên văn từ bản gốc của chủ lab (`D:/Projects/Danny/.ai3d/shims`);
các file còn lại viết lại tối thiểu, **chưa chạy trên máy lab** (venv hy3dpart, unirig bị `cuda_check` từ chối; venv omni chưa có).

## An toàn GPU (#102, #152)
- Mọi lần chạy GPU qua hàm `require()` của `tools/cuda_check.py`: đọc **mọi** `.pyd`/`.so` của venv (cả thư mục `.pth` thêm vào, vd.
  site-packages của Comfy), của checkout model và `shims/` bằng Python thuần (bảng import PE/ELF, fat binary `.nv_fatb`).
  Từ chối (exit 2): R1 bản build CUDA < 12.8, R2 hai runtime CUDA (vd. `cudart64_12.dll` cạnh torch cu130), R4 extension
  CUDA không đọc được phiên bản, R5 kernel không có SASS `sm_12x` hoặc PTX `compute_120`.
- Lần đầu của mỗi env: `geo3d.py <job> ... --smoke-only --watched` (chủ lab ngồi xem, không Blender chạy cùng, không
  `FILM_AGENT`): `runners/smoke.py` chạy **bằng python của venv**, với env con của geo3d (HF offline, cache trên D:, shims),
  dưới khoá GPU; hết `--smoke-timeout` thì giết cả cây tiến trình.
- Kiểm tra tay: `python tools/cuda_check.py check --python <venv>\Scripts\python.exe --scan <checkout> --scan tools/geo3d/shims`.

## Trọng số (#143, spec V2-B1 mục 5.1)
- Chỗ mới: `%LOCALAPPDATA%\Comfy-Desktop\ComfyUI-Shared\models\geo3d\<org>__<repo>\` (= `FILM_COMFY_MODELS\geo3d`;
  Comfy không quét thư mục này). Đổi bằng `FILM_GEO3D_MODELS`. Lock: `geo3d.lock.json`.
- Kho cũ `%LOCALAPPDATA%\film-lab-models` vẫn được đọc (có cảnh báo) khi chỗ mới chưa có model.
- Chuyển: `python tools/geo3d/geo3d.py models --migrate` chỉ in kế hoạch (đổi tên từng thư mục trên cùng ổ C:, không chép,
  không xoá; thư mục đích đã có thì bỏ qua). Chủ lab duyệt rồi mới chạy `--migrate --yes` (phiên chính, không agent):
  sau khi đổi tên kiểm số file, số byte và kích thước theo lock (sha256 nếu lock có ghim).
- `geo3d.py models` in thư mục đang dùng, số file lock có đủ và trạng thái registry của từng bộ (`status` trong
  `geo3d.lock.json`: `blocked` cho `hunyuan3d-part` và `unirig` tới khi `cuda_check` đạt; các trường: `tools/comfy/README.md`
  mục "Registry model"). `python tools/comfy/comfy.py models --inventory` liệt kê cả lock này (bảng "geo3d weights").
- **opt-350m của UniRig (#172)**: model config của UniRig đọc thư mục cấu hình OPT-350m (chỉ `config.json`, 644 byte: kiến
  trúc transformer; trọng số nằm trong checkpoint UniRig). Lock ghi nó ở bộ `unirig`
  (`facebook__opt-350m/config.json`, `"optional": true`: thiếu thì chưa chặn lệnh chạy). File hiện còn ở
  `<checkout chính>/../.ai3d/hf/opt-350m` (đổi bằng `FILM_GEO3D_OPT350M`). `models --migrate` in thêm một dòng **copy**
  (chép, khác ổ cũng được vì chỉ vài trăm byte; nguồn giữ nguyên; thư mục lớn hơn 50 MB bị từ chối); `--yes` (phiên
  chính, sau khi chủ lab duyệt) chép rồi kiểm cỡ và sha256 theo lock. Khi file đã ở thư mục dùng chung,
  `runners/unirig_run.py` ghi `<out>/unirig_model.yaml` (model config của checkout, dòng
  `pretrained_model_name_or_path` trỏ về thư mục dùng chung) và task skeleton dùng file đó; chưa có thì dùng nguyên
  config của checkout như trước. **Chưa chạy thật** (venv unirig còn bị `cuda_check` từ chối).

## Thư mục
| Đường dẫn | Vai trò |
|---|---|
| `geo3d.py` | CLI: `env`, `models`, `parts segment|complete`, `rig auto`, `omni gen` |
| `runners/common.py` | khởi động trong venv: cache D:, HF offline, shims lên đầu `sys.path` |
| `runners/smoke.py` | smoke test: torch/arch, matmul, attention qua shim, scatter/fps, spconv `SubMConv3d` 10 k voxel, import `hy3dshape`; ghi `smoke.json` |
| `runners/p3sam_run.py`, `xpart_run.py` | P3-SAM, X-Part |
| `runners/unirig_run.py` | UniRig: extract → skeleton → (skin, merge) theo `launch/inference/*.sh`, task YAML trỏ trọng số cục bộ |
| `runners/omni_run.py` | Hunyuan3D-Omni: một GLB, DINOv2 lấy từ `facebook__dinov2-large` cục bộ |
| `bones_dump.py` | Blender nền: khung xương FBX/GLB → `bones.json` (`creature --landmarks-from`, `omni gen --skeleton`) |
| `shims/` | thay thuần torch cho `flash_attn`, `torch_scatter`, `torch_cluster` (không có wheel Windows/py3.13) |

## Còn thiếu (ghi ở #153)
- `shims_bpy/open3d` (stub cho bước merge của UniRig trong site bpy) chưa đưa vào repo; bản gốc ở `.ai3d/shims_bpy/`.
- UniRig dùng `configs/model/lab_unirig_ar_sdpa.yaml` (chưa commit, nằm trong checkout) trỏ `opt-350m` ở
  `D:/Projects/Danny/.ai3d/hf/opt-350m`: đã có trong lock và trong kế hoạch `models --migrate` (#172); còn lại: chủ lab
  duyệt rồi chạy `models --migrate --yes`, và chạy thử UniRig khi venv qua được `cuda_check`.
- venv hy3dpart/unirig cần spconv có kernel sm_120 (vd. bản cu130) trước khi smoke test được phép chạy.
