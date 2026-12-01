# tools/geo – chế độ geo-reference (`tools/georef.py`)

Dựng sa bàn từ địa lý thật bằng **dữ liệu mở dùng thương mại được, kèm credit** (issue #104). Dữ liệu quyết định **bố
cục** (dãy, thung lũng, lòng sông, ruộng, làng, đường); công cụ của lab quyết định **hình vách và đỉnh** (`--steep`,
`--cliff`, chi tiết ridged, `--erosion`, Hunyuan cho khối chính). Cách dùng trong quy trình:
`.claude/skills/film-compose-shot/references/blender-method.md`, mục "Bố cục từ địa lý thật".

**Không bao giờ** dùng ảnh Google Maps/Earth, Bing, Esri, Mapbox làm đầu vào dựng: điều khoản cấm thu thập tự động và tạo
nội dung từ ảnh của họ. Chúng chỉ là tham chiếu tinh thần cho người xem. `tests/test_georef.py` dò mã nguồn và báo lỗi khi
có tên máy chủ của các hãng đó.

## Lệnh

```
python3 tools/georef.py plan    --center 20.43,105.85 --size-km 6 --out out/<project>/georef/<slug>          # không gọi mạng, không ghi gì
python3 tools/georef.py fetch   --center 20.43,105.85 --size-km 6 --out out/<project>/georef/<slug> --yes    # chỉ sau khi chủ lab đồng ý
python3 tools/georef.py build   --out out/<project>/georef/<slug> --grid 1280 --cliff 0.85 --erosion 12 --preview
python3 tools/georef.py credits --out out/<project>/georef/<slug> --markdown                                  # dòng credit cho ASSETS.md
```

- Vùng: `--center LAT,LON --size-km N` hoặc `--bbox S,W,N,E` (tối đa 40 km). `--ring-km` (mặc định 12): cửa sổ DEM rộng
  quanh vùng cho bước dựng vách và vành xa (`ring_h`).
- `plan` in ô, cửa sổ (pixel), dung lượng ước lượng từng lớp, tổng, chỗ trống, dòng credit. `--probe` hỏi máy chủ cho số
  byte chính xác (đọc header COG, một lần tìm STAC; không gọi Overpass) – vẫn là liên lạc mạng: hỏi chủ lab trước.
- `fetch` không có `--yes` thì chỉ in kế hoạch (mã thoát 2). Có `--yes`: đọc cửa sổ bằng HTTP Range (chỉ các ô nội bộ cần
  dùng) vào `raw/`; file đã có được giữ (không ghi đè); mỗi nguồn một dòng `_credits.jsonl`. `--dem-file` /
  `--worldcover-file`: đọc ô đã có trên máy (không mạng, không cần `--yes` cho lớp đó). `--layers dem,worldcover,s2,osm`
  (dem bắt buộc). Sentinel-2: cảnh ít mây nhất phủ kín vùng (`--max-cloud`, `--s2-dates`), hoặc `--s2-item <id>`.
- `build` ghi `build_v<NN>/` (bản kế tiếp; `--version` đã có bị từ chối). `--proj local` (equirect cục bộ, mặc định) hoặc
  `utm`; `--rot-deg` xoay lưới quanh tâm.
- Mã thoát: 0 xong · 1 một lớp lỗi (các lớp khác giữ) · 2 sai cách dùng, bị từ chối, thiếu đầu vào.

## Nguồn và giấy phép

| Lớp | Nguồn | Giấy phép / credit bắt buộc | Dùng cho |
|---|---|---|---|
| `dem` | Copernicus DEM GLO-30 (AWS Open Data `copernicus-dem-30m`, COG float32, 1″) | Copernicus DEM licence; "Produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved" (đối chiếu PDF licence trước khi phát hành) | độ cao, bố cục dãy, lòng sông |
| `worldcover` | ESA WorldCover 10 m 2021 v200 (ô 3°×3°) | CC BY 4.0; "© ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium" | nước, ruộng, rừng, làng, mỏ đá |
| `s2` | Sentinel-2 L2A `visual` (TCI 10 m, UTM) qua STAC earth-search | Copernicus Sentinel data; "Contains modified Copernicus Sentinel data <năm>" | màu, bảng màu tham chiếu (không dựng hình từ ảnh) |
| `osm` | OpenStreetMap qua Overpass API | ODbL 1.0; "© OpenStreetMap contributors" | đường sông, đường đất, làng, nhà |

Gốc URL đổi được bằng biến môi trường (máy chủ dời đường dẫn, test dùng server giả): `FILM_GEOREF_DEM_URL`,
`FILM_GEOREF_WORLDCOVER_URL`, `FILM_GEOREF_STAC_URL`, `FILM_GEOREF_OVERPASS_URL`.

## Định dạng đầu ra (`build_v<NN>/`)

| File | Nội dung |
|---|---|
| `terrain.npz` | terrain.npz v1: `height` float32 (N, N) mét, hàng 0 = bắc, x đông, y bắc, gốc = tâm; `size_m`; `river` uint8 0/255; `water_level`; thêm `plain_w`, `dist_edge_river`, `wc` (lớp WorldCover lên lưới), `ring_h`, `ring_size_m`, `erosion_delta` (khi `--erosion`), `source` |
| `terrain.json` | số đo: cao min/max, % dốc > 30°/45°, % sông, % lớp WorldCover, số pixel mỏ đá |
| `region/region.npz` | region.npz v1: `cls` uint8 (0 forest, 1 rice, 2 village, 3 river, 4 sand, 5 rock, 6 grass), `names` (7 tên đó theo thứ tự); thêm `parcel`, `corridor_m`, `slope`, `dist_river`, `parcel_state`, `w1`, `w2`, `tint`, `quarry` |
| `region/layout.json` | `{"villages": [{"x","y","r"}], "roads": [[[x, y], ...]], "houses": [{"x","y","yaw","type","scale"}]}` (mét, cùng hệ) |
| `region/region_map.{json,png}`, `region/detail_{rgb,mask,aux}.png` | % diện tích từng lớp, ngưỡng dốc của đá; ảnh màu bản đồ vùng; ảnh chi tiết 2N (ruộng, bờ ruộng) như `region_map.py` |
| `vectors.json` | sông, mặt nước, đường, địa danh, nhà của OSM (mét, cùng hệ) |
| `s2_rgb.png`, `palette.json` | ảnh Sentinel-2 lấy mẫu lên lưới, 8 màu chính (chỉ tham chiếu) |
| `preview.png`, `quarry_mask.png` | với `--preview`: bóng đổ + nước; mặt nạ mỏ đá |
| `georef.json` | tâm, khung WGS84, `size_m`, lưới, m/pixel, phép chiếu (equirect: `lat0/lon0`; UTM: `zone/epsg/e0/n0`), `rot_deg`, trục, lớp và tham số đã dùng, file credit; chép ra `<out>/georef.json` lần dựng đầu |

`raw/`: `dem.npz`, `worldcover.npz` (`data`, `x0`/`y0` = kinh/vĩ độ tâm pixel (0, 0), `dx`, `dy`, `epsg`),
`s2_visual.npz` (cùng khoá, toạ độ UTM), `osm.json` (câu trả lời Overpass), mỗi lớp một `.json` meta (URL, byte, cảnh).

## Mô-đun

- `tiff.py` – bộ đọc GeoTIFF/COG tối thiểu (stdlib + numpy): TIFF thường II/MM (BigTIFF bị từ chối), tile hoặc strip,
  nén none/LZW/deflate, predictor 1/2/3, uint8/int16/uint16/float32…, 1 hoặc 3 kênh; geo tag 33550/33922/34735/42113.
  Đọc từ file hoặc HTTP Range (`RangeSource` qua `tools/netfetch.py`).
- `proj.py` – equirect cục bộ và UTM WGS84 (chuỗi Krüger, sai số vòng < 1 mm).
- `sources.py` – URL, ô, ước lượng dung lượng, câu Overpass, dòng credit.
- `terrain.py` – heightfield (chuyển từ `dem_make_terrain.py` của thử nghiệm terrain-test, cùng tác giả).
- `erosion.py` – lọc xói mòn viết lại từ mô tả của runevision (ý tưởng từ mã MPL-2.0, không chép mã; `THIRD_PARTY.md`).
- `region.py` – bản đồ vùng (chuyển từ `region_dem.py`), làng/đường/nhà OSM, lọc mỏ đá.
- `osm.py` – vector OSM sang mét, raster hoá đường và đa giác.

## Việc đầu tiên đề xuất (cần chủ lab)

Sa bàn thử "Vân Long – sông Đáy" (≈ 20.35–20.50N, 105.80–105.92E): `plan --bbox 20.35,105.80,20.50,105.92 --out
out/<project>/georef/van-long` (ô DEM N20E105 đã có trên máy: `fetch … --dem-file <ô>` không tải gì cho DEM), rồi so với sa
bàn thủ tục bằng số lớp đỉnh, % vách và ảnh cùng góc.
