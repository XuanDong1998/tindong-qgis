"""Danh mục mã của bảng thuộc tính lô kiểm kê rừng — dùng cho gợi ý điền thuộc tính và kiểu nhập “danh sách
mã” của Quản lý trường.

CHỈ gồm các danh mục có bảng mã rõ ràng trong nguồn; mã loại đất loại rừng (ldlr, maldlr), mã tỉnh / huyện / xã
không đưa vào (nguồn khác, dễ đổi) — các trường đó gợi ý theo giá trị đã có trong lớp.

Mỗi danh mục: (tên, [(mã, nhãn)], kiểu mã 'int' | 'text'). Khớp theo TÊN TRƯỜNG đã chuẩn hóa (bỏ dấu, chữ thường,
bỏ ký tự khác chữ số) — tên trường của sổ tay là tên chuẩn, các phần mềm GIS lâm nghiệp dùng đúng tên này.
"""
from __future__ import annotations

import re
import unicodedata

SOURCE = ("Cục Kiểm lâm — Sổ tay hướng dẫn kỹ thuật kiểm kê rừng (bảng trường dữ liệu lô); malr3 khớp TCVN 11565:2016")

CODELISTS = {
    "nggocr": ("Nguồn gốc rừng", [(1, "Rừng tự nhiên"), (2, "Rừng trồng"), (3, "Diện tích chưa có rừng")], "int"),
    "nggocrt": ("Nguồn gốc rừng trồng", [(1, "Trồng trên đất chưa có rừng"), (2, "Trồng trên đất đã có rừng"),
                                         (3, "Tái sinh chồi từ rừng trồng")], "int"),
    "thanhrung": ("Tình trạng thành rừng", [(1, "Đã thành rừng"), (2, "Chưa thành rừng")], "int"),
    "lapdia": ("Điều kiện lập địa", [(1, "Núi đất (NDAT)"), (2, "Núi đá (NDA)"), (3, "Ngập mặn (NM)"),
                                     (4, "Ngập phèn (NP)"), (5, "Ngập ngọt (NG)"), (6, "Bãi cát (CAT)")], "int"),
    "malr3": ("Loại rừng theo mục đích sử dụng", [(1, "Phòng hộ"), (2, "Đặc dụng"), (3, "Sản xuất"),
                                                  (0, "Rừng sử dụng cho mục đích khác")], "int"),
    "mamdsd": ("Mục đích sử dụng (mã)", [
        (1, "Vườn quốc gia (VQG)"), (2, "Khu dự trữ thiên nhiên (DTTN)"), (3, "Khu bảo tồn loài - sinh cảnh (BTSC)"),
        (4, "Khu bảo vệ cảnh quan (BVCQ)"), (5, "Khu rừng nghiên cứu, thực nghiệm khoa học (NCKH)"),
        (6, "Vườn thực vật quốc gia (TVQG)"), (7, "Rừng giống quốc gia (RGQG)"), (8, "Rừng phòng hộ đầu nguồn (PHDN)"),
        (9, "Rừng bảo vệ nguồn nước của cộng đồng dân cư (BVNN)"), (10, "Phòng hộ biên giới (PHBG)"),
        (11, "Rừng phòng hộ chắn gió, chắn cát (PHCC)"), (12, "Rừng phòng hộ chắn sóng, lấn biển (PHCS)"),
        (13, "Rừng sản xuất gỗ lớn (SXGL)"), (14, "Rừng sản xuất gỗ nhỏ (SXGN)"), (15, "Rừng sản xuất khác (SXK)"),
        (16, "Rừng sử dụng cho mục đích khác (MĐK)")], "int"),
    "mdsd": ("Mục đích sử dụng (ký hiệu)", [
        ("VQG", "Vườn quốc gia"), ("DTTN", "Khu dự trữ thiên nhiên"), ("BTSC", "Khu bảo tồn loài - sinh cảnh"),
        ("BVCQ", "Khu bảo vệ cảnh quan"), ("NCKH", "Khu rừng nghiên cứu, thực nghiệm khoa học"),
        ("TVQG", "Vườn thực vật quốc gia"), ("RGQG", "Rừng giống quốc gia"), ("PHDN", "Rừng phòng hộ đầu nguồn"),
        ("BVNN", "Rừng bảo vệ nguồn nước của cộng đồng dân cư"), ("PHBG", "Phòng hộ biên giới"),
        ("PHCC", "Rừng phòng hộ chắn gió, chắn cát"), ("PHCS", "Rừng phòng hộ chắn sóng, lấn biển"),
        ("SXGL", "Rừng sản xuất gỗ lớn"), ("SXGN", "Rừng sản xuất gỗ nhỏ"), ("SXK", "Rừng sản xuất khác"),
        ("MĐK", "Rừng sử dụng cho mục đích khác")], "text"),
    "dtuong": ("Đối tượng sử dụng", [
        (1, "Ban quản lý rừng đặc dụng"), (2, "Ban quản lý rừng phòng hộ"), (3, "Tổ chức kinh tế"),
        (4, "Lực lượng vũ trang (công an)"), (5, "Lực lượng vũ trang (quân đội)"), (6, "Tổ chức KH, CN, GDĐT và DN"),
        (7, "Hộ gia đình, cá nhân trong nước"), (8, "Cộng đồng dân cư"), (9, "Doanh nghiệp đầu tư nước ngoài"),
        (10, "UBND xã")], "int"),
    "trchap": ("Tình trạng tranh chấp", [(1, "Tranh chấp"), (2, "Không tranh chấp")], "int"),
    "quyensd": ("Tình trạng quyền sử dụng đất", [(1, "Giấy chứng nhận quyền sử dụng đất"), (2, "Quyết định"),
                                                 (3, "Giấy tờ khác"), (4, "Không có giấy tờ")], "int"),
    "khoan": ("Tình trạng khoán", [(1, "Nhận khoán"), (2, "Không nhận khoán")], "int"),
    "nqh": ("Tình trạng quy hoạch", [(0, "Trong quy hoạch 3 loại rừng"), (1, "Ngoài quy hoạch 3 loại rừng")], "int"),
    "ngsinh": ("Tình trạng nguyên sinh", [(1, "Rừng nguyên sinh"), (2, "Không phải rừng nguyên sinh")], "int"),
}

# tên trường chuẩn hóa → danh mục (tên khác hay gặp của cùng trường)
ALIASES = {
    "nguongocrung": "nggocr", "nguongoc": "nggocr", "nggoc": "nggocr",
    "nguongocrungtrong": "nggocrt", "nguongoctrong": "nggocrt",
    "loairung3": "malr3", "maloairung3": "malr3",
    "madoituong": "dtuong", "doituongsd": "dtuong", "dtuongsd": "dtuong",
    "tranhchap": "trchap", "quyensudung": "quyensd", "nhankhoan": "khoan",
}


def norm(name: str) -> str:
    s = unicodedata.normalize("NFD", str(name or ""))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").replace("đ", "d").replace("Đ", "D")
    return re.sub(r"[^a-z0-9]", "", s.lower())


def for_field(name: str):
    """(khóa danh mục, tên, [(mã, nhãn)], kiểu) của trường, hoặc None."""
    k = norm(name)
    k = k if k in CODELISTS else ALIASES.get(k, "")
    if not k:
        return None
    title, items, kind = CODELISTS[k]
    return k, title, list(items), kind


def label_of(name: str, value) -> str:
    """Nhãn của một mã (đọc bảng thuộc tính); '' nếu không thuộc danh mục."""
    hit = for_field(name)
    if hit is None or value is None:
        return ""
    _k, _t, items, kind = hit
    for code, lab in items:
        try:
            if (kind == "int" and int(float(str(value).replace(",", "."))) == code) or \
                    (kind == "text" and norm(value) == norm(code)):
                return lab
        except (TypeError, ValueError):
            continue
    return ""


def fits(name: str, values) -> float:
    """Phần giá trị (khác trống) của trường nằm trong danh mục — 1.0 khi khớp hết; dùng để không áp danh mục cho trường
    trùng tên nhưng khác nghĩa."""
    hit = for_field(name)
    if hit is None:
        return 0.0
    vals = [v for v in values if v not in (None, "") and str(v) != "NULL"]
    if not vals:
        return 1.0
    ok = sum(1 for v in vals if label_of(name, v))
    return ok / len(vals)
