"""Tự nhận diện lớp khi mở: loại bản đồ, trường nào là gì, chữ TCVN3, hệ tọa độ — cho mọi phần của plugin
(thanh gợi ý khi thêm lớp, nhãn, thông tin lô đang chọn, hộp Nhận diện lớp).

Ba tầng, tầng sau chỉ điền chỗ tầng trước chưa nhận được:
1. Tên trường chính xác (bảng ROLES của fingerprint) và gần đúng (FUZZY: “Ma_Lo_Rung”, “Dien_tich_ha”…);
2. Giá trị mẫu (≤ 300 đối tượng đầu, không đọc hình): năm 1950–2035 → năm trồng; tên loài cây → loài; mã trạng thái
   (TXG, RTG, DT1…) → trạng thái; họ tên / “Hộ ông…”, “Công ty…” → chủ; “Xã …” → xã. Trường TCVN3 được đổi sang
   Unicode trước khi xét;
3. Hình (≤ 150 đối tượng đầu): trường số có giá trị khớp diện tích tính từ hình (ha hoặc m²) → diện tích, kèm đơn vị.
Anh sửa được trong hộp Nhận diện lớp; phần sửa nhớ theo cấu trúc lớp (dấu vân tay tên trường) và thắng tự nhận.
Kết quả giữ trong bộ nhớ theo lớp, tính lại khi lớp đổi cấu trúc, số đối tượng, hệ tọa độ hoặc bạn sửa.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

from .. import settings as S
from . import area as AR
from . import fingerprint as FP
from . import num as NUM
from . import vnenc as V
from .log import note as _log_note

MEM = "id_mem"
SAMPLE = 300
GEOM_SAMPLE = 150
_CACHE: dict = {}

ROLE_SHORT = {"tk": "tiểu khu", "k": "khoảnh", "lo": "lô", "lot_name": "mã lô", "seq": "STT", "species": "loài",
              "year": "năm trồng", "area": "diện tích", "owner": "chủ", "landuse": "trạng thái",
              "purpose": "3 loại rừng", "sheet": "tờ", "parcel": "thửa", "commune": "xã", "district": "huyện",
              "province": "tỉnh", "plot": "OTC", "d13": "D1.3", "hvn": "Hvn", "x": "X", "y": "Y", "lon": "kinh độ",
              "lat": "vĩ độ", "elev": "độ cao", "date": "ngày", "name": "tên", "age_class": "cấp tuổi",
              "village": "thôn", "road_class": "cấp đường", "water_class": "loại sông suối"}
# vai trò hiện trong câu tóm tắt / hộp Nhận diện, theo loại lớp (thứ tự hiện)
KEY_ROLES = {
    "lo_rung": ["tk", "k", "lo", "lot_name", "seq", "species", "year", "area", "landuse", "purpose", "owner",
                "commune", "village", "age_class", "origin", "canopy", "volume", "owner_code", "old_lot"],
    "thua_dat": ["sheet", "parcel", "area", "area_doc", "landuse", "owner", "commune", "village"],
    "hanh_chinh": ["province", "district", "commune", "village", "name"],
    "otc": ["plot", "d13", "hvn", "species", "x", "y", "lon", "lat"],
    "quy_hoach": ["purpose", "name", "area", "commune"],
    "toa_do": ["seq", "x", "y", "lon", "lat", "name"],
    "duong_dong_muc": ["elev"],
    "diem_chay": ["date", "lon", "lat"],
    "eudr": ["area", "name"],
    "gps": ["name", "date", "elev"],
    "giao_thong": ["name", "road_class"],
    "thuy_he": ["name", "water_class"],
}
SUMMARY_ROLES = {
    "lo_rung": ["lo", "lot_name", "k", "tk", "species", "year", "area", "landuse"],
    "thua_dat": ["sheet", "parcel", "area", "landuse"],
    "hanh_chinh": ["province", "district", "commune"],
    "otc": ["plot", "d13", "hvn"],
    "toa_do": ["seq", "x", "y", "lon", "lat"],
    "quy_hoach": ["purpose", "name"],
}

_SPECIES_RX = re.compile(
    r"\b(keo|bach dan|thong|cao su|que|hoi|mo|lat|sao den|sao|dau|muong|trau|tram|phi lao|xoan|sa moc|lim|gioi|tram|"
    r"re|luong|tre|bo de|mac ca|dieu|ca phe|tech|xa cu|tram huong|do bau|huynh|sua|vang tam|bang|thanh that|lim xanh|"
    r"mit|nhan|vai|cam|buoi|che|dao|chuoi)\b")
_STATUS_RX = re.compile(r"^(TX|RT|DT|RL|HG|NU|TN|TL|DN|MN|DK|RN|NN|LO|CD|DTR|DKH|DNN|RTG|RTN|RTC|RTK|RTTN|TXDG|TXDN)"
                        r"[A-Z0-9\-]{0,4}$")
_OWNER_RX = re.compile(r"^(nguyen|tran|le|pham|hoang|huynh|phan|vu|vo|dang|bui|do|ho|ngo|duong|ly|dinh|dao|trinh|"
                       r"truong|mai|cao|lam|luong|ha|quach|chu|kieu|ho gia dinh|ho ong|ho ba|ho|ong|ba|cong ty|ubnd|"
                       r"bql|ban quan ly|htx|hop tac xa|cong dong|lam truong|doanh nghiep|chi nhanh|nhom ho|"
                       r"cty|tct|tong cong ty)\b")
# Chữ Thái so sau khi bỏ dấu như _plain (dấu nguyên âm trên / dưới bị bỏ: “จังหวัด” → “จงหวด”); chữ Thái viết liền,
# không có ranh giới từ → không dùng \b cho chữ Thái.
_COMMUNE_RX = re.compile(r"^(?:(xa|phuong|thi tran|tt|desa|kelurahan|barangay|brgy|tambon|khum|sangkat|mukim|comune|"
                         r"commune|gemeinde|gemeente|municipio|municipality)\b|ตำบล|ต\.)")
_DISTRICT_RX = re.compile(r"^(?:(huyen|quan|thi xa|kecamatan|kec|amphoe|amphur|srok|khan|muang|daerah|district|"
                          r"distrito|landkreis|kreis|county)\b|อำเภอ|อ\.)")
_PROVINCE_RX = re.compile(r"^(?:(tinh|provinsi|prov|changwat|khet|province|provincia|provinz|provincie|negeri)\b|"
                          r"จงหวด|จ\.)")
# loài cây trồng phổ biến ở các nước (tên thường gọi tiếng Anh / Indonesia / Malaysia / Tây Ban Nha / Bồ Đào Nha /
# Pháp / Đức / Hà Lan / Ý và tên khoa học) — bổ sung cho tên Việt Nam ở trên
_SPECIES_INTL_RX = re.compile(
    r"\b(acacia|mangium|auriculiformis|eucalypt\w*|eucalipto|pinus|pine|pino|teak|tectona|teca|jati|rubber|hevea|"
    r"karet|getah|gmelina|albizia|falcataria|sengon|paraserianthes|mahogany|mahoni|caoba|swietenia|khaya|meranti|"
    r"shorea|dipterocarp\w*|keruing|oil palm|elaeis|sawit|cocoa|cacao|kakao|theobroma|coffee|coffea|kopi|cafe|"
    r"cashew|anacardium|jambu mete|durian|poplar|populus|spruce|picea|abies|quercus|fagus|betula|larix|larch|"
    r"pseudotsuga|douglas|cedrus|cupressus|cypress|casuarina|melaleuca|bamboo|bambu|buluh|azadirachta|neem|"
    r"leucaena|lamtoro|calliandra|paulownia|grevillea|terminalia|anthocephalus|neolamarckia|jabon|kayu putih|"
    r"santalum|sandalwood|cendana|aquilaria|agarwood|gaharu|macadamia|ramin|merbau|intsia|eusideroxylon|ulin|"
    r"oak|beech|birch|roble|haya|abedul|chene|hetre|bouleau|epicea|sapin|kiefer|fichte|tanne|eiche|buche|birke|"
    r"larche|laerche|beuk|berk|lariks|abete|quercia|faggio|betulla|larice|castagno|robinia)\b|ยางพารา|ยคา|กระถน")
# chủ là người / tổ chức ở các nước: danh xưng đứng đầu, hoặc đuôi tên công ty, hợp tác xã
_OWNER_INTL_RX = re.compile(
    r"^(?:(pt|cv|ud|kud|koperasi|bapak|bpk|ibu|sdr|sdri|encik|puan|tuan|haji|hj|hajjah|mr|mrs|ms|miss|don|dona|sr|"
    r"sra|senor|senora|herr|frau|mme|mlle|dhr|mevr|sig|sigra|gng|ginang|ginoo)\b|นางสาว|นาง|นาย)|"
    r"\b(sdn bhd|bhd|ltd|limited|co ltd|company|corporation|corp|inc|llc|gmbh|ltda|sarl|tbk|cooperative|coop)\.?$")


def _plain(s: str) -> str:
    """Chữ thường không dấu, khoảng trắng đơn (đ → d) để so mẫu."""
    import unicodedata

    t = unicodedata.normalize("NFD", str(s))
    t = "".join(c for c in t if unicodedata.category(c) != "Mn").replace("đ", "d").replace("Đ", "D").lower()
    return re.sub(r"\s+", " ", t).strip()


@dataclass
class Identity:
    layer_id: str = ""
    fingerprint: str = ""
    type: str = "khac"
    type_name: str = "Khác"
    confidence: float = 0.0
    schema: str = ""
    geom: str = "none"
    n: int = 0
    roles: dict = field(default_factory=dict)        # vai trò → trường
    how: dict = field(default_factory=dict)          # vai trò → “tên” | “tên gần đúng” | “giá trị: …” | “bạn chọn”
    why: list = field(default_factory=list)
    personal: dict = field(default_factory=dict)     # trường → loại cá nhân
    tcvn: set = field(default_factory=set)           # trường chữ TCVN3
    area_unit: str = ""                              # đơn vị trường diện tích: “ha” | “m2” | “”
    crs: dict = field(default_factory=dict)          # kết quả crs_check
    overridden: bool = False
    ms: int = 0

    def field(self, role: str) -> str:
        return self.roles.get(role, "")

    def code_fields(self) -> list:
        """Trường mã lô theo thứ tự dùng (lô → tên / mã lô → STT)."""
        return [self.roles[k] for k in ("lo", "lot_name", "seq") if self.roles.get(k)]

    def summary(self, limit: int = 6) -> str:
        """“lô LO · khoảnh KHOANH · loài SLDLR · năm trồng NAMTR · diện tích DTICH (ha)” — vai trò chính theo loại."""
        keys = SUMMARY_ROLES.get(self.type) or [k for k in ("name", "date") if k in self.roles]
        parts = []
        for k in keys:
            f = self.roles.get(k)
            if not f or (k == "lot_name" and self.roles.get("lo")):
                continue
            short = ROLE_SHORT.get(k, k)
            # “STT STT”, “X X”: tên trường đã nói vai trò (nhãn không dấu trùng tên trường) → chỉ ghi tên trường
            t = f if short == _plain(short).upper() and _plain(f) == _plain(short) else f"{short} {f}"
            if k == "area" and self.area_unit:
                t += f" ({'m²' if self.area_unit == 'm2' else 'ha'})"
            parts.append(t)
            if len(parts) >= limit:
                break
        return " · ".join(parts)


# ---------------------------------------------------------------- nhớ phần bạn sửa
def override(fp: str) -> dict:
    v = S.recall(MEM, fp)
    return v if isinstance(v, dict) else {}


def save_override(fp: str, type_: str | None, roles: dict) -> None:
    """roles {vai trò: trường | ""} — "" = bạn chọn “không có”."""
    S.remember(MEM, fp, {"type": type_ or "", "roles": dict(roles)}, limit=300)
    invalidate()


def clear_override(fp: str) -> None:
    S.forget(MEM, fp)
    invalidate()


def invalidate(layer_id: str | None = None) -> None:
    if layer_id is None:
        _CACHE.clear()
    else:
        _CACHE.pop(layer_id, None)


# ---------------------------------------------------------------- đoán theo giá trị
def _num(v):
    return NUM.parse_vn(v)


def _texts(vals: list, tcvn: bool) -> list:
    out = []
    for v in vals:
        if v is None or isinstance(v, bool) or isinstance(v, (int, float)):
            continue
        t = str(v).strip()
        if not t or t.upper() == "NULL":
            continue
        if tcvn:
            try:
                t = V.to_unicode(t)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.layer_ident:_texts", _td_e)
        out.append(t)
    return out


_LOTCODE_RX = re.compile(r"^\d{1,4}[a-zđ]{0,2}\d?$", re.I)


def guess_by_values(samples: dict, taken: set, tcvn: set, lot_codes: bool = False) -> dict:
    """{vai trò: (trường, lý do)} cho năm trồng, loài, trạng thái, chủ, xã (và mã lô nếu lot_codes) — chỉ xét trường
    chưa dùng."""
    out: dict = {}
    for name, vals in samples.items():
        if name in taken:
            continue
        nn = [v for v in vals if v is not None and str(v).strip() not in ("", "NULL")]
        if len(nn) < 3:
            continue
        key = FP.norm(name)
        # năm trồng: số nguyên 1950–2035; bỏ trường gợi tên năm khác (sinh, khai thác, kiểm kê, cấp, giao…)
        if "year" not in out and not re.search(r"(sinh|kt|khaithac|kk|kiemke|cap|giao|ky|bc|baocao|cn|capnhat|ns|"
                                               r"birth|lahir|harvest|panen|tebang|cut|fell|survey|inventor|census|"
                                               r"issue|update|report|creat|modif|edit|expir|valid|cert|audit|acq|"
                                               r"captur|image|scene|photo|fire|burn|loss|gain|chang|start|end|"
                                               r"built|construct|nacim|nascim|naiss|geburt|geboorte|nascita)", key):
            nums = [_num(v) for v in nn]
            yr = [x for x in nums if x is not None and x == int(x) and 1950 <= x <= 2035]
            if len(yr) >= 0.85 * len(nn):
                out["year"] = (name, f"giá trị: {round(100 * len(yr) / len(nn))}% là năm 1950–2035")
                continue
        if lot_codes and "lo" not in out:
            raw = [str(int(v)) if isinstance(v, float) and v == int(v) else str(v).strip() for v in nn]
            lc = [t for t in raw if _LOTCODE_RX.match(t)]
            if len(lc) >= 0.8 * len(raw) and len(set(lc)) >= 0.6 * len(lc) and any(not t.isdigit() for t in lc):
                out["lo"] = (name, f"giá trị: {round(100 * len(lc) / len(raw))}% là mã lô (27, 30c, 1a…)")
                continue
        texts = _texts(nn, name in tcvn)
        if len(texts) < 3:
            continue
        plain = [_plain(t) for t in texts]
        if "species" not in out:
            sp = sum(1 for t in plain if (_SPECIES_RX.search(t) or _SPECIES_INTL_RX.search(t)) and len(t) <= 40)
            if sp >= 0.6 * len(plain):
                out["species"] = (name, f"giá trị: {round(100 * sp / len(plain))}% là tên loài cây")
                continue
        if "landuse" not in out:
            st = sum(1 for t in texts if _STATUS_RX.match(t.strip().upper()))
            if st >= 0.7 * len(texts):
                out["landuse"] = (name, f"giá trị: {round(100 * st / len(texts))}% là mã trạng thái (TXG, RTG, DT1…)")
                continue
        if "commune" not in out:
            cm = sum(1 for t in plain if _COMMUNE_RX.match(t))
            if cm >= 0.6 * len(plain):
                pct = round(100 * cm / len(plain))
                out["commune"] = (name, f"giá trị: {pct}% là tên cấp xã (Xã, Phường, Desa, Barangay, Tambon…)")
                continue
        if "district" not in out:
            dc = sum(1 for t in plain if _DISTRICT_RX.match(t))
            if dc >= 0.6 * len(plain):
                pct = round(100 * dc / len(plain))
                out["district"] = (name, f"giá trị: {pct}% là tên cấp huyện (Huyện, Quận, Kecamatan, Amphoe…)")
                continue
        if "province" not in out:
            pv = sum(1 for t in plain if _PROVINCE_RX.match(t))
            if pv >= 0.6 * len(plain):
                pct = round(100 * pv / len(plain))
                out["province"] = (name, f"giá trị: {pct}% là tên cấp tỉnh (Tỉnh, Provinsi, Changwat…)")
                continue
        if "owner" not in out:
            ow = sum(1 for t in plain if (_OWNER_RX.match(t) or _OWNER_INTL_RX.search(t)) and len(t.split()) >= 2)
            if ow >= 0.6 * len(plain):
                out["owner"] = (name, f"giá trị: {round(100 * ow / len(plain))}% là họ tên / hộ / tổ chức")
    return out


def guess_area(layer, taken: set, budget_s: float = 0.25) -> tuple[str, str, str] | None:
    """(trường, đơn vị 'ha'|'m2', lý do) nếu một trường số khớp diện tích tính từ hình của ≥ 70% lô mẫu."""
    from qgis.core import QgsFeatureRequest

    flds = layer.fields()
    cand = [f.name() for f in flds if f.isNumeric() and f.name() not in taken]
    if not cand:
        return None
    idx = [flds.indexOf(n) for n in cand]
    calc = AR.for_layer(layer)
    req = QgsFeatureRequest().setSubsetOfAttributes(idx).setLimit(GEOM_SAMPLE)
    t0 = time.monotonic()
    rows = []
    for f in layer.getFeatures(req):
        g = f.geometry()
        if g is None or g.isEmpty():
            continue
        a = calc.m2(g)
        if a > 0:
            rows.append((a, [_num(f.attribute(i)) for i in idx]))
        if time.monotonic() - t0 > budget_s:
            break
    if len(rows) < 3:
        return None
    best = None
    for j, n in enumerate(cand):
        for unit, k in (("ha", 1e4), ("m2", 1.0)):
            ok = tot = 0
            for a, vals in rows:
                v = vals[j]
                if v is None or v <= 0:
                    continue
                tot += 1
                if abs(v * k / a - 1.0) <= 0.15:
                    ok += 1
            if tot >= 3 and ok >= 0.7 * tot and (best is None or ok / tot > best[3]):
                best = (n, unit, f"hình: khớp diện tích tính từ hình ở {round(100 * ok / tot)}% lô mẫu "
                                 f"({'m²' if unit == 'm2' else 'ha'})", ok / tot)
    return best[:3] if best else None


# ---------------------------------------------------------------- hệ tọa độ
def crs_check(layer) -> dict:
    """{'status': 'ok'|'missing'|'wrong_geographic'|'wrong_projected'|'unknown', 'note': str,
    'candidates': [(kinh tuyến trục, 'Tỉnh')]} — dữ liệu VN-2000 chưa có / sai hệ tọa độ → gợi ý kinh tuyến trục."""
    try:
        ext = layer.extent()
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_ident:crs_check", _td_e)
        return {"status": "unknown", "note": "", "candidates": []}
    if ext.isEmpty() or not (ext.isFinite() if hasattr(ext, "isFinite") else True):
        return {"status": "unknown", "note": "", "candidates": []}
    crs = layer.crs()
    cx, cy = ext.center().x(), ext.center().y()
    looks_ll = 101.0 <= cx <= 119.0 and 7.0 <= cy <= 24.5
    looks_tm = 200000.0 <= cx <= 800000.0 and 800000.0 <= cy <= 2700000.0
    earth = crs.isValid() and bool(crs.toProj())
    if not earth:
        status = "missing"
        note = "Lớp chưa có hệ tọa độ (hoặc hệ “Non-Earth”)"
    elif crs.isGeographic() and not looks_ll and looks_tm:
        status = "wrong_geographic"
        note = f"Lớp khai {crs.authid() or 'hệ địa lý'} (độ) nhưng tọa độ là mét (như VN-2000 / UTM)"
    elif not crs.isGeographic() and looks_ll:
        status = "wrong_projected"
        note = f"Lớp khai {crs.authid() or 'hệ phẳng'} (mét) nhưng tọa độ là độ (như WGS 84)"
    else:
        return {"status": "ok", "note": "", "candidates": []}
    cands, ambiguous, why = [], False, ""
    if looks_tm:
        cands, ambiguous, why = ktt_ranked(cy, cx, layer, ext)
    elif looks_ll:
        cands = [(0.0, "WGS 84 (EPSG:4326)")]
    return {"status": status, "note": note, "candidates": cands, "ambiguous": ambiguous, "why": why}


def ktt_candidates(x_north: float, y_east: float, limit: int = 4) -> list:
    """[(kinh tuyến trục, tỉnh)] — chỉ khi xác định được tỉnh (ranh tỉnh đã nạp); không thì [] (bạn chọn trong danh
    sách đủ kinh tuyến trục)."""
    out = _ktt_scored(x_north, y_east)
    good = [o for o in out if o[0] == 2]
    return [(k, p) for _s, _d, k, p in good[:limit]]


def crs_ktt(crs) -> float | None:
    """Kinh tuyến trục nếu là hệ VN-2000 / TM-3 (mã EPSG hoặc hệ tùy biến tmerc k = 0,9999, x_0 = 500 km)."""
    try:
        from ..core.geomutil import VN2000_TM3, central_meridian, is_vn2000_tm3

        if crs is None or not crs.isValid():
            return None
        aid = crs.authid().upper()
        if aid.startswith("EPSG:") and aid[5:].isdigit() and int(aid[5:]) in VN2000_TM3:
            return VN2000_TM3[int(aid[5:])]
        if is_vn2000_tm3(crs):
            return central_meridian(crs)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_ident:crs_ktt", _td_e)
    return None


def ktt_ranked(x_north: float, y_east: float, layer=None, ext=None, project=None, limit: int = 4):
    """([(kinh tuyến trục, tỉnh)], còn nhập nhằng?, lý do chọn cái đầu).

    Cùng một cặp tọa độ VN-2000 / TM-3 đặt theo kinh tuyến trục khác nhau rơi vào các tỉnh khác nhau (cách nhau hàng
    trăm km) — vd Y 453 km, X 2.334 km hợp với Quảng Ninh (107°45′) lẫn Sơn La (104°). Tọa độ không phân biệt được;
    dựa vào ngữ cảnh: vùng trùng các lớp đang mở (mạnh nhất), kinh tuyến trục của project và của các lớp đang mở.
    Không có ngữ cảnh mà nhiều tỉnh cùng hợp → nhập nhằng: thanh gợi ý để bạn chọn tỉnh, không tự gán."""
    from qgis.core import QgsProject

    good = [o for o in _ktt_scored(x_north, y_east) if o[0] == 2]
    if not good:
        return [], False, ""
    p = project or QgsProject.instance()
    lid = layer.id() if layer is not None else ""
    ctx: dict = {}
    reason: dict = {}
    k = crs_ktt(p.crs())
    if k is not None:
        ctx[k] = ctx.get(k, 0) + 3
        reason.setdefault(k, "cùng kinh tuyến trục với hệ tọa độ project")
    nlay: dict = {}
    others = []
    for ol in list(p.mapLayers().values())[:200]:
        try:
            if ol.id() == lid or not ol.isSpatial() or not ol.crs().isValid():
                continue
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.layer_ident:ktt_ranked", _td_e)
            continue
        others.append(ol)
        k = crs_ktt(ol.crs())
        if k is not None and nlay.get(k, 0) < 3:
            nlay[k] = nlay.get(k, 0) + 1
            ctx[k] = ctx.get(k, 0) + 1
            reason.setdefault(k, f"cùng kinh tuyến trục với lớp “{ol.name()}” đang mở")
    if ext is not None and others and len(good) > 1:
        for _s, _d, k, _p in good:
            hit = _overlap_layer(ext, k, others)
            if hit is not None:
                ctx[k] = ctx.get(k, 0) + 4
                reason[k] = f"trùng vùng với lớp “{hit}” đang mở"
    good.sort(key=lambda o: (-ctx.get(o[2], 0), o[1]))
    out = [(k, pv) for _s, _d, k, pv in good[:limit]]
    top = ctx.get(good[0][2], 0)
    second = ctx.get(good[1][2], 0) if len(good) > 1 else -1
    ambiguous = len(good) > 1 and top <= second
    return out, ambiguous, ("" if ambiguous else reason.get(good[0][2], "chỉ một tỉnh hợp với tọa độ"))


def _overlap_layer(ext, ktt: float, others: list) -> str | None:
    """Tên lớp đang mở có vùng trùng với lớp (đặt theo kinh tuyến trục ktt), hoặc None. Bỏ lớp phủ cả nước / thế giới
    (nền ảnh, ranh tỉnh) vì không phân biệt được."""
    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsProject, QgsRectangle

    from . import coords as CO

    try:
        pts = [CO.vn2000_to_wgs(y, x, ktt) for x, y in ((ext.xMinimum(), ext.yMinimum()), (ext.xMaximum(),
               ext.yMinimum()), (ext.xMaximum(), ext.yMaximum()), (ext.xMinimum(), ext.yMaximum()))]
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_ident:_overlap_layer", _td_e)
        return None
    lats, lons = [a for a, _b in pts], [b for _a, b in pts]
    box = QgsRectangle(min(lons), min(lats), max(lons), max(lats))
    if box.width() == 0 or box.height() == 0:
        box.grow(1e-4)
    wgs = QgsCoordinateReferenceSystem("EPSG:4326")
    ctx = QgsProject.instance().transformContext()
    for ol in others[:50]:
        try:
            e = ol.extent()
            if e.isEmpty():
                continue
            if ol.crs() != wgs:
                e = QgsCoordinateTransform(ol.crs(), wgs, ctx).transformBoundingBox(e)
            if e.width() > 3.0 or e.height() > 3.0:
                continue
            if e.intersects(box):
                return ol.name()
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.layer_ident:_overlap_layer", _td_e)
            continue
    return None


def _ktt_scored(x_north: float, y_east: float) -> list:
    """Thử từng kinh tuyến trục trong bảng cho điểm VN-2000 (X Bắc, Y Đông): điểm rơi vào tỉnh dùng đúng kinh tuyến đó
    → điểm 2; rơi vào tỉnh khác → 1; chưa nạp ranh tỉnh → 0."""
    from . import coords as CO
    from .qa_ref import VN_BBOX, ktt_for

    out = []
    for ktt, provs in CO.all_ktt():
        try:
            lat, lon = CO.vn2000_to_wgs(x_north, y_east, ktt)
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.layer_ident:_ktt_scored", _td_e)
            continue
        if not (VN_BBOX[0] <= lon <= VN_BBOX[2] and VN_BBOX[1] <= lat <= VN_BBOX[3]):
            continue
        _xa, prov = CO.province_at(lon, lat)
        if prov and any(abs(k - ktt) < 1e-9 for k in ktt_for(prov)):
            out.append((2, abs(lon - ktt), ktt, prov))
        else:
            out.append((1 if prov else 0, abs(lon - ktt), ktt, provs if not prov else f"{prov}? ({provs})"))
    out.sort(key=lambda t: (-t[0], t[1]))
    return out


# ---------------------------------------------------------------- nhận diện
def identify(layer, use_values: bool = True, use_geometry: bool = True, force: bool = False) -> Identity:
    """Nhận diện một lớp vector (kết quả giữ theo lớp; tính lại khi lớp đổi)."""
    t0 = time.monotonic()
    names = layer.fields().names()
    fp = FP.fingerprint(names)
    ov = override(fp)
    try:
        crs_key = layer.crs().authid() or layer.crs().toWkt()[:80]
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_ident:identify", _td_e)
        crs_key = ""
    stamp = (fp, int(layer.featureCount()), crs_key, json.dumps(ov, sort_keys=True), use_values, use_geometry)
    hit = _CACHE.get(layer.id())
    if hit and hit[0] == stamp and not force:
        return hit[1]
    gk = FP.layer_geom_kind(layer)
    t, conf, _r, why = FP.detect_type(names, gk, layer.featureCount())
    roles, how = FP.roles_full(names)
    idn = Identity(layer_id=layer.id(), fingerprint=fp, type=t, type_name=FP.TYPES.get(t, t), confidence=conf,
                   schema=FP.schema_of(names) if gk == "polygon" else "", geom=gk, n=int(layer.featureCount()),
                   roles=dict(roles), how=dict(how), why=list(why))
    samples = {}
    try:
        cand = [f.name() for f in layer.fields() if not f.typeName().lower().startswith(("date", "bool", "time"))]
        samples = FP.layer_samples(layer, cand[:80], SAMPLE)
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.layer_ident:identify", _td_e)
    for n, vals in samples.items():
        if any(isinstance(v, str) for v in vals):
            try:
                if V.detect(vals).is_tcvn3:
                    idn.tcvn.add(n)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.layer_ident:identify", _td_e)
    idn.personal = FP.personal_fields(names, samples)
    taken = set(idn.roles.values()) | set(idn.personal)
    if use_values and samples:
        lot_codes = gk == "polygon" and not any(k in idn.roles for k in ("lo", "lot_name", "seq"))
        for role, (fname, reason) in guess_by_values(samples, taken, idn.tcvn, lot_codes).items():
            if role not in idn.roles:
                idn.roles[role] = fname
                idn.how[role] = reason
                taken.add(fname)
                if role == "owner":  # cột họ tên nhận theo giá trị cũng là dữ liệu cá nhân
                    idn.personal.setdefault(fname, "ten")
    if use_geometry and gk == "polygon":
        try:
            area_doc = idn.roles.get("area")
            g = guess_area(layer, taken - ({area_doc} if area_doc else set()))
            if g is not None:
                fname, unit, reason = g
                if not area_doc:
                    idn.roles["area"] = fname
                    idn.how["area"] = reason
                if idn.roles.get("area") == fname:
                    idn.area_unit = unit
        except Exception as _td_e:  # noqa: BLE001
            _log_note("core.layer_ident:identify", _td_e)
    # tên trường không nói gì nhưng giá trị cho thấy lô rừng (năm trồng, loài, chủ, trạng thái, mã lô)
    if gk == "polygon" and idn.type in ("khac", "hanh_chinh") and idn.confidence < 0.8:
        r = idn.roles
        sig = ("year" in r) + ("species" in r) + 0.5 * ("owner" in r) + 0.5 * ("landuse" in r) + 0.5 * ("lo" in r)
        if sig >= 1.5 and not ("sheet" in r and "parcel" in r):
            idn.type, idn.type_name, idn.confidence = "lo_rung", FP.TYPES["lo_rung"], min(0.85, 0.45 + sig / 5)
            idn.why = ["nhận theo giá trị: " + ", ".join(
                FP.ROLE_NAMES.get(k, k).lower() for k in ("lo", "species", "year", "owner", "landuse") if k in r)]
    if idn.roles.get("area") and not idn.area_unit:
        k = FP.norm(idn.roles["area"])
        idn.area_unit = "m2" if re.search(r"m2$|m$|met", k) else "ha"
    # phần bạn sửa thắng tự nhận
    if ov:
        if ov.get("type") in FP.TYPES:
            idn.type = ov["type"]
            idn.type_name = FP.TYPES[idn.type]
            idn.confidence = 1.0
        for role, fname in (ov.get("roles") or {}).items():
            if fname and fname in names:
                for r2 in [k for k, v in idn.roles.items() if v == fname and k != role]:
                    idn.roles.pop(r2, None)
                idn.roles[role] = fname
                idn.how[role] = "bạn chọn"
            elif fname == "":
                idn.roles.pop(role, None)
                idn.how[role] = "bạn chọn: không có"
        idn.overridden = True
        if idn.roles.get("area"):
            k = FP.norm(idn.roles["area"])
            idn.area_unit = "m2" if re.search(r"m2$|m$|met", k) else idn.area_unit or "ha"
    if gk != "none":
        idn.crs = crs_check(layer)
    idn.ms = int((time.monotonic() - t0) * 1000)
    _CACHE[layer.id()] = (stamp, idn)
    return idn


def role_values(layer, role: str, idn: Identity | None = None, n: int = 3) -> list:
    """Vài giá trị mẫu (đã đổi TCVN3 → Unicode) của trường mang vai trò — để hộp Nhận diện hiện cho bạn xem."""
    idn = idn or identify(layer)
    f = idn.roles.get(role)
    return field_values(layer, f, f in idn.tcvn, n) if f else []


def field_values(layer, fname: str, tcvn: bool = False, n: int = 3) -> list:
    from qgis.core import QgsFeatureRequest

    i = layer.fields().indexOf(fname)
    if i < 0:
        return []
    out = []
    req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes([i]).setLimit(200)
    for f in layer.getFeatures(req):
        v = f.attribute(i)
        if v is None or str(v).strip() in ("", "NULL"):
            continue
        if isinstance(v, float) and not isinstance(v, bool):  # số kiểu Việt Nam: 7,89
            t = (f"{v:.4f}".rstrip("0").rstrip(".") if v == v else "").replace(".", ",")
        else:
            t = str(v)
        if tcvn:
            try:
                t = V.to_unicode(t)
            except Exception as _td_e:  # noqa: BLE001
                _log_note("core.layer_ident:field_values", _td_e)
        if t not in out:
            out.append(t)
        if len(out) >= n:
            break
    return out
