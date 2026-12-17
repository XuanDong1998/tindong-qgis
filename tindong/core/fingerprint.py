"""Nhận loại lớp và trường theo tên trường — dùng cho nhãn thông minh, kiểm tra lớp, Sổ nhóm, chia sẻ.

- Loại lớp: lô rừng, thửa đất, ranh hành chính, ô tiêu chuẩn, kết quả rà soát Forest and Parcel Toolkit, trích lục, đường giao thông,
  sông suối, điểm, khác — kèm độ tin cậy và lý do (trường nào khớp).
- Vai trò trường: tiểu khu, khoảnh, lô, diện tích, năm trồng, loài cây, chủ rừng, CCCD… (mở rộng bộ nhận của Trích lục).
- Trường cá nhân: theo tên (họ tên, vợ/chồng, năm sinh, CCCD, ngày cấp, SĐT, email, địa chỉ, mã GCN, tờ/thửa) và theo
  giá trị mẫu (chuỗi 9/12 chữ số, số điện thoại) — để che khi chia sẻ, không in mặc định, không ghi vào nhật ký.
- Dấu vân tay cấu trúc lớp: tên trường chuẩn hóa (bỏ dấu, chữ thường, bỏ ký tự phân cách) → nhớ nhãn theo cấu trúc.
Không phụ thuộc QGIS (trừ hàm layer_* ở cuối).
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from .log import note as _log_note

TYPES = {
    "lo_rung": "Lô rừng",
    "thua_dat": "Thửa đất",
    "hanh_chinh": "Ranh hành chính",
    "otc": "Ô tiêu chuẩn",
    "td_ketqua": "Kết quả rà soát Forest and Parcel Toolkit",
    "trich_luc": "Trích lục (vùng / điểm đỉnh)",
    "giao_thong": "Đường giao thông",
    "thuy_he": "Sông suối, mặt nước",
    "quy_hoach": "Quy hoạch / phân loại rừng (3 loại rừng)",
    "duong_dong_muc": "Đường đồng mức, độ cao",
    "diem_chay": "Điểm cháy / điểm nóng (vệ tinh)",
    "eudr": "Vùng sản xuất EUDR (tệp khai báo)",
    "gps": "Dữ liệu GPS (điểm, vết)",
    "toa_do": "Điểm / bảng tọa độ",
    "bao_ton": "Khu bảo tồn",
    "diem": "Điểm",
    "khac": "Khác",
}

# vai trò → các tên chuẩn hóa (ưu tiên theo thứ tự)
ROLES = {
    "tk": ["tieukhu", "tk", "matk", "sotk", "tieu_khu"],
    "k": ["khoanh", "makhoanh", "sokhoanh", "kh"],
    "lo": ["lo", "malo", "solo", "lothua", "sohieulo", "lo_"],
    "lot_name": ["tenlo", "malorung", "maloquanly"],
    # số thứ tự / số hiệu lô (lớp có LO trống nhưng có STT) — không gồm STT_Ho (số hộ)
    "seq": ["sttlo", "stt", "sttmoi", "sttcu", "sohieu", "sothutu", "stttong", "sttvung"],
    "area": ["dientich", "dientichha", "dtha", "dt", "dtich", "area", "areaha", "shapearea", "dtlo", "dientichlo"],
    "area_doc": ["dientichsodo", "dtgcn", "dientichgcn", "dtsodo", "dientichgiay"],
    "year": ["namtrong", "namtr", "nam_trong", "namtrongrung", "ntrong"],
    "month": ["thangtrong", "thangtr"],
    "species": ["loaicay", "loai", "loaicaytrong", "caytrong", "sloai", "species", "sldlr", "loaicaychinh",
                "loaicayuuthe", "cayuuthe", "tenloai", "loaicaytr"],
    "owner": ["churung", "tenchurung", "chuho", "tenchu", "hoten", "chusudung", "chusd", "tenchusudung", "chudat",
              "tenchuho", "hotenchuho"],
    "idno": ["cccd", "socccd", "cmnd", "socmnd", "cmt", "cancuoc", "socancuoc", "sodinhdanh", "madinhdanh"],
    "birth": ["namsinh", "namsinhchu", "ngaysinh", "ns"],
    "village": ["thon", "thonlo", "thonthua", "ban", "lang", "xom", "ap", "tenthon"],
    "commune": ["xa", "tenxa", "xalo", "xathua", "maxa", "phuong"],
    "district": ["huyen", "tenhuyen", "mahuyen"],
    "province": ["tinh", "tentinh", "matinh"],
    "sheet": ["tobando", "sotobando", "soto", "to", "tobd"],
    "parcel": ["thuadat", "sothua", "thua", "sothuadat"],
    "landuse": ["mdsd", "mucdich", "loaidat", "mucdichsudung", "ldlr", "ldlr", "trangthai", "hientrang", "loairung",
                "maldlr", "malr"],
    "plot": ["otc", "maotc", "sootc", "sohieuotc", "oto", "ootc", "sooto"],
    "d13": ["d13", "d1_3", "dbh", "duongkinh"],
    "hvn": ["hvn", "chieucao", "h"],
    "name": ["ten", "name", "tensong", "tenduong", "tensuoi", "tenho", "tendiadanh"],
    "road_class": ["capduong", "loaiduong", "highway", "kieuduong", "capdg"],
    "water_class": ["loaisong", "waterway", "loaithuyhe"],
    "member": ["matv", "mathanhvien", "mahv", "mahoivien", "mafmu", "mafsc", "mahotv"],
    "fsc_year": ["namfsc", "namthamgia", "namvaonhom"],
    "status": ["trangthai", "trangthaima", "tinhtrang"],
    # trường bản đồ hiện trạng / kiểm kê rừng, quy hoạch, tọa độ, độ cao, thời gian
    "age_class": ["captuoi", "ctuoi", "captuoirung"],
    "age": ["tuoi", "tuoirung", "tuoicay"],
    "origin": ["nggocr", "nguongoc", "nguongocrung", "nggoc"],
    "plant_origin": ["nggocrt", "nguongoctrong"],
    "canopy": ["ktan", "kheptan", "dokheptan"],
    "purpose": ["malr3", "loairung3", "qh3lr", "chucnang", "mamdsd", "phanloairung", "loairungqh", "qhlr"],
    "volume": ["mgolo", "truluonglo", "truluong", "trluong", "mgo", "trluonggo"],
    "owner_code": ["machur", "machurung", "machu", "machuho"],
    "owner_type": ["dtuong", "doituong", "loaichu", "loaichurung", "dtuongsd"],
    "place": ["ddanh", "diadanh"],
    "old_lot": ["locu", "malocu", "solocu"],
    "x": ["toadox", "xbac", "xvn2000", "x", "toadobac", "xvn"],
    "y": ["toadoy", "ydong", "yvn2000", "y", "toadodong", "yvn"],
    "lon": ["kinhdo", "kd", "lon", "longitude", "long", "lng"],
    "lat": ["vido", "vd", "lat", "latitude"],
    "elev": ["docao", "elev", "elevation", "caodo", "z", "contour", "dongmuc", "duongdongmuc", "height"],
    "date": ["ngay", "date", "ngaychup", "thoigian", "acqdate", "ngayphathien", "time", "datetime"],
    "dispute": ["trchap", "tranhchap"],
    "tenure": ["quyensd", "quyensudung", "thoihansd", "thoihan"],
    "contract": ["khoan", "nhankhoan"],
}

# tên tiếng Việt của vai trò (hộp Nhận diện lớp, thanh gợi ý, thông tin lô đang chọn)
ROLE_NAMES = {
    "tk": "Tiểu khu", "k": "Khoảnh", "lo": "Lô", "lot_name": "Tên / mã lô", "seq": "Số thứ tự lô",
    "area": "Diện tích (hồ sơ)", "area_doc": "Diện tích trên giấy", "year": "Năm trồng", "month": "Tháng trồng",
    "species": "Loài cây", "owner": "Chủ rừng / chủ sử dụng", "idno": "Số CCCD", "birth": "Năm sinh",
    "village": "Thôn", "commune": "Xã", "district": "Huyện", "province": "Tỉnh", "sheet": "Tờ bản đồ",
    "parcel": "Số thửa", "landuse": "Trạng thái / loại đất", "plot": "Số hiệu ô tiêu chuẩn", "d13": "D1.3",
    "hvn": "Hvn", "name": "Tên", "road_class": "Cấp đường", "water_class": "Loại sông suối", "member": "Mã thành viên",
    "fsc_year": "Năm vào nhóm", "status": "Tình trạng", "age_class": "Cấp tuổi", "age": "Tuổi",
    "origin": "Nguồn gốc rừng", "plant_origin": "Nguồn gốc rừng trồng", "canopy": "Khép tán",
    "purpose": "Loại rừng theo mục đích (3 loại)", "volume": "Trữ lượng", "owner_code": "Mã chủ rừng",
    "owner_type": "Đối tượng chủ rừng", "place": "Địa danh", "old_lot": "Lô cũ", "x": "Tọa độ X (Bắc)",
    "y": "Tọa độ Y (Đông)", "lon": "Kinh độ", "lat": "Vĩ độ", "elev": "Độ cao", "date": "Ngày / thời gian",
    "dispute": "Tranh chấp", "tenure": "Quyền / thời hạn sử dụng", "contract": "Giao khoán",
}

# khớp gần đúng tên trường (sau khi chuẩn hóa) cho vai trò chưa nhận được bằng tên chính xác
FUZZY = {
    "tk": r"^(ma|so)?(tieukhu|tk)\d*$",
    "k": r"^(ma|so)?khoanh\d*$",
    "lo": r"^(ma|so)?lo(rung|quanly|ql)?\d*$",
    "area": r"^(dientich|dt|area|shapearea)(ha|m2|lo|gis|tt|thucte|bando|bd|tinh|hientrang|ht|kk|kiemke|giao|cn|"
            r"gcn|moi|cu)?\d*$|^s(ha|m2)$",
    "year": r"^(nam|ntr?)(trong|tr|trg)(rung|moi|cu)?\d*$|^plantyear$|^yearplant(ed)?$",
    "species": r"^(ten)?loai(cay|ct|caytrong|caychinh|cayuuthe)?\d*$|^cay(trong|chinh)?\d*$|^species$",
    "owner": r"^(ten|ho|hoten)?chu(rung|ho|dat|sudung|sd|quanly|ql)?(ten|moi|cu)?\d*$|^hoten",
    "commune": r"^(ten|ma)?(xa|phuong|xaphuong)(moi|cu)?$",
    "district": r"^(ten|ma)?huyen(cu)?$",
    "province": r"^(ten|ma)?tinh(moi|cu)?$",
    "village": r"^(ten)?(thon|ban|ap|xom|lang)(ban)?$",
}

# cấu trúc trường bản đồ hiện trạng / kiểm kê rừng thường gặp (MATINH… MALDLR, MALR3, CAPTUOI, CHURUNG…)
SCHEMA_HT = {"matinh", "mahuyen", "maxa", "xa", "tk", "khoanh", "lo", "thuad", "tobando", "ddanh", "dtich", "nggocr",
             "ldlr", "maldlr", "sldlr", "namtr", "captuoi", "ktan", "nggocrt", "thanhrung", "mgo", "mtn", "mgolo",
             "mtnlo", "lapdia", "malr3", "mdsd", "mamdsd", "dtuong", "churung", "machur", "trchap", "quyensd",
             "thoihansd", "khoan", "nqh", "nguoink", "nguoitrch", "mangnk", "mangtrch", "ngsinh", "kd", "vd",
             "capkd", "capvd", "locu", "vitrithua", "tinh", "huyen"}
SCHEMAS = {"hien_trang": "cấu trúc trường bản đồ hiện trạng / kiểm kê rừng (MALDLR, MALR3, CAPTUOI, CHURUNG…)"}
FIRE_FIELDS = {"brightness", "brightti4", "brighti4", "brightti5", "brighti5", "brightt31", "frp", "brightt"}
GPS_FIELDS = {"trackfid", "tracksegid", "tracksegpointid", "routefid", "routepointid"}
EUDR_FIELDS = {"producername", "productionplace", "producercountry", "productionplaceid"}
WDPA_FIELDS = {"wdpaid", "wdpapid", "iucncat", "desig", "desigeng", "desigtype", "statusyr", "govtype"}

PERSONAL_KINDS = {
    "ten": ("Họ tên", ["churung", "tenchurung", "chuho", "tenchu", "hoten", "chusudung", "chusd", "tenchusudung",
                       "chudat", "tenchuho", "hotenchuho", "nguoidaidien", "daidien", "tennguoi", "nguoinhan",
                       "nguoink", "nguoinhankhoan", "nguoitrch", "nguoitranhchap"]),
    "vochong": ("Vợ / chồng", ["chong", "vo", "hotenchong", "hotenvo", "tenvo", "tenchong", "vochong"]),
    "namsinh": ("Năm / ngày sinh", ["namsinh", "ngaysinh", "namsinhchu", "ns", "namsinhchong", "namsinhvo",
                                    "ngsinh"]),
    "cccd": ("Số CCCD / CMND", ["cccd", "socccd", "cmnd", "socmnd", "cmt", "cancuoc", "socancuoc", "sodinhdanh",
                                "madinhdanh", "cccdchong", "cccdvo"]),
    "ngaycap": ("Ngày / nơi cấp giấy tờ", ["ngaycapcccd", "ngaycapcmnd", "ngaycap", "noicap", "noicapcccd",
                                           "ngaycapcancuoc"]),
    "sdt": ("Số điện thoại", ["sdt", "dienthoai", "sodienthoai", "phone", "mobile", "didong", "sodt"]),
    "email": ("Email", ["email", "mail", "thudientu"]),
    "diachi": ("Địa chỉ", ["diachi", "noio", "thuongtru", "hokhau", "diachithuongtru", "choohientai"]),
    "gcn": ("Mã / ngày cấp giấy chứng nhận", ["mabiado", "sobiado", "magcn", "sogcn", "seri", "sophathanh", "sovaoso",
                                              "ngaycapbiado", "ngaycapgcn", "sogiaychungnhan", "sogcnqsdd",
                                              "ngaycapso"]),
    "thua": ("Tờ / thửa (liên kết GCN)", ["tobando", "thuadat", "sothua", "soto", "sotobando", "sothuadat"]),
}
# mức nhạy: 3 = không bao giờ in/xuất ra ngoài nếu chưa che; 2 = che khi chia sẻ; 1 = bỏ khi ẩn danh
SENSITIVITY = {"cccd": 3, "sdt": 3, "email": 3, "ngaycap": 3, "ten": 2, "vochong": 2, "namsinh": 2, "diachi": 2,
               "gcn": 2, "thua": 1}

_ID_RE = re.compile(r"^\s*(\d{9}|\d{12})\s*$")
_NUM_ID_RE = re.compile(r"^\d{9,12}$")
_PHONE_RE = re.compile(r"^\s*(\+?84|0)[\s.]?\d{2,3}([\s.]?\d{3}){2}\d?\s*$")
_DATE_RE = re.compile(r"^\s*\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\s*$")

TD_RESULT_FIELDS = {"fidgoc", "tenlo", "trangthai", "trangthaima", "tiendopct", "sodot", "thangbatdau",
                    "thangketthuc", "namkt", "dientichktha", "thangxanhlai", "cansoat", "canrasoat"}
TRICHLUC_FIELDS = {"vungkey", "lokhoa", "solo", "sodinh", "sohieu", "thutu", "stt", "dthinhm2"}


def norm(name: str) -> str:
    """'Năm_Trồng ' → 'namtrong' (bỏ dấu, đ → d, chữ thường, bỏ mọi ký tự không phải chữ/số)."""
    s = unicodedata.normalize("NFD", str(name or ""))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").replace("đ", "d").replace("Đ", "D")
    return re.sub(r"[^a-z0-9]", "", s.lower())


def roles(field_names: list) -> dict:
    """{vai trò: tên trường} — mỗi trường một vai trò, khớp chính xác tên chuẩn hóa theo thứ tự ưu tiên."""
    by = {}
    for n in field_names:
        by.setdefault(norm(n), n)
    out, used = {}, set()
    for role, pats in ROLES.items():
        for p in pats:
            n = by.get(p)
            if n and n not in used:
                out[role] = n
                used.add(n)
                break
    return out


def roles_full(field_names: list) -> tuple[dict, dict]:
    """(vai trò → trường, vai trò → cách nhận) — tên chính xác như roles(), thêm khớp gần đúng (FUZZY) cho vai trò
    chưa có, chỉ với trường chưa dùng."""
    r = roles(field_names)
    how = {k: "tên" for k in r}
    used = set(r.values())
    for role, pat in FUZZY.items():
        if role in r:
            continue
        rx = re.compile(pat)
        for n in field_names:
            if n in used:
                continue
            if rx.match(norm(n)):
                r[role] = n
                how[role] = "tên gần đúng"
                used.add(n)
                break
    return r, how


def schema_of(field_names: list) -> str:
    """Khóa cấu trúc trường quen thuộc ('hien_trang') hoặc ''."""
    nset = {norm(n) for n in field_names}
    if len(nset & SCHEMA_HT) >= 10:
        return "hien_trang"
    return ""


def role_candidates(field_names: list) -> dict:
    """{vai trò: [mọi trường khớp, theo thứ tự ưu tiên của mẫu tên]} — để chọn trường theo tỷ lệ có dữ liệu.
    Một trường có thể là ứng viên của nhiều vai trò; tên chuẩn hóa trùng nhau thì giữ trường đầu."""
    by = {}
    for n in field_names:
        by.setdefault(norm(n), n)
    out = {}
    for role, pats in ROLES.items():
        lst = [by[p] for p in pats if p in by]
        if lst:
            out[role] = list(dict.fromkeys(lst))
    return out


def personal_fields(field_names: list, samples: dict | None = None) -> dict:
    """{tên trường: loại cá nhân}. samples {tên: [giá trị mẫu]} → nhận thêm cột chứa CCCD / SĐT dù tên không gợi ý."""
    out = {}
    for n in field_names:
        k = norm(n)
        for kind, (_lab, pats) in PERSONAL_KINDS.items():
            if k in pats:
                out[n] = kind
                break
        else:
            # tên ghép: "Ten_Chu_Rung_Moi", "CCCD_ChuHo", "SDT_lien_he"…
            if re.search(r"(cccd|cmnd|cancuoc|dinhdanh)", k):
                out[n] = "cccd"
            elif re.search(r"(dienthoai|^sdt|sdt$|mobile|phone)", k):
                out[n] = "sdt"
            elif re.search(r"(hoten|churung|chuho|tenchu)", k):
                out[n] = "ten"
            elif re.search(r"(email)", k):
                out[n] = "email"
    if samples:
        for n, vals in samples.items():
            if n in out:
                continue
            v, nums = [], 0
            for x in vals:
                if x is None or isinstance(x, bool):
                    continue
                if isinstance(x, float) and x == x and x.is_integer():
                    x = int(x)
                if isinstance(x, int):
                    nums += 1
                t = str(x).strip()
                if t and t not in ("NULL", "0"):
                    v.append(t)
            if len(v) < 3:
                continue
            idre = _NUM_ID_RE if nums >= 0.6 * len(v) else _ID_RE  # cột số: CCCD mất số 0 đầu → 9–12 chữ số
            ids = sum(1 for x in v if idre.match(x))
            ph = sum(1 for x in v if _PHONE_RE.match(x))
            if ids >= 0.6 * len(v):
                out[n] = "cccd"
            elif ph >= 0.6 * len(v):
                out[n] = "sdt"
    return out


def fingerprint(field_names: list) -> str:
    """Dấu vân tay cấu trúc (12 ký tự hex) — chỉ theo tập tên trường chuẩn hóa, không theo thứ tự, kiểu hay dữ liệu
    (cùng mẫu bảng xuất ra Shapefile hay GeoJSON vẫn cùng dấu)."""
    s = "|".join(sorted({norm(n) for n in field_names if norm(n) not in ("fid", "ogcfid", "id", "objectid")}))
    return hashlib.sha1(s.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]


def detect_type(field_names: list, geom: str, n_features: int | None = None) -> tuple[str, float, dict, list]:
    """(loại, độ tin cậy 0–1, vai trò, [lý do]). geom: 'polygon' | 'line' | 'point' | 'none'."""
    r, _how = roles_full(field_names)
    nset = {norm(n) for n in field_names}
    why: list = []
    if nset & TD_RESULT_FIELDS and len(nset & TD_RESULT_FIELDS) >= 4:
        return "td_ketqua", 0.95, r, ["có các trường kết quả rà soát của plugin (" +
                                      ", ".join(sorted(nset & TD_RESULT_FIELDS)[:4]) + "…)"]
    if len(nset & TRICHLUC_FIELDS) >= 3:
        return "trich_luc", 0.9, r, ["có các trường của Trích lục (" + ", ".join(sorted(nset & TRICHLUC_FIELDS)[:4])
                                     + "…)"]
    # các loại dữ liệu nhận bằng bộ trường đặc trưng
    if len(nset & EUDR_FIELDS) >= 2:
        return "eudr", 0.9, r, ["có trường khai báo EUDR (" + ", ".join(sorted(nset & EUDR_FIELDS)) + ")"]
    if nset & FIRE_FIELDS and (nset & {"acqdate", "confidence", "acqtime", "satellite"}) and geom in ("point", "none"):
        return "diem_chay", 0.9, r, ["có trường điểm nóng vệ tinh (" + ", ".join(sorted(nset & FIRE_FIELDS)) + ")"]
    if nset & GPS_FIELDS or ({"ele", "time"} <= nset and nset & {"sym", "name", "cmt", "desc"}):
        return "gps", 0.85, r, ["có trường của tệp GPS (ele, time, track…)"]
    if len(nset & WDPA_FIELDS) >= 2:
        return "bao_ton", 0.85, r, ["có trường khu bảo tồn (WDPA: " + ", ".join(sorted(nset & WDPA_FIELDS)) + ")"]
    if geom == "none":
        if ("x" in r and "y" in r) or ("lon" in r and "lat" in r):
            return "toa_do", 0.8, r, ["bảng chưa có hình, có cột tọa độ (" + ", ".join(
                r[k] for k in ("x", "y", "lon", "lat") if k in r) + ")"]
        return "khac", 0.2, r, ["bảng không có hình"]
    if geom == "polygon" and schema_of(field_names) == "hien_trang":
        return "lo_rung", 0.97, r, [SCHEMAS["hien_trang"]]
    if geom == "line":
        if "road_class" in r or any(re.search(r"(duong|road|highway|giaothong)", x) for x in nset):
            return "giao_thong", 0.7, r, ["lớp đường, có trường cấp / loại đường"]
        if "water_class" in r or any(re.search(r"(song|suoi|kenh|waterway|thuy)", x) for x in nset):
            return "thuy_he", 0.7, r, ["lớp đường, có trường sông / suối"]
        if "elev" in r:
            return "duong_dong_muc", 0.75, r, [f"lớp đường, có trường độ cao ({r['elev']})"]
        return "khac", 0.3, r, ["lớp đường"]
    if geom == "point":
        if "plot" in r or ("d13" in r and "hvn" in r):
            return "otc", 0.85, r, ["có trường số hiệu ô tiêu chuẩn / D1.3, Hvn"]
        if ("x" in r and "y" in r) or ("lon" in r and "lat" in r):
            return "toa_do", 0.6, r, ["lớp điểm có cột tọa độ (" + ", ".join(
                r[k] for k in ("x", "y", "lon", "lat") if k in r) + ")"]
        return "diem", 0.5, r, ["lớp điểm"]
    lotish = "lo" in r or "lot_name" in r  # mã lô dạng “Ma_Lo_Rung” cũng tính như trường lô
    score_lo = sum(k in r for k in ("tk", "k")) * 0.25 + (0.25 if lotish else 0) + \
        sum(k in r for k in ("year", "species", "owner")) * 0.1
    score_thua = sum(k in r for k in ("sheet", "parcel")) * 0.35 + ("landuse" in r) * 0.1
    if "plot" in r or ("d13" in r and "hvn" in r):
        return "otc", 0.85, r, ["có trường số hiệu ô tiêu chuẩn / D1.3, Hvn"]
    if score_lo >= 0.5:
        why.append("có trường " + ", ".join(r[k] for k in ("tk", "k", "lo", "lot_name", "year", "species", "owner")
                                             if k in r))
        return "lo_rung", min(0.99, 0.5 + score_lo / 2), r, why
    if score_thua >= 0.7:
        why.append("có trường tờ bản đồ / số thửa (" + ", ".join(r[k] for k in ("sheet", "parcel") if k in r) + ")")
        return "thua_dat", 0.85, r, why
    if "purpose" in r and score_lo < 0.5 and "parcel" not in r:
        return "quy_hoach", 0.7, r, [f"có trường loại rừng theo mục đích ({r['purpose']}), không có tiểu khu / lô"]
    if ("commune" in r or "province" in r or "district" in r) and ("tk" not in r and not lotish) and \
            not (set(r) & {"year", "species", "owner"}) and (n_features is None or n_features <= 5000) and \
            len(nset) <= 15:
        return "hanh_chinh", 0.7, r, ["có trường xã / huyện / tỉnh, ít trường khác"]
    if score_lo >= 0.25 and ("year" in r or "species" in r):
        return "lo_rung", 0.6, r, ["có trường năm trồng / loài cây"]
    if geom == "polygon":
        return "khac", 0.3, r, ["lớp vùng"]
    return "khac", 0.2, r, []


def geom_kind_name(geometry_type: int) -> str:
    """QgsWkbTypes.GeometryType / Qgis.GeometryType (0 điểm, 1 đường, 2 vùng, 3 không rõ, 4 không hình)."""
    return {0: "point", 1: "line", 2: "polygon"}.get(int(geometry_type), "none")


def layer_geom_kind(layer) -> str:
    try:
        gt = layer.geometryType()
        return geom_kind_name(int(gt.value) if hasattr(gt, "value") else int(gt))
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.fingerprint:layer_geom_kind", _td_e)
        return "none"


def layer_samples(layer, names: list | None = None, limit: int = 300) -> dict:
    """{tên trường: [giá trị]} từ tối đa `limit` đối tượng đầu (không hình học) — để nhận trường cá nhân theo giá trị."""
    from qgis.core import QgsFeatureRequest

    flds = layer.fields()
    idx = [flds.indexOf(n) for n in (names or flds.names())]
    idx = [i for i in idx if i >= 0]
    req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes(idx).setLimit(limit)
    out = {flds.at(i).name(): [] for i in idx}
    for f in layer.getFeatures(req):
        for i in idx:
            out[flds.at(i).name()].append(f.attribute(i))
    return out


def layer_profile(layer) -> dict:
    """Tóm tắt một lớp vector: loại, vai trò, trường cá nhân, dấu vân tay."""
    names = layer.fields().names()
    gk = layer_geom_kind(layer)
    t, conf, r, why = detect_type(names, gk, layer.featureCount())
    cand = [f.name() for f in layer.fields() if not f.typeName().lower().startswith(("date", "bool", "time"))]
    samples = layer_samples(layer, cand[:80])
    return {"type": t, "type_name": TYPES[t], "confidence": conf, "roles": r, "why": why, "geom": gk,
            "personal": personal_fields(names, samples), "fingerprint": fingerprint(names)}
