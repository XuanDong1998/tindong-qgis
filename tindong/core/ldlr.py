"""Loại đất loại rừng (TT 33/2018/TT-BNNPTNT, Sổ tay kiểm kê rừng): nhận nhóm của một giá trị — rừng tự nhiên, rừng
trồng, đất chưa có rừng, ngoài lâm nghiệp — để biết lô có năm trồng hay không (kiểm tra lớp: không báo “thiếu năm trồng”
cho rừng tự nhiên, đất trống, mặt nước…). Nhận theo mã (TXG, RTG, DT1, DTR…; data/ldlr_codes.json) hoặc theo chữ (“rừng
tự nhiên”, “rừng trồng”, “đất trống”…, có dấu; “natural”, “plantation”…). Không chắc → None (giữ cách kiểm cũ)."""
from __future__ import annotations

import json
import os
import re
import unicodedata

_CODES: dict = {}
PLANTED_CCR = {"DTR", "DTRM"}          # đất đã trồng rừng, chưa thành rừng: có năm trồng
GROUPS = {"TN": "Rừng tự nhiên", "RT": "Rừng trồng", "CCR": "Đất lâm nghiệp chưa có rừng",
          "KHAC": "Ngoài lâm nghiệp, không có rừng"}


def codes() -> dict:
    if not _CODES:
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "ldlr_codes.json")
        try:
            with open(p, encoding="utf-8") as fh:
                _CODES.update(json.load(fh).get("ma", {}))
        except (OSError, ValueError):
            pass
    return _CODES


def code_key(value) -> str:
    return re.sub(r"[\s.\-_/]", "", str(value or "")).upper()


def group(value) -> str | None:
    """'TN' | 'RT' | 'CCR' | 'KHAC' theo mã loại đất loại rừng; None nếu không phải mã có trong bảng."""
    d = codes().get(code_key(value))
    return d.get("nhom") if d else None


def is_code(value) -> bool:
    return code_key(value) in codes()


def planted(value, role: str = "") -> bool | None:
    """Lô có năm trồng không, theo một giá trị thuộc tính: True (rừng trồng / đất đã trồng), False (tự nhiên, đất trống,
    mặt nước, đất khác), None (không rõ). role="origin": mã nguồn gốc rừng 1 tự nhiên / 2 trồng / 3 chưa có rừng;
    role="plant_origin": có giá trị là rừng trồng."""
    if value is None:
        return None
    s = str(value).strip()
    if not s or s.upper() == "NULL":
        return None
    if role == "origin" and re.fullmatch(r"[123](?:\.0+)?", s):
        return s.startswith("2")
    if role == "plant_origin":
        return True if re.fullmatch(r"[123](?:\.0+)?", s) else None
    key = code_key(s)
    d = codes().get(key)
    if d is not None:
        return d.get("nhom") == "RT" or key in PLANTED_CCR
    low = unicodedata.normalize("NFC", s).lower()
    if "tự nhiên" in low or "natural" in low:
        return False
    if "trồng" in low or "plantation" in low or "planted" in low:
        return True
    if any(w in low for w in ("đất trống", "chưa có rừng", "mặt nước", "bãi cát", "đất khác", "bare land", "water")):
        return False
    return None
