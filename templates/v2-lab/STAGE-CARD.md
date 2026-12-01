# Thẻ công đoạn <N> – <tên công đoạn> · <đối tượng> · <thí nghiệm / phiên bản>

> Mẫu thẻ công đoạn V2-B1 (spec `docs/superpowers/specs/2026-12-01-v2-b1-creature-research.md` mục 3). Một thẻ cho mỗi
> công đoạn × đối tượng × lần thử; đặt cạnh dữ liệu trong `out/_v2-lab/b1/<khu>/` (không commit). Mọi kết luận có ảnh
> hoặc clip + số đo trên máy lab; mức tự động hoá đo bằng số lần người can thiệp và số phút, không bằng tuyên bố.

| Trường | Giá trị |
|---|---|
| Công đoạn | <1–10> <tên> (đầu vào → đầu ra) |
| Đối tượng | <sinh vật / vật thử; concept nào, đã duyệt chưa> |
| Ngày, người làm | <YYYY-MM-DD>, <agent / phiên> |
| Trạng thái | thử / đạt / không đạt / chờ chủ lab |
| Thư mục dữ liệu | `out/_v2-lab/b1/<khu>/...` |

## 1. Ảnh preview
Turntable stills (trước, 3/4, bên, sau) + 1 cận; cùng góc máy, cùng ánh sáng với bản so sánh (V1 ↔ V2 hoặc phương án A ↔ B).

| Trước | 3/4 | Bên | Sau | Cận |
|---|---|---|---|---|
| `<đường dẫn>` | `<...>` | `<...>` | `<...>` | `<...>` |

## 2. Thông số kỹ thuật
Công cụ + phiên bản (Blender, ComfyUI, model + sha256/bộ trong `comfy.lock.json`), lệnh đầy đủ, seed, tham số chính,
đầu vào (đường dẫn + sha256), đầu ra (đường dẫn, dung lượng), giấy phép mọi thứ dùng (ghi `ASSETS.md` nếu vào phim).

```
<lệnh đã chạy>
```

## 3. Số đo
| Số đo | Giá trị | Ngưỡng / mục tiêu | Đạt? | Nguồn (file log / json) |
|---|---|---|---|---|
| Thời gian GPU (s) | | | | |
| VRAM đỉnh (GB) | | ≤ 16 | | |
| <số đo riêng của công đoạn: IoU bóng, kín, số mảnh, tam giác, Chamfer, s/khung, ΔE...> | | | | |

## 4. Đánh giá chất lượng
- **Chủ lab:** <nhận xét nguyên văn, ngày> (chưa xem: ghi "chưa xem").
- **Bằng chứng số:** <số đo nào ủng hộ / phản bác nhận xét>.
- **Critic độc lập:** <agent/người không làm thí nghiệm, chỉ xem ảnh + số đo; nhận xét, ngày>.

## 5. Giới hạn hiện tại
<cái chưa làm được, lỗi đã thấy (kèm ảnh), điều kiện mà kết quả không còn đúng>

## 6. Cách cải thiện
<bước tiếp theo cụ thể, mỗi bước một giả thuyết đo được; ưu tiên kho mẫu miễn phí/mã nguồn mở trước khi tự dựng>

## 7. Mức tự động hoá (đo)
| Bước | Ai làm | Số lần người can thiệp | Phút người | Phút máy |
|---|---|---|---|---|
| | máy / người | | | |
| **Tổng** | | | | |

Xếp mức: tự động hoàn toàn (0 can thiệp) · bán tự động (chọn/duyệt) · cần người · chưa có giải pháp đủ chất lượng.
