"""Bảo vệ khi sửa lớp — phần giao diện.

- Bật chế độ sửa một lớp mà tệp của nó đang nạp ở lớp khác: cảnh báo, một bấm để lớp kia chỉ đọc.
- Lớp Shapefile / GeoJSON: nhắc một lần — xóa lô rồi lưu thì số fid bị đánh lại.
- Lưu lỗi vì thay đổi trỏ tới đối tượng không còn (“feature … not found”): đề nghị “Cứu lô mới và lưu lại” — sao lưu
  lô mới ra tệp, bỏ phần hỏng, giữ thay đổi hợp lệ, lưu.
- Lưu xong: nạp lại các lớp cùng tệp (không đang sửa) và làm mới chỉ mục bắt điểm, để không còn giữ mã cũ.
- bảng MapInfo sắp lưu thay đổi CẤU TRÚC làm bằng QGIS (thêm / xóa / đổi tên trường): chép bảng trước khi lưu;
  lưu xong mà bảng không đọc được (GDAL xóa / đổi tên tệp .DAT khi tệp còn mở — lỗi trên Windows) → đề nghị khôi phục.
"""
from __future__ import annotations

from functools import partial

from qgis.core import Qgis, QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import QObject, QTimer
from qgis.PyQt.QtWidgets import QMessageBox

from .. import settings as S
from ..core import edit_guard as EG
from ..core import safe as K
from ..core.log import note as _log_note
from ..i18n.qtx import QMessageBox as _td_QMessageBox, QPushButton as _td_QPushButton
from ..i18n.qtx import tbar as _tdbar

TITLE = "Forest and Parcel Toolkit"
ASK = True          # kiểm thử đặt False: không hỏi xác nhận


def _open_folder(folder, *_a):
    """Mở thư mục sao lưu bằng trình quản lý tệp của máy."""
    try:
        from qgis.PyQt.QtCore import QUrl
        from qgis.PyQt.QtGui import QDesktopServices

        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
    except Exception as e:  # noqa: BLE001
        _log_note("ui.edit_guard_ui:_open_folder", e)


def _alive(o) -> bool:
    try:
        from qgis.PyQt import sip

        return o is not None and not sip.isdeleted(o)
    except Exception:  # noqa: BLE001 — sip không có: coi như còn
        return o is not None


class EditGuard(QObject):
    def __init__(self, iface=None):
        super().__init__()
        self.iface = iface
        self.running = False
        self._wired: dict = {}       # layer id → [(lớp, tên tín hiệu, hàm)]
        self._gone: set = set()      # layer id đã bị hủy
        self._dslot: dict = {}       # layer id → (lớp, hàm nối vào destroyed) — ngắt khi gỡ
        self._warned_dup: set = set()
        self._warned_fmt: set = set()
        self.events: list = []       # (mức, nội dung) — để kiểm thử / chẩn đoán
        self.last_result: dict = {}
        self._tab_backup: dict = {}  # layer id → thư mục chép bảng MapInfo trước khi lưu đổi cấu trúc

    # ---------------------------------------------------------------- vòng đời
    def start(self):
        if self.running:
            return
        self.running = True
        p = QgsProject.instance()
        p.layersAdded.connect(self._layers_added)
        p.layerWillBeRemoved.connect(self._layer_removed)
        self._layers_added(list(p.mapLayers().values()))

    def stop(self):
        if not self.running:
            return
        self.running = False
        p = QgsProject.instance()
        for sig, slot in ((p.layersAdded, self._layers_added), (p.layerWillBeRemoved, self._layer_removed)):
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        for lid in list(self._wired):
            self._unwire(lid)

    def forget_all(self):
        """QGIS đang đóng: lớp nào đã hủy thì đã ghi nhận qua destroyed — chỉ ngắt tín hiệu của lớp chắc chắn còn sống
        và của dự án (QgsProject còn tới cuối), rồi bỏ tham chiếu."""
        was = self.running
        self.running = False
        if was:
            p = QgsProject.instance()
            for sig, slot in ((p.layersAdded, self._layers_added), (p.layerWillBeRemoved, self._layer_removed)):
                try:
                    sig.disconnect(slot)
                except (TypeError, RuntimeError):
                    pass
        for lid in list(self._wired):
            self._unwire(lid)
        self._wired, self._dslot = {}, {}

    def _layers_added(self, layers):
        for lyr in layers or []:
            if isinstance(lyr, QgsVectorLayer) and lyr.id() not in self._wired:
                self._wire(lyr)

    def _wire(self, lyr):
        lid = lyr.id()
        pairs = []
        for name, slot in (("editingStarted", partial(self._started, lid)),
                           ("beforeCommitChanges", partial(self._before_commit, lid)),
                           ("afterCommitChanges", partial(self._after_commit, lid))):
            try:
                getattr(lyr, name).connect(slot)
                pairs.append((lyr, name, slot))
            except (AttributeError, TypeError, RuntimeError):
                pass
        ds = partial(self._destroyed, lid)
        try:
            lyr.destroyed.connect(ds)
            self._dslot[lid] = (lyr, ds)
        except (AttributeError, TypeError, RuntimeError):
            pass
        self._wired[lid] = pairs

    def _destroyed(self, lid, *_a):
        self._gone.add(lid)
        self._wired.pop(lid, None)
        self._dslot.pop(lid, None)

    def _unwire(self, lid):
        """Ngắt tín hiệu của một lớp. Lớp đã hủy: bỏ qua. QGIS đang đóng: chỉ ngắt lớp có theo dõi destroyed mà chưa
        hủy (chắc chắn còn sống); ngắt cả hàm Python nối vào destroyed — không để lớp hủy muộn gọi vào Python đã dừng."""
        pairs = self._wired.pop(lid, [])
        tracked = self._dslot.pop(lid, None)
        if lid in self._gone or (S.QUITTING and tracked is None):
            return
        for lyr, name, slot in pairs:
            if not _alive(lyr):
                continue
            try:
                getattr(lyr, name).disconnect(slot)
            except (TypeError, RuntimeError, AttributeError):
                pass
        if tracked is not None and _alive(tracked[0]):
            try:
                tracked[0].destroyed.disconnect(tracked[1])
            except (TypeError, RuntimeError, AttributeError):
                pass

    def _layer_removed(self, lid):
        self._unwire(lid)

    def _layer(self, lid):
        lyr = QgsProject.instance().mapLayer(lid)
        return lyr if isinstance(lyr, QgsVectorLayer) and _alive(lyr) else None

    # ---------------------------------------------------------------- thông báo
    def _push(self, level, text, buttons=()):
        self.events.append((level, text))
        if self.iface is None:
            return
        try:
            bar = _tdbar(self.iface.messageBar())
            w = bar.createMessage(TITLE, K.esc(text))         # the message bar shows HTML; names come from the data
            for label, fn in buttons:
                b = _td_QPushButton(label)
                b.clicked.connect(fn)
                w.layout().addWidget(b)
            bar.pushWidget(w, level, 0 if level == Qgis.MessageLevel.Critical else 20)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.edit_guard_ui:_push", e)

    # ---------------------------------------------------------------- bật sửa
    def _started(self, lid, *_a):
        if not S.opt("eg_on"):
            return
        lyr = self._layer(lid)
        if lyr is None:
            return
        try:
            if S.opt("eg_dup"):
                self.check_duplicates(lyr)
            if S.opt("eg_fmt") and lid not in self._warned_fmt and EG.renumbers(lyr):
                self._warned_fmt.add(lid)
                self._push(Qgis.MessageLevel.Info,
                           f"“{lyr.name()}” là {EG.storage(lyr)}: xóa lô rồi lưu sẽ đánh lại số fid (kết quả rà soát "
                           "lưu theo fid có thể gán nhầm lô). Nên lưu thành GeoPackage: chuột phải lớp ▸ Export ▸ "
                           "Save Features As….")
        except Exception as e:  # noqa: BLE001
            _log_note("ui.edit_guard_ui:_started", e)

    def check_duplicates(self, lyr, force: bool = False) -> list:
        dups = EG.same_source_layers(lyr)
        if not dups or (lyr.id() in self._warned_dup and not force):
            return dups
        self._warned_dup.add(lyr.id())
        names = ", ".join(f"“{d.name()}”" for d in dups[:3])
        busy = [d for d in dups if d.isEditable()]
        txt = (f"Tệp của “{lyr.name()}” đang nạp thêm ở {names}. Chỉ sửa một lớp, kẻo lưu lỗi “feature … not found”, "
               "mất lô mới.")
        if busy:
            txt += f" Lớp đang sửa cùng lúc: {', '.join(d.name() for d in busy)}."
        self._push(Qgis.MessageLevel.Warning, txt,
                   [("Để lớp kia chỉ đọc", partial(self.make_others_readonly, lyr.id()))])
        return dups

    def make_others_readonly(self, lid, *_a) -> dict:
        lyr = self._layer(lid)
        out = {"readonly": [], "skipped": []}
        if lyr is None:
            return out
        for d in EG.same_source_layers(lyr):
            try:
                if d.isEditable():
                    if d.isModified():
                        out["skipped"].append(d.name())
                        continue
                    d.rollBack()
                d.setReadOnly(True)
                EG.refresh_layer(d)
                out["readonly"].append(d.name())
            except Exception as e:  # noqa: BLE001
                _log_note("ui.edit_guard_ui:make_others_readonly", e)
                out["skipped"].append(d.name())
        msg = []
        if out["readonly"]:
            msg.append("Đã để chỉ đọc: " + ", ".join(out["readonly"]))
        if out["skipped"]:
            msg.append("Chưa làm được (đang có thay đổi chưa lưu): " + ", ".join(out["skipped"]))
        if msg:
            self._push(Qgis.MessageLevel.Info, ". ".join(msg) + ".")
        return out

    # ---------------------------------------------------------------- lưu
    def _before_commit(self, lid, *_a):
        if not S.opt("eg_on"):
            return
        lyr = self._layer(lid)
        if lyr is not None:
            self._tab_guard(lid, lyr)
        QTimer.singleShot(0, partial(self._post_commit, lid))

    def _tab_guard(self, lid, lyr):
        """Bảng MapInfo + thay đổi cấu trúc trường làm bằng QGIS sắp lưu: chép bảng trước (để khôi phục nếu hỏng)."""
        try:
            from ..core import field_rewrite as FR
            from ..core import fieldops as FO

            if FR.support(lyr)[0] != "tab":
                return
            eb = lyr.editBuffer()
            if eb is None or not (eb.addedAttributes() or eb.deletedAttributeIds() or eb.renamedAttributes()):
                return
            self._tab_backup[lid] = ""                # no copy possible: the table is still checked after saving
            try:
                self._tab_backup[lid] = FO.backup_files(lyr)
            except OSError as e:
                _log_note("ui.edit_guard_ui:_tab_guard/backup", e)
            FR.release([d for d in FR.twins(lyr) if not d.isEditable()])     # lớp cùng tệp nhả kết nối đọc
        except Exception as e:  # noqa: BLE001
            _log_note("ui.edit_guard_ui:_tab_guard", e)

    def _tab_check(self, lid, folder: str) -> bool:
        """Lưu xong: bảng MapInfo còn đọc được không. Hỏng → thông báo + nút khôi phục bản vừa chép."""
        lyr = self._layer(lid)
        if lyr is None:
            return False
        try:
            from ..core import field_rewrite as FR

            if not FR.broken(lyr):
                return False
        except Exception as e:  # noqa: BLE001
            _log_note("ui.edit_guard_ui:_tab_check", e)
            return False
        import os

        txt = (f"Lưu thay đổi cấu trúc trường làm bảng MapInfo “{lyr.name()}” không đọc được (GDAL xóa / đổi tên tệp "
               ".DAT khi tệp còn mở — lỗi trên Windows).")
        btn = [("Vì sao?", self._why_tab)]
        if folder:
            txt += f" Bản chép ngay trước khi lưu: {os.path.basename(folder)}."
            btn = [("Khôi phục bản trước khi lưu", partial(self.restore_tab, lid, folder)),
                   ("Mở thư mục sao lưu", partial(_open_folder, folder))] + btn
        self._push(Qgis.MessageLevel.Critical, txt, btn)
        return True

    def _why_tab(self, *_a):
        _td_QMessageBox.information(
            self.iface.mainWindow() if self.iface is not None else None, TITLE,
            "Khi thêm / xóa / đổi kiểu trường của bảng MapInfo, GDAL ghi tệp .DAT mới (….dat.tmp), xóa tệp .DAT cũ rồi đổi "
            "tên tệp mới — không kiểm hai bước đó. Windows không cho xóa / đổi tên tệp đang mở (QGIS mở nhiều kết nối "
            "tới cùng tệp, MapInfo, phần mềm đồng bộ…): tệp .TAB đã khai cấu trúc mới mà .DAT vẫn cấu trúc cũ → không "
            "đọc được bảng.\n\nNên sửa trường bảng MapInfo bằng Forest and Parcel Toolkit ▸ Quản lý trường: sửa trên bản chép, kiểm "
            "từng lô rồi mới thay tệp, có nút Hoàn lại.")

    def restore_tab(self, lid, folder: str, *_a) -> dict:
        from ..core import field_rewrite as FR

        lyr = self._layer(lid)
        if lyr is None:
            return {"ok": False, "why": "không thấy lớp"}
        busy = FR.unsaved(lyr)
        if busy and ASK:
            from .field_backups import lose_text

            btn = QMessageBox.StandardButton
            q = K.tip(lose_text(busy) + "\n\nTiếp tục?")
            if _td_QMessageBox.question(self.iface.mainWindow() if self.iface is not None else None, TITLE, q,
                                        btn.Yes | btn.No, btn.No) != btn.Yes:
                return {"ok": False, "why": "bạn chọn không"}
        res = FR.restore(lyr, folder, tag=FR.TAG_BROKEN, force=True)
        self.last_result = res
        if res["ok"]:
            self._push(Qgis.MessageLevel.Success, f"Đã khôi phục “{lyr.name()}”: {res['n']} lô (bản ngay trước khi "
                       "lưu). Các thay đổi lần lưu lỗi chưa vào bảng — làm lại thay đổi trường bằng Quản lý trường.")
        else:
            self._push(Qgis.MessageLevel.Critical, f"Chưa khôi phục được: {res['why']}. Mở Forest and Parcel Toolkit ▸ Quản lý trường "
                       "(hoặc Bản sao lưu…) để chọn bản khác.")
        return res

    def _post_commit(self, lid):
        """Sau khi QGIS lưu xong: còn đang sửa, còn thay đổi chưa lưu mà có phần trỏ tới đối tượng không còn → lưu đã
        lỗi vì lý do đó → đề nghị cứu."""
        folder = self._tab_backup.pop(lid, None)
        if folder is not None and self._tab_check(lid, folder):
            return
        lyr = self._layer(lid)
        if lyr is None or not lyr.isEditable() or not lyr.isModified():
            return
        try:
            st = EG.stale(lyr)
        except Exception as e:  # noqa: BLE001
            _log_note("ui.edit_guard_ui:_post_commit", e)
            return
        if not st["n"]:
            return
        dups = EG.same_source_layers(lyr)
        txt = (f"Lưu “{lyr.name()}” lỗi: {st['n']} thay đổi trỏ tới lô không còn (fid "
               f"{EG.fid_text(st['fids'], 5)})")
        txt += f"; {st['added']} lô mới chưa lưu." if st["added"] else "."
        if dups:
            txt += " Tệp nạp cả ở lớp " + ", ".join(f"“{d.name()}”" for d in dups[:2]) + "."
        self._push(Qgis.MessageLevel.Critical, txt,
                   [("Cứu lô mới và lưu lại…", partial(self.salvage_now, lid)),
                    ("Vì sao?", self._why)])

    def _why(self, *_a):
        _td_QMessageBox.information(
            self.iface.mainWindow() if self.iface is not None else None, TITLE,
            "QGIS lưu theo thứ tự: đổi hình → đổi thuộc tính → xóa → THÊM lô mới. Một thay đổi trỏ tới lô mà tệp không "
            "còn (mã fid đã lệch) làm QGIS dừng ngay ở bước đầu, nên lô mới chưa được ghi.\n\nNguyên nhân thường gặp: "
            "cùng một tệp nạp thành hai lớp trong dự án (sửa / xóa ở lớp này, lớp kia vẫn giữ mã cũ); tệp bị chương "
            "trình khác sửa hoặc đồng bộ (OneDrive, Google Drive) khi đang mở; Shapefile / GeoJSON đánh lại số fid "
            "sau khi xóa.\n\n“Cứu lô mới và lưu lại”: sao lưu lô mới ra một tệp GeoPackage riêng, bỏ các thay đổi "
            "hỏng, giữ các thay đổi hợp lệ và lô mới, rồi lưu. Lịch sử hoàn tác của phiên cũ không còn.")

    def salvage_now(self, lid, *_a) -> dict:
        lyr = self._layer(lid) if isinstance(lid, str) else lid
        if lyr is None:
            return {"ok": False, "why": "không thấy lớp"}
        st = EG.stale(lyr) if lyr.isEditable() else {"n": 0, "added": 0, "fids": []}
        if not st["n"]:
            msg = ("Lớp không ở chế độ sửa." if not lyr.isEditable() else
                   "Không thấy thay đổi nào trỏ tới lô không còn trong tệp. Nếu lưu vẫn lỗi, bạn chụp thông báo lỗi "
                   "gửi tác giả plugin.")
            self._push(Qgis.MessageLevel.Info, msg)
            return {"ok": False, "why": msg}
        if ASK:
            parent = self.iface.mainWindow() if self.iface is not None else None
            q = (f"Lớp “{lyr.name()}”: {st['n']} thay đổi trỏ tới lô không còn trong tệp (fid "
                 f"{EG.fid_text(st['fids'])}) sẽ bị bỏ.\n\n"
                 f"Giữ lại: {st['added']} lô mới (sao lưu ra tệp GeoPackage riêng trước) và mọi thay đổi hợp lệ, rồi "
                 "lưu lớp.\nLịch sử hoàn tác của phiên sửa cũ không còn.\n\nTiếp tục?")
            q = K.tip(q)
            if _td_QMessageBox.question(parent, TITLE, q) != QMessageBox.StandardButton.Yes:
                return {"ok": False, "why": "bạn chọn không"}
        res = EG.salvage(lyr, backup=True)
        if not res["ok"]:
            self._push(Qgis.MessageLevel.Critical, f"Chưa cứu được: {res['why']}.")
            self.last_result = res
            return res
        saved = lyr.commitChanges(False)
        res["saved"] = bool(saved)
        res["errors"] = [] if saved else [e for e in lyr.commitErrors() if "ERROR" in e or "not found" in e][:6]
        self.last_result = res
        parts = [f"giữ {res['added']} lô mới", f"bỏ {len(res['stale'])} thay đổi hỏng"]
        kept = res["geoms"] + res["attrs"] + res["deleted"]
        if kept:
            parts.append(f"giữ {kept} thay đổi khác")
        tail, btn = "", []
        if res.get("backup"):
            import os

            folder = os.path.dirname(res["backup"])
            tail = f" Lô mới đã sao lưu vào thư mục {os.path.basename(folder)}."
            btn = [("Mở thư mục sao lưu", partial(_open_folder, folder))]
        if saved:
            self._push(Qgis.MessageLevel.Success, f"Đã lưu “{lyr.name()}”: " + ", ".join(parts) + "." + tail, btn)
            self._refresh_siblings(lyr)
        else:
            self._push(Qgis.MessageLevel.Critical, f"Đã dựng lại phiên sửa ({', '.join(parts)}) nhưng lưu vẫn lỗi: "
                       + "; ".join(res["errors"]) + "." + tail, btn)
        return res

    def _after_commit(self, lid, *_a):
        if not S.opt("eg_on"):
            return
        lyr = self._layer(lid)
        if lyr is not None:
            self._refresh_siblings(lyr)

    def _refresh_siblings(self, lyr):
        """Lưu xong: lớp cùng tệp (không đang sửa) đọc lại tệp; chỉ mục bắt điểm làm mới — không còn giữ mã cũ."""
        try:
            for d in EG.same_source_layers(lyr):
                if not d.isEditable():
                    EG.refresh_layer(d)
            if self.iface is not None:
                su = self.iface.mapCanvas().snappingUtils()
                if su is not None and hasattr(su, "clearAllLocators"):
                    su.clearAllLocators()
        except Exception as e:  # noqa: BLE001
            _log_note("ui.edit_guard_ui:_refresh_siblings", e)

    # ---------------------------------------------------------------- lệnh trên menu
    def open_for(self, layer=None):
        """Lệnh “Sửa lỗi lưu lớp…”: kiểm tra lớp đang chọn, có phần hỏng thì cứu; có lớp cùng tệp thì cảnh báo."""
        lyr = layer if isinstance(layer, QgsVectorLayer) else (
            self.iface.activeLayer() if self.iface is not None else None)
        if not isinstance(lyr, QgsVectorLayer):
            from .layer_need import need  # (G5)

            need(self.iface, "lớp lô (đang sửa)", lambda lyr: self.open_for(lyr), level=Qgis.MessageLevel.Info)
            return {"ok": False, "why": "chưa chọn lớp"}
        self.check_duplicates(lyr, force=True)
        return self.salvage_now(lyr)
