"""Gợi ý khi gõ cho ô Tìm trên thanh nhanh (như ô tìm của Google Maps).

- Chỉ mục chữ của từng lớp vector đọc dần từng phần (mỗi lượt vài chục mili giây — QGIS không đứng), không đọc hình.
- Tìm bằng chuỗi gộp của cả lớp (str.find chạy ở tốc độ C) nên vẫn nhanh với hàng trăm nghìn lô.
- Xếp hạng: trùng hẳn > bắt đầu bằng > đầu một từ > chứa; trường mã lô, tên lô, số thửa, chủ, tên… đứng trước; chữ
  ngắn sát với chữ gõ đứng trước. Nhiều từ: tìm cả cụm, rồi tìm đủ các từ trên cùng một đối tượng (“nguyen 12”).
- Bỏ dấu, không phân biệt hoa thường; cột TCVN3 / VNI đọc qua hàm giải mã truyền vào.
- Không đưa số giấy tờ, năm sinh vào gợi ý; lịch sử tìm không lưu chuỗi giống số giấy tờ / số điện thoại.
Không ghi gì vào lớp."""
from __future__ import annotations

import bisect
import re
import time
from array import array
from dataclasses import dataclass, field

from . import fingerprint as FP
from .find_all import norm as _norm
from .find_all import text_of

SEP = "\n"
CHUNK = 4000              # số mục chữ mỗi khối chuỗi gộp (cắt giữa hai đối tượng)
MAX_FEATS = 600000        # mỗi lớp: quá số đối tượng này thì chỉ lập chỉ mục phần đầu (báo “lớp lớn”)
MAX_LEN = 160             # chữ dài hơn (ghi chú…) chỉ lấy phần đầu
HIT_CAP = 4000            # số chỗ khớp tối đa đọc trong một lớp cho một lần gõ
# vai trò trường (core.fingerprint) → điểm cộng: trường “tên gọi” của đối tượng đứng trước
KEY_BONUS = {"lot_name": 18, "lo": 16, "name": 15, "parcel": 14, "plot": 14, "owner": 12, "member": 12,
             "owner_code": 10, "place": 8, "old_lot": 8, "seq": 6, "sheet": 6, "tk": 6, "k": 6, "village": 5,
             "commune": 5, "district": 4, "province": 3, "species": 4, "landuse": 3, "status": 2}
INT_ROLES = ("lo", "seq", "parcel", "sheet", "tk", "k", "plot", "old_lot", "member", "owner_code", "lot_name")
SKIP_ROLES = ("idno", "birth")       # số giấy tờ, năm sinh: không đưa vào gợi ý (vẫn tìm được ở khung Tìm đầy đủ)
# trường cá nhân nhận theo tên (core.fingerprint.personal_fields) không đưa vào gợi ý: số giấy tờ, điện thoại, email,
# ngày / nơi cấp, năm sinh (họ tên chủ, địa chỉ vẫn tìm được — đó là cách tìm lô thường dùng)
SKIP_PERSONAL = ("cccd", "sdt", "email", "ngaycap", "namsinh")
# bối cảnh hiện ở dòng phụ của một gợi ý: (vai trò, nhãn)
CONTEXT = (("tk", "TK"), ("k", "K"), ("lo", "Lô"), ("lot_name", ""), ("sheet", "Tờ"), ("parcel", "Thửa"),
           ("owner", ""), ("name", ""), ("village", ""), ("commune", ""))
_WORD = " _-./,;:()#[]|+"
_ID_LIKE = re.compile(r"^\s*(?:\d[\s.]*){9}(?:(?:\d[\s.]*){3})?\s*$|^\s*\+?\d[\d\s.\-()]{8,22}\s*$")
HIST_MAX = 12


def fold(s) -> str:
    """Chữ để so: bỏ dấu, đ → d, chữ thường, gộp khoảng trắng."""
    return _norm(s, True).replace(SEP, " ")


def id_like(q: str) -> bool:
    """Chuỗi giống số giấy tờ (9 / 12 chữ số; 13, 16 chữ số của nước khác) hay số điện thoại — không ghi vào lịch sử."""
    return bool(_ID_LIKE.match(q or ""))


def hist_add(items: list, q: str, limit: int = HIST_MAX) -> list:
    """Thêm q lên đầu lịch sử (bỏ trùng, không lưu chuỗi giống số giấy tờ / điện thoại)."""
    q = " ".join(str(q or "").split())
    if not q or id_like(q):
        return list(items or [])
    out = [q] + [x for x in (items or []) if isinstance(x, str) and fold(x) != fold(q)]
    return out[:limit]


@dataclass
class Hit:
    layer_id: str
    layer_name: str
    fid: int
    field: str
    folded: str                # chữ (đã bỏ dấu) của ô khớp
    score: float
    pos: int = 0               # vị trí khớp trong chữ đã bỏ dấu
    geom: int = -1             # 0 điểm, 1 đường, 2 vùng
    order: int = 0             # thứ tự lớp (lớp trên cùng của bảng Lớp trước)
    words: list = field(default_factory=list)


def _kind(fd) -> str:
    try:
        from ..compat import T_DBL, T_INT, T_LL, T_STR, T_UINT, T_ULL
    except ImportError:          # chạy ngoài gói (kiểm thử)
        return "text"
    t = fd.type()
    if t == T_STR:
        return "text"
    if t in (T_INT, T_UINT, T_LL, T_ULL):
        return "int"
    if t == T_DBL:
        return "float"
    return "other"


class _Chunk:
    __slots__ = ("blob", "offs", "feat", "col")

    def __init__(self, blob: str, offs: array, feat: array, col: array):
        self.blob, self.offs, self.feat, self.col = blob, offs, feat, col

    def text(self, k: int) -> str:
        end = self.offs[k + 1] - 1 if k + 1 < len(self.offs) else len(self.blob)
        return self.blob[self.offs[k]:end]


def pick_fields(fields) -> tuple:
    """(tên trường, chỉ số, điểm cộng, {vai trò: cột}) đưa vào chỉ mục gợi ý."""
    names_all = fields.names()
    roles, _how = FP.roles_full(names_all)
    personal = FP.personal_fields(names_all)
    by_field = {f: r for r, f in roles.items()}
    names, idx, bonus = [], [], []
    for i in range(fields.count()):
        fd = fields.at(i)
        n = fd.name()
        r = by_field.get(n)
        if r in SKIP_ROLES or personal.get(n) in SKIP_PERSONAL:
            continue
        k = _kind(fd)
        if k == "text" or (k == "int" and r in INT_ROLES):
            names.append(n)
            idx.append(i)
            bonus.append(KEY_BONUS.get(r, 0))
    role_col = {by_field[n]: j for j, n in enumerate(names) if n in by_field}
    return names, idx, bonus, role_col


class LayerIndex:
    """Chỉ mục chữ của một lớp, đọc dần bằng step()."""

    def __init__(self, layer, decode=None, order: int = 0):
        from qgis.core import QgsFeatureRequest

        self.layer = layer
        self.layer_id = layer.id()
        self.layer_name = layer.name()
        try:
            self.geom = int(layer.geometryType()) if layer.isSpatial() else -1
        except (TypeError, ValueError):
            gt = layer.geometryType()
            self.geom = int(getattr(gt, "value", -1)) if layer.isSpatial() else -1
        self.order = order
        self.names, self.idx, self.bonus, self.role_col = pick_fields(layer.fields())
        self.decode = decode
        self.chunks: list = []
        self.fids = array("q")
        self.done = not self.idx
        self.partial = False
        self.total = max(0, int(layer.featureCount())) if self.idx else 0
        self._it = None
        self._buf: list = []
        self._offs = array("l")
        self._feat = array("l")
        self._col = array("b") if len(self.idx) < 127 else array("h")
        self._len = 0
        req = QgsFeatureRequest()
        try:
            req.setFlags(QgsFeatureRequest.Flag.NoGeometry)
        except AttributeError:
            req.setFlags(QgsFeatureRequest.NoGeometry)
        req.setSubsetOfAttributes(self.idx)
        self._req = req

    @property
    def read(self) -> int:
        return len(self.fids)

    def progress(self) -> float:
        if self.done:
            return 1.0
        return min(0.99, self.read / self.total) if self.total else 0.0

    def _flush(self) -> None:
        if self._buf:
            self.chunks.append(_Chunk(SEP.join(self._buf), self._offs, self._feat, self._col))
        self._buf = []
        self._offs = array("l")
        self._feat = array("l")
        self._col = array(self._col.typecode)
        self._len = 0

    def step(self, budget: float = 0.03) -> bool:
        """Đọc tiếp tối đa `budget` giây. True khi đã đọc xong lớp."""
        if self.done:
            return True
        try:
            if self._it is None:
                self._it = self.layer.getFeatures(self._req)
            t0 = time.perf_counter()
            n = 0
            for f in self._it:
                ordn = len(self.fids)
                self.fids.append(f.id())
                a = f.attributes()
                for j, i in enumerate(self.idx):
                    v = a[i] if i < len(a) else None
                    t = text_of(v)
                    if not t:
                        continue
                    if self.decode is not None and isinstance(v, str):
                        try:
                            t = self.decode(self.names[j], v)
                        except Exception:  # noqa: BLE001 — giải mã hỏng: dùng chữ gốc
                            t = v
                    ft = fold(t[:MAX_LEN])
                    if not ft:
                        continue
                    self._offs.append(self._len)
                    self._buf.append(ft)
                    self._len += len(ft) + 1
                    self._feat.append(ordn)
                    self._col.append(j)
                if len(self._buf) >= CHUNK:
                    self._flush()
                n += 1
                if len(self.fids) >= MAX_FEATS:
                    self.partial = True
                    break
                if (n & 63) == 0 and time.perf_counter() - t0 > budget:
                    return False
        except RuntimeError:             # lớp đã bị xóa
            self._it = None
            self.done = True
            return True
        self._flush()
        self._it = None
        self.done = True
        return True

    # ------------------------------------------------------------------------------------------------ tìm
    def _occurrences(self, q: str, cap: int):
        """(khối, mục, vị trí) của mỗi mục chứa q (một lần mỗi mục)."""
        found = 0
        for c in self.chunks:
            blob, offs = c.blob, c.offs
            pos = blob.find(q)
            while pos >= 0:
                k = bisect.bisect_right(offs, pos) - 1
                yield c, k, pos - offs[k]
                found += 1
                if found >= cap:
                    return
                nxt = offs[k + 1] if k + 1 < len(offs) else len(blob)
                pos = blob.find(q, nxt)

    def feature_texts(self, c: _Chunk, k: int) -> list:
        """Mọi chữ (đã bỏ dấu) của đối tượng chứa mục k (các mục của một đối tượng nằm liền nhau trong một khối)."""
        ordn = c.feat[k]
        a = k
        while a > 0 and c.feat[a - 1] == ordn:
            a -= 1
        b = k
        while b + 1 < len(c.feat) and c.feat[b + 1] == ordn:
            b += 1
        return [c.text(i) for i in range(a, b + 1)]

    def search(self, q: str, cap: int = HIT_CAP) -> list:
        """[Hit] tốt nhất của mỗi đối tượng khớp q (đã bỏ dấu)."""
        q = fold(q)
        if not q or not self.chunks:
            return []
        best: dict = {}
        for c, k, p in self._occurrences(q, cap):
            t = c.text(k)
            sc = _score(t, q, p) + self.bonus[c.col[k]]
            ordn = c.feat[k]
            old = best.get(ordn)
            if old is None or sc > old[0]:
                best[ordn] = (sc, c.col[k], t, p)
        words = q.split()
        if len(words) > 1 and len(best) < 50:
            key = max(words, key=len)
            rest = [w for w in words if w != key]
            for c, k, p in self._occurrences(key, cap):
                ordn = c.feat[k]
                if ordn in best:
                    continue
                texts = self.feature_texts(c, k)
                blob = " | ".join(texts)
                if all(w in blob for w in rest):
                    t = c.text(k)
                    best[ordn] = (_score(t, key, p) * 0.6 + self.bonus[c.col[k]], c.col[k], t, p)
        out = []
        for ordn, (sc, col, t, p) in best.items():
            out.append(Hit(self.layer_id, self.layer_name, int(self.fids[ordn]), self.names[col], t, sc, p, self.geom,
                           self.order, words))
        return out


def _score(t: str, q: str, p: int) -> float:
    """Điểm của một ô chữ t (đã bỏ dấu) chứa q ở vị trí p."""
    if t == q:
        s = 100.0
    elif p == 0:
        s = 80.0
    else:
        s = 40.0
        if t[p - 1] in _WORD:
            s = 62.0
        else:
            m = re.search(r"(?:^|[" + re.escape(_WORD) + r"])" + re.escape(q), t)
            if m is not None:
                s = 62.0
    s += max(0.0, 12.0 - (len(t) - len(q)) / 2.0)
    return s


class Suggester:
    """Quản lý chỉ mục của nhiều lớp: sync() theo danh sách lớp, step() đọc dần, search() lấy gợi ý."""

    def __init__(self):
        self.index: dict = {}

    def sync(self, layers: list, decoder=None) -> list:
        """Giữ chỉ mục của các lớp trong danh sách (tạo mới khi thiếu). decoder(layer, names) → hàm giải mã / None."""
        out = []
        for order, lyr in enumerate(layers):
            try:
                lid = lyr.id()
            except RuntimeError:
                continue
            li = self.index.get(lid)
            if li is None:
                dec = None
                if decoder is not None:
                    try:
                        names, _i, _b, _r = pick_fields(lyr.fields())
                        dec = decoder(lyr, names) if names else None
                    except Exception:  # noqa: BLE001 — không giải mã được: đọc chữ gốc
                        dec = None
                li = LayerIndex(lyr, dec, order)
                self.index[lid] = li
            li.order = order
            out.append(li)
        return out

    def drop(self, lid: str) -> None:
        self.index.pop(lid, None)

    def clear(self) -> None:
        self.index.clear()

    def building(self, lis: list) -> bool:
        return any(not li.done for li in lis)

    def step(self, lis: list, budget: float = 0.03) -> bool:
        """Đọc tiếp các lớp chưa xong trong tổng `budget` giây. True khi mọi lớp đã xong."""
        t0 = time.perf_counter()
        for li in lis:
            if li.done:
                continue
            left = budget - (time.perf_counter() - t0)
            if left <= 0:
                return False
            if not li.step(left):
                return False
        return all(li.done for li in lis)

    @staticmethod
    def progress(lis: list) -> tuple:
        """(tên lớp đang đọc, phần trăm) hoặc ("", 100)."""
        for li in lis:
            if not li.done:
                return li.layer_name, int(li.progress() * 100)
        return "", 100

    @staticmethod
    def search(lis: list, query: str, limit: int = 8, per_layer: int = 0) -> list:
        """[Hit] xếp hạng trên các lớp. per_layer > 0: tối đa ngần ấy gợi ý mỗi lớp (để thấy nhiều lớp)."""
        q = fold(query)
        if not q:
            return []
        hits = []
        for li in lis:
            hs = li.search(q)
            hs.sort(key=lambda h: (-h.score, len(h.folded), h.folded))
            if per_layer > 0:
                hs = hs[:per_layer]
            hits.extend(hs)
        hits.sort(key=lambda h: (-h.score, h.order, len(h.folded), h.folded))
        return hits[:limit]


def context(fields_roles: dict, attrs: dict, skip_field: str = "") -> list:
    """[(nhãn, giá trị)] cho dòng phụ: TK · K · Lô · Tờ · Thửa · chủ · xã — bỏ trường vừa khớp."""
    out = []
    for role, label in CONTEXT:
        f = fields_roles.get(role)
        if not f or f == skip_field:
            continue
        v = text_of(attrs.get(f))
        if v:
            out.append((label, v))
        if len(out) >= 4:
            break
    return out


def _fold_map(raw: str) -> tuple:
    """(chữ đã bỏ dấu từng ký tự, vị trí ký tự gốc của mỗi ký tự) — để tô đậm đúng chỗ trên chữ có dấu."""
    import unicodedata

    chars, where = [], []
    for i, ch in enumerate(raw):
        base = "".join(c for c in unicodedata.normalize("NFD", ch) if unicodedata.category(c) != "Mn")
        for b in base.replace("đ", "d").replace("Đ", "D").lower():
            chars.append(b)
            where.append(i)
    return "".join(chars), where


def spans(raw: str, q: str) -> list:
    """[(đầu, độ dài)] trên chữ hiện `raw` của các từ đã gõ (so khi đã bỏ dấu, không phân biệt hoa thường)."""
    fr, where = _fold_map(raw or "")
    out: list = []
    used = [False] * len(raw or "")
    for w in sorted({w for w in fold(q).split() if w}, key=len, reverse=True):
        p = fr.find(w)
        while p >= 0:
            a, b = where[p], where[p + len(w) - 1] + 1
            if not any(used[a:b]):
                out.append((a, b - a))
                for i in range(a, b):
                    used[i] = True
            p = fr.find(w, p + len(w))
    return sorted(out)
