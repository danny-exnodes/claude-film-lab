# Bối cảnh từ ảnh và sa bàn (`tools/env/`)

Công cụ dựng bối cảnh cho tập `method: blender`: ảnh sạch → panorama / mesh MoGe; sa bàn (địa hình trần + vùng) → kit
asset → scatter theo luật → đường bay → kiểm hành lang chi tiết. Phần tính toán là numpy + scipy + Pillow trên CPU; các
bước cần GPU là tiến trình con `tools/comfy/comfy.py run` (local, miễn phí, dòng ledger tính 0) và **chỉ chạy trên máy
chủ lab**. Quy trình và luật: `.claude/skills/film-compose-shot/references/blender-method.md` (mục "Sa bàn", "Bối cảnh từ
style frame", "Bố cục từ địa lý thật"). Tài liệu gốc của từng lệnh là docstring đầu `tools/env/env.py`
(`python tools/env/env.py --help`).

| File | Việc |
|---|---|
| `env.py` | CLI: `plate-check`, `pano`, `mesh`, `fill`, `saban`, `flight`, `kit`, `scatter`, `corridor`, `demo` |
| `plate.py` | kiểm ảnh sạch trước khi biến thành hình học (mù, tương phản, độ nét, độ sáng, cháy/bệt) |
| `pano.py` | chiếu equirect ↔ phối cảnh cho `env.py pano` (quy ước panorama của MoGe) |
| `envmesh.py` | cắt mesh MoGe theo bậc độ sâu, camera, splat z-buffer, mặt nạ lỗ, khớp tỉ lệ của góc nhìn mới |
| `terrain.py` | địa hình và bản đồ vùng của sa bàn: schema `terrain.npz`, `region.npz`, dựng từ MoGe hoặc heightmap |
| `regions.json` | bảy lớp vùng (id, màu phẳng trong bản đồ vùng vẽ tay hoặc do Qwen tạo, tên tiếng Việt) |
| `kit.py` | kit asset của dự án (`out/<project>/assets/kit/`): LOD0/LOD1/impostor, `kit.json`, `KIT-INDEX.md` |
| `scatter.py` | scatter theo luật (`rules.json`), LOD mỗi instance chọn một lần theo cả đường bay |
| `flight.py` | đường bay flycam (route hoặc samples) và phép kiểm hành lang chi tiết |
| `glb.py` | đọc/ghi GLB cho các bước trên (qua `tools/blender/meshcheck.py`) |
| `demo.py` | sa bàn mẫu không GPU, không tải gì |

## Lệnh

```bash
python tools/env/env.py plate-check <ảnh> [--json F]                       # ảnh có đủ sạch để dựng hình học không (chỉ cảnh báo)
python tools/env/env.py pano <clean.png> --out <dir> --ledger L (--fov ĐỘ | --moge <x.glb>.json) [--views 6] [--caps] [--mesh] [--dry-run]
python tools/env/env.py mesh <moge.glb> --out <dir>/<tên>_env_v<NN>.glb [--edge 0.04] [--keep-sky]
python tools/env/env.py fill <env.glb> --cams <cams.json> --out <dir> --ledger L [--rounds 1] [--dry-run]
python tools/env/env.py saban <ảnh> --out <dir> [--kind moge|heightmap] [--glb <moge.glb>] [--size-m 3000] [--grid 1024] [--regions <bản đồ màu>.png] [--water-level auto|M] [--ledger L] [--dry-run]
python tools/env/env.py flight <F.json> --out <samples.json> [--terrain T.npz]
python tools/env/env.py kit add <kit> --id ID --kind K --lod0 X.glb [--lod1 Y.glb] [--impostor Z.png] --height-m H --source S --licence TEXT [--interior]
python tools/env/env.py kit lod <kit> --id ID [--ratio 0.15] | kit check <kit> | kit index <kit>
python tools/env/env.py scatter --terrain T.npz --kit K.json --rules rules.json --out S_v<NN>.npz [--regions R.npz] [--flight F.json] [--near 60] [--mid 400] [--far 2500] [--seed N]
python tools/env/env.py corridor --flight F.json --terrain T.npz [--scatter S.npz] [--mesh env.glb] --out report.json
python tools/env/env.py demo --out <dir> [--seed N] [--blend]              # sa bàn mẫu: địa hình, kit 3 loại, luật, đường bay, scatter, corridor PASS
```

- **GPU**: `pano`, `fill` và `saban --kind moge` (khi không đưa `--glb` của lần chạy trước) gọi `comfy.py run`
  (`qwen-edit`, `moge`, `moge-pano`) nên cần `--ledger` và chỉ chạy trong phiên local; `--dry-run` không gọi gì.
  `plate-check`, `mesh`, `saban --kind heightmap`, `flight`, `kit`, `scatter`, `corridor`, `demo` chạy trên CPU, ở đâu cũng được.
- **Không ghi đè**: phiên bản chỉ tăng (`_v<NN>`). `pano` và `fill` chạy tiếp được (file trạng thái trong `--out`).
- **Mã thoát**: 0 ổn (`corridor`: PASS) · 1 công cụ được gọi bị lỗi (`corridor`: FAIL) · 2 từ chối tại chỗ, chưa gọi hay
  ghi gì.
- Ảnh đưa vào hình học phải là **ảnh sạch** (rõ, sáng đều, tương phản cao, không sương, không tia sáng, không thời tiết;
  không khí thêm sau bằng lớp riêng): `plate-check` đo `haze`, `contrast`, `sharpness`, `brightness`, `clipped` và chỉ
  cảnh báo, không từ chối.
- Scatter đã tính đưa vào Blender bằng `python tools/blender/blender.py scatter <S.npz> --kit <kit.json> --terrain
  <terrain.npz> --out <dir>/saban_v<NN>.blend` (CPU, không render).

## Định dạng file

**`terrain.npz` v1** (`env.py saban`, `tools/georef.py build`; khóa lạ được bỏ qua khi đọc):

| Khóa | Kiểu | Nghĩa |
|---|---|---|
| `height` | float32 (N, N) | cao độ bằng mét; hàng 0 = bắc, cột 0 = tây; x về đông, y về bắc, gốc = tâm bản đồ |
| `size_m` | float | cạnh của bản đồ vuông, mét |
| `water_level` | float, tuỳ chọn | mực nước |
| `river` | uint8 0/255, tuỳ chọn | mặt nạ sông |
| `seen` | uint8, tuỳ chọn | 255 = đo được, 0 = phần được lấp |
| `tex`, `source` | str, tuỳ chọn | PNG cạnh file npz; nguồn |

Ô (r, c) của lưới N × N nằm tại `x = (c / (N − 1) − 0.5) · size_m`, `y = (0.5 − r / (N − 1)) · size_m`.

**`region.npz` v1**: `cls` uint8 (N, N) với 0 `forest`, 1 `rice`, 2 `village`, 3 `river`, 4 `sand`, 5 `rock`, 6 `grass`;
`names` = đúng bảy tên đó theo thứ tự. Màu của từng lớp trong bản đồ vùng (`saban --regions`, màu gần nhất thắng):
`regions.json`.

**`rules.json`** (scatter): `{"version": 1, "rules": [{"kind", "variants" (glob id của kit), "regions", "density_per_ha",
"min_spacing_m", "slope_deg": [lo, hi], "height_m", "river_dist_m", "road_dist_m", "scale"}]}`; mọi bộ lọc đều tuỳ chọn.
Lấy mẫu trên lưới có rung, tất định theo `--seed`; instance của một luật không đổi khi luật khác đổi. Mỗi instance có id
ổn định và `tint_rand` (vật liệu đọc thuộc tính này thay cho `Object Info › Random`, thứ đổi khi LOD đổi object).

**LOD theo đường bay** (`scatter --flight`): khoảng cách tới cả đường bay < `--near` → `lod0`, < `--mid` → `lod1`,
< `--far` → impostor (asset không có thì `lod1`), xa hơn hoặc ngoài mọi khung nhìn → bị loại (vẫn giữ trong file để
`corridor` kiểm). LOD cố định trong cả shot: không đổi theo từng khung, không chớp. Không có đường bay: mọi instance `lod0`.

**`flight.json`**: route `{"fps", "fov_x", "min_clear", "smooth_s", "segments": [{"type": "fly", "dur", "pts": [[u, v,
agl_m], ...], "look"} | {"type": "orbit", "dur", "centre", "radius", "a0", "a1", "agl", "look_h"}]}` (u, v trong 0..1 trên
bản đồ, u về đông, v về nam; cần `--terrain`), hoặc dạng samples `{"fps", "samples": [[t, x, y, z, yaw_deg, pitch_deg,
fov_x_deg], ...]}` (mét, hệ của `terrain.npz`; yaw 0 = nhìn về bắc, 90 = đông; pitch > 0 = ngước lên). `env.py flight` ghi
dạng samples; LOD theo đường bay của `tools/blender` đọc dạng này.

**Kit** (`<kit>/assets/<id>/<id>_lod0.glb`, `<id>_lod1.glb`, `<id>_impostor.png`, `asset.json`; `kit index` ghi
`kit.json` v1 và `KIT-INDEX.md`): mỗi asset có `kind`, `lod`, `height_m`, `footprint_m`, `tris`, `source`, `licence`,
`interior`, `tags`. GLB là glTF Y hướng lên, đơn vị mét. `kit check` đòi LOD0 + LOD1, tỉ lệ mét, nguồn, giấy phép, và nội
thất cho nhà mà máy quay bay xuyên qua. Kit là dữ liệu dự án (`out/<project>/assets/kit/`), không commit; asset dựng từ
Hunyuan3D mang giấy phép Tencent, ghi vào `ASSETS.md`.

**`corridor`**: dọc đường bay, trong `--near` không được có instance LOD nhẹ, lỗ mesh hay vùng địa hình không đo được; máy
quay cao hơn mặt đất ít nhất `--clear`; không có instance bị loại lọt vào khung. Báo cáo theo từng giây, PASS/FAIL.

## Test

`tests/test_env_glb.py`, `tests/test_env_scripts.py`, `tests/test_env_demo.py` chạy trên CPU với dữ liệu tổng hợp
(`bash tools/ci.sh`); `env.py demo --out <dir>` dựng toàn bộ chuỗi trên một sa bàn mẫu để xem bằng mắt.
