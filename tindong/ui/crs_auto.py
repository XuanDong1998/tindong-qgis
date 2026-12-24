"""Tự nhận hệ tọa độ VN-2000 khi mở lớp: dùng hệ có sẵn của QGIS (mã EPSG) thay hệ tùy biến của tệp — bạn
không phải gán tay “VN-2000 / TM-3 zone …” nữa. Bảng các trường hợp: core/crs_vn.py.

- Chỉ lớp bạn vừa thêm (kéo thả, Add Layer, mở tệp…): KHÔNG đụng lớp nạp lại khi mở project (QgsProject.loadingLayer →
  readProject), lớp do plugin tạo, lớp đã có mã EPSG. Lớp trong project cũ: lệnh “Dùng hệ VN-2000 có sẵn của QGIS cho các
  lớp đang mở…” (hỏi trước khi đổi).
- Chỉ đổi trong QGIS (setCrs), không ghi vào tệp; hệ gốc cất ở thuộc tính lớp → “Hoàn lại” (trên thanh thông báo, chuột
  phải lớp ▸ Forest and Parcel Toolkit) trả đúng hệ cũ và không tự đổi lớp đó nữa.
- Một thanh thông báo cho mỗi lần thêm lớp (gộp nhiều lớp), nói rõ lớp nào, hệ nào, vị trí dời bao nhiêu mét.
- Cài đặt ▸ Tọa độ · Ảnh thực địa · Bắt điểm · Đối tượng đang chọn:
  bật / tắt; có coi tệp TM-3 khai datum WGS 84 (MapInfo datum 104) là VN-2000 không; có
  tự gán cho lớp chưa có hệ tọa độ khi xác định chắc chắn được tỉnh không; có hiện thông báo không."""
from __future__ import annotations

from qgis.core import Qgis, QgsCoordinateReferenceSystem, QgsMapLayer, QgsProject, QgsRasterLayer, QgsVectorLayer
from qgis.PyQt.QtCore import QObject
from qgis.PyQt.QtWidgets import QMessageBox

from .. import settings as S
from ..core import crs_vn as CV
from ..core import layer_ident as LI
from ..core import safe as K
from ..core.log import note as _log_note
from ..i18n.qtx import QMessageBox as _td_QMessageBox, QPushButton as _td_QPushButton
from ..i18n.qtx import tbar as _tdbar

APP = "Forest and Parcel Toolkit"
P_OLD = "tindong/crs_goc"       # WKT hệ gốc của tệp ("" = tệp chưa có hệ)
P_NEW = "tindong/crs_470"       # mã hệ plugin đã gán
P_KEEP = "tindong/crs_giu"      # bạn đã Hoàn lại: không tự đổi lớp này nữa


def _log(text: str, warn: bool = False) -> None:
    try:
        from qgis.core import QgsMessageLog

        QgsMessageLog.logMessage(text, APP, Qgis.MessageLevel.Warning if warn else Qgis.MessageLevel.Info)
    except Exception as e:  # noqa: BLE001
        _log_note("ui.crs_auto:_log", e)


def _plugin_made(lyr) -> bool:
    try:
        from .labels_dialog import made_by_plugin

        if made_by_plugin(lyr):
            return True
    except Exception as e:  # noqa: BLE001
        _log_note("ui.crs_auto:_plugin_made", e)
    try:
        return isinstance(lyr, QgsVectorLayer) and lyr.providerType() == "memory"
    except RuntimeError:
        return True


def candidate(lyr, auto: bool = True, ignore_keep: bool = False):
    """Phương án đổi hệ cho một lớp (CV.Fix) hoặc None. Lớp bạn đã Hoàn lại (P_KEEP) thì bỏ qua, trừ ignore_keep
    (chuột phải lớp: bạn tự chọn lại)."""
    if not isinstance(lyr, (QgsVectorLayer, QgsRasterLayer)) or not lyr.isValid():
        return None
    if auto and _plugin_made(lyr):
        return None
    if not ignore_keep and str(lyr.customProperty(P_KEEP, "") or "") == "1":
        return None
    try:
        if isinstance(lyr, QgsVectorLayer) and not lyr.isSpatial():
            return None
    except RuntimeError:
        return None
    crs = lyr.crs()
    fx = CV.fix_for(crs, allow_wgs=bool(S.opt("crs_auto_wgs")))
    if fx is None and (not crs.isValid() or not crs.toProj()) and S.opt("crs_auto_missing"):
        fx = CV.missing_fix(lyr)
    return fx


def apply_fix(lyr, fx) -> dict:
    """Đổi hệ của lớp theo fx (chỉ trong QGIS), cất hệ gốc; trả mô tả cho thanh thông báo."""
    old = lyr.crs()
    shift = None
    try:
        ext = lyr.extent()
        if old.isValid() and old.toProj() and not ext.isEmpty():
            shift = CV.shift_at(old, fx.crs, ext.center().x(), ext.center().y())
    except Exception as e:  # noqa: BLE001
        _log_note("ui.crs_auto:apply_fix/shift", e)
    lyr.setCustomProperty(P_OLD, old.toWkt() if old.isValid() else "")
    lyr.setCustomProperty(P_NEW, fx.crs.authid())
    lyr.setCrs(fx.crs)
    try:
        proj = QgsProject.instance()
        if old.isValid() and proj.crs() == old:          # project lấy hệ của lớp đầu tiên: đổi theo
            proj.setCrs(fx.crs)
    except Exception as e:  # noqa: BLE001
        _log_note("ui.crs_auto:apply_fix/project", e)
    LI.invalidate(lyr.id())
    try:
        lyr.triggerRepaint()
    except RuntimeError:
        pass
    info = {"id": lyr.id(), "name": lyr.name(), "old": CV.describe(old), "new": fx.crs.authid(),
            "desc": fx.crs.description(), "reason": fx.reason, "note": fx.note, "shift": shift}
    _log(f"Hệ tọa độ “{lyr.name()}”: {info['old']} → {info['new']} {info['desc']} — {fx.note}"
         + (f"; vị trí dời ≈ {_m(shift)} m" if shift is not None and shift >= 0.05 else ""))
    return info


def restore(layer_ids: list, iface=None) -> int:
    """Trả hệ gốc của tệp cho các lớp plugin đã đổi; lớp đó không bị tự đổi nữa."""
    n = 0
    proj = QgsProject.instance()
    for lid in layer_ids:
        lyr = proj.mapLayer(lid)
        if not isinstance(lyr, QgsMapLayer):
            continue
        wkt = lyr.customProperty(P_OLD, None)
        if wkt is None:
            continue
        cur = lyr.crs()
        crs = QgsCoordinateReferenceSystem.fromWkt(str(wkt)) if str(wkt) else QgsCoordinateReferenceSystem()
        lyr.setCrs(crs)
        lyr.removeCustomProperty(P_OLD)
        lyr.removeCustomProperty(P_NEW)
        lyr.setCustomProperty(P_KEEP, "1")
        try:
            if crs.isValid() and proj.crs() == cur and len(proj.mapLayers()) == 1:
                proj.setCrs(crs)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.crs_auto:restore/project", e)
        LI.invalidate(lyr.id())
        lyr.triggerRepaint()
        n += 1
        _log(f"Hệ tọa độ “{lyr.name()}”: trả hệ gốc của tệp ({CV.describe(crs)})")
    if iface is not None:
        try:
            iface.mapCanvas().refresh()
        except Exception as e:  # noqa: BLE001
            _log_note("ui.crs_auto:restore/refresh", e)
    return n


def _m(v: float) -> str:
    """Độ dời (m) kiểu Việt Nam: 225 m · 0,6 m."""
    return f"{v:.0f}" if v >= 10 else f"{v:.1f}".replace(".", ",")


SHORT = {"tm3_wgs": "tệp khai datum WGS 84", "tm3_qd05": "tệp khai VN-2000 tùy biến, vị trí không đổi",
         "tm3_sign": "tệp ghi 7 tham số ngược dấu xoay", "geo_vn": "tệp khai VN-2000 tùy biến",
         "utm_vn": "tệp khai VN-2000 tùy biến", "utm_wgs": "tệp khai UTM tùy biến, vị trí không đổi",
         "missing": "tệp chưa có hệ tọa độ, kinh tuyến trục theo vị trí"}


def crs_label(authid: str, desc: str = "") -> str:
    """'EPSG:9209 (VN-2000 / TM-3 105°30′)' — tên hệ VN-2000 / TM-3 viết theo kiểu kinh tuyến trục quen dùng."""
    try:
        from ..core.coords import fmt_ktt
        from ..core.geomutil import VN2000_TM3

        code = int(authid.split(":")[1]) if authid.upper().startswith("EPSG:") else None
        if code in VN2000_TM3:
            return f"{authid} (VN-2000 / TM-3 {fmt_ktt(VN2000_TM3[code])})"
    except (ValueError, IndexError) as e:
        _log_note("ui.crs_auto:crs_label", e)
    return f"{authid} ({desc})" if desc else authid


def summary(infos: list) -> tuple[str, bool]:
    """(câu thông báo ngắn, có thay đổi vị trí đáng kể?)."""
    risky = any(i["reason"] in ("tm3_wgs", "missing") or (i["shift"] or 0) >= 1.0 for i in infos)

    def moved(i):
        sh = i["shift"]
        if sh is None or sh < 0.05:
            return ""
        return f" — lớp dời ≈ {_m(sh)} m" + (" về vị trí VN-2000" if i["reason"] == "tm3_wgs" else "")

    if len(infos) == 1:
        i = infos[0]
        msg = (f"“{i['name']}”: dùng {crs_label(i['new'], i['desc'])} có sẵn của QGIS "
               f"({SHORT.get(i['reason'], i['note'])}){moved(i)}.")
    else:
        parts = [f"“{i['name']}” → {i['new']}{moved(i)}" for i in infos[:5]]
        msg = f"Dùng hệ có sẵn của QGIS cho {len(infos)} lớp: " + "; ".join(parts) + (
            f"; và {len(infos) - 5} lớp khác" if len(infos) > 5 else "") + "."
    return msg, risky


class CrsAuto(QObject):
    def __init__(self, iface, open_settings=None):
        super().__init__()
        self.iface = iface
        self.open_settings = open_settings
        self._loading = False
        self.running = False
        self.last: list = []            # mô tả lần đổi gần nhất (kiểm thử, thông báo)

    # ---------------------------------------------------------------- vòng đời
    def start(self):
        if self.running:
            return
        p = QgsProject.instance()
        p.layersAdded.connect(self._added)
        p.loadingLayer.connect(self._loading_on)
        p.readProject.connect(self._loading_off)
        p.cleared.connect(self._loading_off)
        self.running = True

    def stop(self):
        if not self.running:
            return
        p = QgsProject.instance()
        for sig, slot in ((p.layersAdded, self._added), (p.loadingLayer, self._loading_on),
                          (p.readProject, self._loading_off), (p.cleared, self._loading_off)):
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self.running = False

    def _loading_on(self, *_a):
        self._loading = True

    def _loading_off(self, *_a):
        self._loading = False

    # ---------------------------------------------------------------- tự động khi thêm lớp
    def _added(self, layers):
        if self._loading or not S.opt("crs_auto"):
            return
        infos = []
        for lyr in layers or []:
            try:
                fx = candidate(lyr, auto=True)
                if fx is not None:
                    infos.append(apply_fix(lyr, fx))
            except Exception as e:  # noqa: BLE001 — một lớp lỗi không chặn lớp khác, không chặn QGIS
                _log_note("ui.crs_auto:_added", e)
        if infos:
            self.last = infos
            if S.opt("crs_auto_note"):
                self.notify(infos)
            self._refresh()

    def _refresh(self):
        try:
            if self.iface is not None:
                self.iface.mapCanvas().refresh()
        except Exception as e:  # noqa: BLE001
            _log_note("ui.crs_auto:_refresh", e)

    def notify(self, infos: list):
        if self.iface is None:
            return
        # the message bar draws its text as HTML; names and CRS descriptions come from the opened file
        msg, risky = summary([dict(i, **{k: K.esc(i[k]) for k in ("name", "desc", "note")}) for i in infos])
        bar = _tdbar(self.iface.messageBar())
        w = bar.createMessage(APP, msg)
        ids = [i["id"] for i in infos]
        b = _td_QPushButton("Hoàn lại")
        why = []
        if any(i["reason"] == "tm3_wgs" for i in infos):
            why.append("lớp thật sự số hóa theo WGS 84 trên phép chiếu TM-3")
        if any(i["reason"] == "missing" for i in infos):
            why.append("kinh tuyến trục chọn theo vị trí bị sai tỉnh")
        b.setToolTip("Trả hệ tọa độ gốc của tệp cho " + ("lớp này" if len(ids) == 1 else f"{len(ids)} lớp này")
                     + " (không tự đổi lại nữa)" + (" — dùng khi " + " hoặc ".join(why) if why else ""))
        w.setToolTip(K.tip("\n".join(f"{i['name']}: {i['old']} → {i['new']} {i['desc']} — {i['note']}" for i in infos)))

        def back(_c=False, b=b):
            b.setEnabled(False)
            n = restore(ids, self.iface)
            _tdbar(self.iface.messageBar()).pushInfo(APP, f"Đã trả hệ tọa độ gốc của tệp cho {n} lớp.")

        b.clicked.connect(back)
        w.layout().addWidget(b)
        if self.open_settings is not None:
            bs = _td_QPushButton("Cài đặt…")
            bs.setToolTip("Bật / tắt tự nhận hệ tọa độ VN-2000, thông báo, các trường hợp áp dụng")
            bs.clicked.connect(lambda _c=False: self.open_settings())
            w.layout().addWidget(bs)
        level = Qgis.MessageLevel.Warning if risky else Qgis.MessageLevel.Info
        bar.pushWidget(w, level, 25 if risky else 12)

    # ---------------------------------------------------------------- chạy cho mọi lớp đang mở
    def plan_all(self) -> list:
        out = []
        for lyr in QgsProject.instance().mapLayers().values():
            try:
                fx = candidate(lyr, auto=False)
            except Exception as e:  # noqa: BLE001
                _log_note("ui.crs_auto:plan_all", e)
                fx = None
            if fx is not None:
                out.append((lyr, fx))
        return out

    def run_all(self, ask: bool = True) -> list:
        todo = self.plan_all()
        if not todo:
            if self.iface is not None:
                _tdbar(self.iface.messageBar()).pushInfo(APP, "Không có lớp nào cần đổi: các lớp đang mở đã dùng hệ tọa độ có "
                                                      "mã của QGIS (hoặc hệ không nhận ra là VN-2000).")
            return []
        if ask:
            lines = [f"• {lyr.name()}: {CV.describe(lyr.crs())} → {fx.crs.authid()} {fx.crs.description()} ({fx.note})"
                     for lyr, fx in todo[:20]]
            if len(todo) > 20:
                lines.append(f"… và {len(todo) - 20} lớp khác")
            parent = self.iface.mainWindow() if self.iface is not None else None
            r = _td_QMessageBox.question(parent, "Dùng hệ VN-2000 có sẵn của QGIS — Forest and Parcel Toolkit",
                                     K.tip(f"Đổi hệ tọa độ (chỉ trong QGIS, không ghi vào tệp) cho {len(todo)} lớp:\n\n"
                                           + "\n".join(lines) + "\n\nĐổi xong vẫn Hoàn lại được."),
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if r != QMessageBox.StandardButton.Yes:
                return []
        infos = []
        for lyr, fx in todo:
            try:
                infos.append(apply_fix(lyr, fx))
            except Exception as e:  # noqa: BLE001
                _log_note("ui.crs_auto:run_all", e)
        if infos:
            self.last = infos
            self.notify(infos)
            self._refresh()
        return infos

    def fix_layer(self, lyr) -> dict | None:
        """Chuột phải lớp ▸ Dùng hệ VN-2000 có sẵn của QGIS (một lớp, không hỏi lại)."""
        if lyr is not None:
            lyr.removeCustomProperty(P_KEEP)
        fx = candidate(lyr, auto=False)
        if fx is None:
            if self.iface is not None:
                _tdbar(self.iface.messageBar()).pushInfo(APP, f"“{K.esc(lyr.name()) if lyr else ''}”: hệ tọa độ đã có mã của "
                                                      "QGIS hoặc không nhận ra là VN-2000 — không đổi.")
            return None
        info = apply_fix(lyr, fx)
        self.last = [info]
        self.notify([info])
        self._refresh()
        return info


def has_original(lyr) -> bool:
    try:
        return lyr is not None and lyr.customProperty(P_OLD, None) is not None
    except RuntimeError:
        return False
