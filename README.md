# Forest and Parcel Toolkit — QGIS plugin

*by Tin Dong*

Everyday tools for forest-lot (stand) and land-parcel maps in QGIS. Built for Vietnamese forestry and
cadastral data (VN-2000 coordinates, TCVN3 / VNI text) and usable with any polygon layer.

*Tiếng Việt: xem [phần dưới](#tiếng-việt).*

## Features

- **Attribute table toolbar** — show and type TCVN3 text as Unicode, Excel-style column filters, auto zoom,
  highlight filtered features, export to / import from Excel, area summary table, tidy layer (pack).
- **Layers panel and layer menu** — quick outline colors, smart labels, color by field, layer identification,
  selected-lot information drawn on the map (vertices, side lengths, areas), text-encoding conversion and
  Save As, open folder, snapping to the working layer.
- **Data tools** — field manager (safe for MapInfo TAB), lot numbering, sequence numbering, find lots in all
  layers, find and replace, attribute brush, form fill suggestions.
- **Field work** — capture and jump to coordinates (VN-2000 provincial meridians, WGS 84, UTM), coordinate
  tables, reading coordinate tables from photos (on your computer: Windows OCR or Tesseract), writing centroid
  coordinates, VN-2000 CRS detection, bearings and distances (COGO), geotagged field photos (dock, KMZ, HTML
  album).
- **Checks** — full layer check (geometry, attributes, file format, personal data) and detailed statistics to
  Excel.
- **On the map** — the information form opens when a lot is selected (one form per layer, can be switched
  off), a quick bar to go to coordinates in any format and to search lots and features in every layer with
  suggestions as you type, a one-click style for selected features (transparent or filled, adjustable opacity)
  and a glowing highlight on the segment or vertex being snapped to.

Interface languages (16): Vietnamese, English, Spanish, French, Portuguese, Chinese (Simplified), Dutch, German,
Italian, Indonesian, Malay, Filipino and Thai; Khmer, Lao and Burmese cover the menus and main dialogs, with
English for the rest. Switch instantly from **Forest and Parcel Toolkit ▸ Language**. The user guide
(`tindong/docs/guide_<lang>.html`, English for languages without a guide of their own) opens with F1 or the
**?** button of each dialog. No keyboard shortcuts are set by default; assign your own in QGIS
**Settings ▸ Keyboard Shortcuts…**.

## Requirements and privacy

- QGIS 3.34 or later (QGIS 4 supported). No extra Python packages: Excel files are read and written by the
  plugin itself.
- Optional: [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) for reading coordinates from photos
  where Windows OCR is not available.
- No account, key or internet connection. The plugin sends no data anywhere; map links (Google Maps, Google
  Earth, OpenStreetMap) only open your browser when you click them.

## Install

From QGIS: **Plugins ▸ Manage and Install Plugins…**, search for *Forest and Parcel Toolkit* (after publication), or
**Install from ZIP** with a release zip whose top folder is `tindong/`.

## Development

The plugin is the `tindong/` folder (pure Python, PyQt through `qgis.PyQt`). A smoke test loads it in an
offscreen QGIS, runs every menu and toolbar command on a synthetic layer, switches through all languages and
unloads it:

```
QT_QPA_PLATFORM=offscreen PYTHONPATH=/usr/share/qgis/python python3 tests/smoke_test.py
```

Regression tests (one script per area, made-up data, an empty folder as `HOME`) are in `tests/regress/`:

```
for t in tests/regress/test_*.py; do HOME=$(mktemp -d) QT_QPA_PLATFORM=offscreen PYTHONPATH=/usr/share/qgis/python python3 $t; done
```

Translations live in `tindong/i18n/<lang>.json` (`cau`: Vietnamese text → translation; `mau`: templates with
`{0}`, `{1}` placeholders). Text not yet translated falls back to English.

Before uploading a version, run the release gate on the zip — it repeats the plugins.qgis.org checks (Flake8 with
the rules the repository enables, Bandit, detect-secrets, the Qt6 enum-scope check, package hygiene) and must
print `RESULT: clean`. Run it with the Python of a QGIS install so the Qt6 check runs too:

```
QT_QPA_PLATFORM=offscreen PYTHONPATH=/usr/share/qgis/python python3 tools/check_release.py Tin_Dong_cong_khai_<version>.zip
```

## Author and license

Tin Dong.

Free software under the GNU General Public License v2 or later — see [LICENSE](LICENSE).

---

## Tiếng Việt

Plugin QGIS gồm các công cụ dùng hằng ngày cho bản đồ lô rừng và thửa đất: tọa độ VN-2000, chữ TCVN3/VNI,
bảng thuộc tính kiểu Excel, thực địa (tọa độ, ảnh hiện trường), kiểm tra lớp và thống kê ra Excel.

- **Bảng thuộc tính**: TCVN3 → Unicode, lọc kiểu Excel, tự zoom, tô lô đang lọc, xuất / nhập Excel, bảng tổng
  hợp diện tích, dọn lớp.
- **Bảng Lớp và menu lớp**: tô màu viền, nhãn nhanh, tô màu theo trường, nhận diện lớp, thông tin lô đang chọn,
  chuyển mã chữ và Lưu thành, mở thư mục, bắt điểm vào lớp đang làm.
- **Công cụ dữ liệu**: quản lý trường (an toàn với MapInfo TAB), đánh số lô, đánh số thứ tự, tìm lô trên mọi
  lớp, tìm và thay, chổi thuộc tính, gợi ý điền biểu mẫu.
- **Thực địa**: lấy tọa độ, đến tọa độ, bảng tọa độ, đọc tọa độ từ ảnh (ngay trên máy), ghi tọa độ tâm lô, nhận
  hệ VN-2000, góc – cạnh (COGO), ảnh hiện trường.
- **Kiểm tra**: kiểm tra toàn diện lớp và thống kê chi tiết ra Excel.
- **Trên bản đồ**: chọn lô là hiện bảng thông tin (mỗi lớp một khung, tắt được), thanh nhanh để nhảy tới tọa độ
  mọi định dạng và tìm lô / đối tượng trên mọi lớp có gợi ý khi gõ, đổi nhanh kiểu tô đối tượng đang chọn
  (trong suốt hoặc tô màu, chỉnh độ đục), tô sáng cạnh / đỉnh đang bắt điểm.

Giao diện 16 ngôn ngữ: Việt, Anh, Tây Ban Nha, Pháp, Bồ Đào Nha, Trung giản thể, Hà Lan, Đức, Ý, Indonesia,
Mã Lai, Philippines, Thái; Khmer, Lào, Miến Điện có menu và các hộp chính, phần còn lại bằng tiếng Anh. Đổi ngay
ở **Forest and Parcel Toolkit ▸ Ngôn ngữ**. Plugin không đặt sẵn phím tắt; muốn gán phím thì dùng **Settings ▸
Keyboard Shortcuts…** của QGIS. Không cần tài khoản, khóa hay Internet; plugin không gửi dữ liệu đi đâu.

Tác giả: Tin Dong. Phần mềm tự do theo giấy phép GNU GPL phiên bản 2 trở lên.
