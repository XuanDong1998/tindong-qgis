"""Bảng tham chiếu cho Kiểm tra toàn diện lớp.

Tỉnh có từ 2 kinh tuyến trục: cơ quan quản lý đất đai cấp tỉnh chọn một kinh tuyến phù hợp khu đo; bản đồ địa chính
đã lập trước sáp nhập GIỮ NGUYÊN kinh tuyến trục cũ (điểm a khoản 3 Điều 27 TT 26/2024, bổ sung bởi TT 23/2025). Bản
trích văn bản từ PDF bị lẫn cột ở vài tỉnh (Phú Thọ, TP. Hồ Chí Minh, Đồng Nai, Lâm Đồng): với các tỉnh này plugin
chấp nhận thêm kinh tuyến trục của các tỉnh cũ đã nhập vào (Hòa Bình 106°00', Bà Rịa – Vũng Tàu 107°45', Đồng Nai cũ
107°45', Bình Phước 106°15', Đắk Nông / Bình Thuận 108°30') — đúng quy tắc giữ nguyên kinh tuyến cũ ở trên. Kiểm tra
này chỉ là CẢNH BÁO: bạn đối chiếu hồ sơ gốc trước khi sửa hệ tọa độ.
"""
from __future__ import annotations

import re
import unicodedata

KTT = {
    "laichau": [103.0], "dienbien": [103.0], "sonla": [104.0], "angiang": [104.5, 104.75],
    "camau": [104.5, 105.0], "laocai": [104.75], "nghean": [104.75], "phutho": [104.75, 105.0, 106.0],
    "thanhhoa": [105.0], "dongthap": [105.0, 105.75], "cantho": [105.0, 105.5], "hanoi": [105.0],
    "ninhbinh": [105.0, 105.5], "tuyenquang": [105.5, 106.0], "haiphong": [105.5, 105.75], "hatinh": [105.5],
    "bacninh": [105.5, 107.0], "hungyen": [105.5], "tayninh": [105.5, 105.75], "vinhlong": [105.5, 105.75],
    "caobang": [105.75], "hochiminh": [105.75, 107.75], "dongnai": [106.25, 107.75], "quangtri": [106.0, 106.25],
    "thainguyen": [106.5], "hue": [107.0], "langson": [107.25], "quangngai": [107.5, 108.0], "quangninh": [107.75],
    "danang": [107.75], "lamdong": [107.75, 108.5], "khanhhoa": [108.25], "gialai": [108.25, 108.5],
    "daklak": [108.5],
}
KTT_SOURCE = ("Phụ lục 01 TT 26/2024/TT-BTNMT, sửa bởi khoản 5 Điều 8 TT 23/2025/TT-BNNMT (từ 01/7/2025); bản đồ lập "
              "trước sáp nhập giữ kinh tuyến trục cũ")

# khung bao lãnh thổ đất liền + đảo gần bờ (kinh độ, vĩ độ) — chỉ dùng khi không có ranh tỉnh kèm plugin
VN_BBOX = (102.10, 8.30, 117.90, 23.45)


def norm_province(name: str) -> str:
    s = unicodedata.normalize("NFD", str(name or ""))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").replace("đ", "d").replace("Đ", "D").lower()
    s = re.sub(r"^(thanh pho|tp\.?|tinh)\s+", "", s.strip())
    s = re.sub(r"[^a-z]", "", s)
    return {"thuathienhue": "hue", "tphochiminh": "hochiminh", "thanhphohochiminh": "hochiminh",
            "daklakk": "daklak", "daclac": "daklak", "daklac": "daklak"}.get(s, s)


def ktt_for(province: str) -> list:
    return KTT.get(norm_province(province), [])


def fmt_deg(v: float) -> str:
    d = int(v)
    m = round((v - d) * 60)
    return f"{d}°{m:02d}'"


# Danh mục loài cây trồng rừng thường gặp (gợi ý; bạn sửa trong hộp Kiểm tra lớp ▸ Danh mục) — chỉ dùng khi bật
SPECIES_HINT = ["Keo lai", "Keo tai tượng", "Keo lá tràm", "Keo", "Bạch đàn", "Bạch đàn urô", "Thông", "Thông ba lá",
                "Thông mã vĩ", "Cao su", "Quế", "Hồi", "Mỡ", "Lát hoa", "Sao đen", "Dầu", "Muồng", "Trẩu", "Tràm",
                "Phi lao", "Xoan", "Sa mộc", "Lim xanh", "Giổi", "Trám", "Re", "Luồng", "Tre"]
