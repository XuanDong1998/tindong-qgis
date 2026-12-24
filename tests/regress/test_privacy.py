"""Personal data and local paths kept by the plugin on disk: member codes, remembered colours, exported workbooks, the
boundary package. All names and ID numbers here are made up."""
import hashlib
import json
import lzma
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import zipfile

import _head as H
from qgis.core import QgsApplication, QgsProject, QgsVectorFileWriter, QgsVectorLayer
from tindong import i18n as I18N
from tindong import settings as S
from tindong.core import fingerprint as FP
from tindong.core import sonhom as SN
from tindong.core import thematic as TH
from tindong.core import xlsxr
from tindong.ui import autostyle as AS
from tindong.ui import stats_export as SE
from tindong.ui import thematic as TM

I18N.set_lang("vi")                                                     # the checks read the source texts
HOME = os.path.expanduser("~")
OLD = os.path.join(HOME, "TinDong_ThongKe", "ma_thanh_vien")
PROFILE = QgsApplication.qgisSettingsDirPath()
USER = S.user_dir()              # private data of the account: %LOCALAPPDATA%\\TinDong, ~/.local/share/TinDong
NEW = os.path.join(USER, "ma_thanh_vien")
IDS = ("001234567890", "001234567891", "001234567892", "123456780")
FLD = ["CHU_RUNG:string(60)", "NAM_SINH:integer", "CCCD:string(20)", "XA:string(40)", "LOAI_CAY:string(40)"]
ROWS = [["Nguyễn Văn Thử", 1975, IDS[0], "An Thử", "Keo lai"], ["Trần Thị Mẫu", 1980, "", "An Thử", "Bạch đàn"],
        ["Lê Văn Giả", 1966, IDS[1], "Bình Thử", "Keo lai"]]
RAW = IDS + ("nguyenvanthu", "tranthimau", "levangia", "Nguyễn Văn Thử")
SECRET_DIR = os.path.join(H.W, "KhachHangRieng")
BUSY = "có thể khác các lần trước"


def gpkg(rows, table="lo", name="Lo rung.gpkg"):
    """The rows as a real file (a fixed source, so the plugin remembers its codes); replaces the file's content."""
    os.makedirs(SECRET_DIR, exist_ok=True)
    path = os.path.join(SECRET_DIR, name)
    QgsProject.instance().removeAllMapLayers()
    if os.path.exists(path):
        os.remove(path)
    o = QgsVectorFileWriter.SaveVectorOptions()
    o.driverName, o.layerName = "GPKG", table
    mem = H.layer(FLD, rows, add=False)
    QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsProject.instance().transformContext(), o)
    lyr = QgsVectorLayer(f"{path}|layername={table}", "Lô rừng")
    QgsProject.instance().addMapLayer(lyr)
    return lyr


def code_name(lyr):
    """File name 1.0.0–1.0.3 gave the codes of this layer."""
    h = hashlib.sha1(SE.layer_key(lyr).encode("utf-8"), usedforsecurity=False).hexdigest()[:6]
    return f"{FP.norm(lyr.name())[:40]}_{h}.json"


def put_old(name, codes, nxt=9, folder=OLD, mtime=None):
    os.makedirs(folder, exist_ok=True)
    p = os.path.join(folder, name)
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"codes": codes, "next": nxt, "anon": [], "log": [["2026-12-01T08:00:00", "Thống kê", "2 thành viên, 2 lô"]]},
                  f, ensure_ascii=False, indent=1)
    if mtime:
        os.utime(p, (mtime, mtime))
    return p


def export(lyr, name="tk.xlsx", iface=None):
    p = os.path.join(H.W, name)
    SE.export_stats(iface, lyr, p, "test")
    rows = xlsxr.read_table(p, "Thành viên")
    return p, {r[1]: r[0] for r in rows[1:] if r and r[0]}


def book_text(path):
    with zipfile.ZipFile(path) as z:
        return "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist())


def raw_left(skip=()):
    """(file, value) for every file under HOME (not the test's own work folder) that shows an ID number or an owner."""
    out = []
    for dp, _d, fns in os.walk(HOME):
        if dp.startswith(H.W):
            continue
        for fn in fns:
            p = os.path.join(dp, fn)
            if p in skip or os.path.islink(p):
                continue
            with open(p, "rb") as f:
                b = f.read()
            out += [(p, v) for v in RAW if v.encode("utf-8") in b]
    return out


def reset():
    for p in (os.path.join(HOME, "TinDong_ThongKe"), os.path.join(HOME, "TinDong_SoNhom"), USER, os.path.join(PROFILE, "tindong")):
        shutil.rmtree(p, ignore_errors=True)
    QgsProject.instance().removeAllMapLayers()


def files(d):
    return sorted(os.listdir(d)) if os.path.isdir(d) else []


# ------------------------------------------------------------------------------------------------ 10 / 31 / 33
def test_export():
    reset()
    lyr = gpkg(ROWS)
    p, codes = export(lyr)
    H.check("three members got codes", sorted(codes.values()) == ["TV0001", "TV0002", "TV0003"], codes)
    H.check("no file outside the workbook shows an ID number or a name", not raw_left(), raw_left())
    H.check("nothing written at the drive root / home folder", not os.path.exists(os.path.join(HOME, "TinDong_ThongKe")))
    fs = [f for f in files(NEW) if f.endswith(".json")]
    H.check("codes are in the private folder of the account", fs == [code_name(lyr)], files(NEW))
    if fs:
        q = os.path.join(NEW, fs[0])
        with open(q, encoding="utf-8") as f:
            t = f.read()
        H.check("code file: owner only (0600)", stat.S_IMODE(os.stat(q).st_mode) == 0o600, oct(os.stat(q).st_mode))
        plain = {hashlib.new(a, x.encode(), usedforsecurity=False).hexdigest()[:16] for a in ("sha256", "sha1", "md5")
                 for i in IDS for x in (i, "id:" + i)}
        H.check("not a plain hash of the number", not [x for x in plain if x in t])
        k = S.code_key_file()
        H.check("the key is beside it, outside the folder of the codes",
                os.path.isfile(k) and k.startswith(USER) and not k.startswith(NEW), k)
        with open(k, encoding="ascii") as f:
            key = f.read().strip()
        H.check("the key is not in the code file; 0600", len(key) == 64 and key not in t and
                stat.S_IMODE(os.stat(k).st_mode) == 0o600)
    _p, c2 = export(lyr, "tk2.xlsx")
    H.check("same codes at the next export", c2 == codes, c2)
    _p, c3 = export(gpkg([["Phạm Văn Mới", 1990, IDS[2], "An Thử", "Keo lai"]] + ROWS[::-1]), "tk3.xlsx")
    H.check("a new person first in the layer gets the next code, the others keep theirs",
            c3 == {**codes, "Phạm Văn Mới": "TV0004"}, c3)
    x = book_text(p)
    H.check("workbook: no full ID number, no raw or hashed key", not [v for v in IDS if v in x] and "id:" not in x and
            "nm:" not in x and not re.search(r"[0-9a-f]{40}", x))
    H.check("workbook: _meta has the file name and table only", SN.read_meta(p).get("khoa_lop") == "Lo rung.gpkg|lo",
            SN.read_meta(p).get("khoa_lop"))
    H.check("workbook: no folder of this computer", "KhachHangRieng" not in x and "khachhangrieng" not in x and HOME not in x)
    from tindong.core import log as LOG
    H.check("error log: no ID number", not [v for v in RAW if v in LOG.text()])


def test_meta_windows():
    lots = [SN.LotRow(1, 1.0, {"LO": "1"})]
    for key, want in (("c:\\users\\nguoi dung\\khach\\lo_rung.gpkg|lo", "lo_rung.gpkg|lo"), ("d:\\a\\lo.shp", "lo.shp"),
                      ("/home/x/lo.gpkg|a/b", "lo.gpkg|a/b"), ("lop:Lo_1", "lop:Lo_1"), ("", "")):
        b = SN.build(lots, ["LO"], SN.Registry(os.path.join(H.W, "khong_co", "x.json")), None, None, "", "Lô", key)
        p = os.path.join(H.W, "m.xlsx")
        SN.write_book(p, b, SN.stats(b))
        H.check(f"_meta khoa_lop of {key!r}", SN.read_meta(p).get("khoa_lop") == want, SN.read_meta(p).get("khoa_lop"))


# ------------------------------------------------------------------------------------------------ files of 1.0.0–1.0.3
OLD_CODES = {"id:" + IDS[0]: "TV0007", "nm:tranthimau|1980": "TV0003"}


def test_convert():
    reset()
    lyr = gpkg(ROWS)
    put_old(code_name(lyr), OLD_CODES)
    put_old("lopkhac_0a1b2c.json", {"id:" + IDS[3]: "TV0002"}, 3)
    keep = [os.path.join(HOME, "TinDong_ThongKe", "cua toi.txt"),
            os.path.join(HOME, "TinDong_SoNhom", "ma_thanh_vien", "x_0a1b2c.json")]
    for k in keep:
        os.makedirs(os.path.dirname(k), exist_ok=True)
        with open(k, "w", encoding="utf-8") as f:
            f.write('{"codes": {"id:1": "TV0001"}, "next": 2}')
    H.check("conversion at start-up reports that all is done", SE.move_old_codes() is True)
    H.check("old folder removed", not os.path.exists(OLD), files(OLD))
    H.check("other files and the other plugin's folder untouched", all(os.path.isfile(k) for k in keep))
    H.check("both files are in the account's folder", files(NEW) == sorted([code_name(lyr), "lopkhac_0a1b2c.json"]), files(NEW))
    H.check("no ID number or name left", not raw_left(), raw_left())
    _p, c = export(lyr)
    H.check("codes of the earlier versions kept, a new person gets the next one",
            c == {"Nguyễn Văn Thử": "TV0007", "Trần Thị Mẫu": "TV0003", "Lê Văn Giả": "TV0009"}, c)
    log = [r[1] for r in xlsxr.read_table(_p, "Nhật ký")[1:]]
    H.check("log kept", len(log) == 2, log)


def test_convert_at_export():
    reset()
    lyr = gpkg(ROWS)
    put_old(code_name(lyr), OLD_CODES)
    ifc = H.Iface()
    _p, c = export(lyr, iface=ifc)
    H.check("export converts by itself", c.get("Nguyễn Văn Thử") == "TV0007" and not os.path.exists(OLD), c)
    H.check("… without a message", not msgs(ifc), msgs(ifc))


def test_mixed_folder():
    """Files that are not member codes stay, and so does the folder."""
    reset()
    put_old("lo_0a1b2c.json", OLD_CODES)
    mine = os.path.join(OLD, "ghi chu.json")
    with open(mine, "w", encoding="utf-8") as f:
        f.write('{"codes": 1}')
    tmp = os.path.join(OLD, "lo_0a1b2c.json.tmp")      # left by a save that was cut off
    with open(tmp, "w", encoding="utf-8") as f:
        f.write('{"codes": {"id:' + IDS[0])
    os.utime(tmp, (time.time() - 9999,) * 2)
    SE.move_old_codes()
    H.check("own file of the user kept, ours (and its cut-off copy) gone", files(OLD) == ["ghi chu.json"], files(OLD))


def test_two_old():
    reset()
    other = os.path.join(H.W, "D", "TinDong_ThongKe", "ma_thanh_vien")
    now = time.time()
    a = put_old("lo_0a1b2c.json", {"id:" + IDS[0]: "TV0001", "id:" + IDS[1]: "TV0002"}, 3, OLD, now - 5000)
    b = put_old("lo_0a1b2c.json", {"id:" + IDS[0]: "TV0001", "id:" + IDS[2]: "TV0002", "nm:levangia|1966": "TV0003"}, 4, other,
                now)
    real = S.old_code_dirs
    S.old_code_dirs = lambda *x, **k: [OLD, other]
    try:
        SE.move_old_codes()
    finally:
        S.old_code_dirs = real
    r = reg("lo_0a1b2c.json")
    got = [r.code_for(k) for k in ("id:" + IDS[0], "id:" + IDS[2], "nm:levangia|1966", "id:" + IDS[1])]
    H.check("two old files: the newest one decides, no code is given to two people",
            got == ["TV0001", "TV0002", "TV0003", "TV0004"], got)
    H.check("both removed", not os.path.exists(a) and not os.path.exists(b))


def test_drives():
    d = S.old_code_dirs("win32", ["C:\\", "D:\\", "E:\\"], "C:\\Users\\x")
    H.check("Windows: home and data drives, not the system drive",
            [re.sub(r"[\\/]+", r"\\", x) for x in d] ==
            ["C:\\Users\\x\\TinDong_ThongKe\\ma_thanh_vien", "D:\\TinDong_ThongKe\\ma_thanh_vien",
             "E:\\TinDong_ThongKe\\ma_thanh_vien"], d)
    H.check("Linux / macOS: home only", S.old_code_dirs("linux") == [OLD], S.old_code_dirs("linux"))


def reg(name):
    return SN.Registry(os.path.join(NEW, name), SN.profile_key(S.code_key_file()))


def msgs(ifc):
    return [i.text() for i in ifc.mb.items() if BUSY in i.text()]


def test_delete_fails():
    """The old file cannot be deleted (open in another program): nothing lost, tried again later."""
    reset()
    lyr = gpkg(ROWS)
    p = put_old(code_name(lyr), OLD_CODES)
    real = os.remove

    def rm(x, *a, **k):
        if str(x) == p:
            raise PermissionError(13, "in use")
        return real(x, *a, **k)
    os.remove = rm
    try:
        H.check("not finished", SE.move_old_codes() is False)
        _p, c = export(lyr)
        H.check("codes right meanwhile", c.get("Nguyễn Văn Thử") == "TV0007" and c.get("Lê Văn Giả") == "TV0009", c)
    finally:
        os.remove = real
    H.check("finished at the next try", SE.move_old_codes() is True and not os.path.exists(OLD))
    _p, c2 = export(lyr)
    H.check("same codes after it", c2 == c, c2)


def test_write_fails():
    """The account's folder cannot be written: the old file stays and its codes are used."""
    reset()
    lyr = gpkg(ROWS[:2])
    p = put_old(code_name(lyr), OLD_CODES)
    f = os.path.join(H.W, "tep")
    open(f, "w").close()
    real, S.user_dir = S.user_dir, lambda: os.path.join(f, "TinDong")
    try:
        ifc = H.Iface()
        H.check("not finished", SE.move_old_codes() is False)
        _p, c = export(lyr, iface=ifc)
        H.check("old file kept, its codes used, no message", os.path.isfile(p) and
                c == {"Nguyễn Văn Thử": "TV0007", "Trần Thị Mẫu": "TV0003"} and not msgs(ifc), (c, msgs(ifc)))
        lyr = gpkg(ROWS)
        _p, c = export(lyr, iface=ifc)
        H.check("a new code that cannot be kept: the user is told", c.get("Lê Văn Giả") == "TV0009" and len(msgs(ifc)) == 1,
                (c, msgs(ifc)))
    finally:
        S.user_dir = real


# ------------------------------------------------------------------------------------------------ profiles
def profile_child(out):
    """The same layer exported by a QGIS with another profile."""
    H.check("(another profile)", QgsApplication.qgisSettingsDirPath().startswith(os.environ["QGIS_CUSTOM_CONFIG_PATH"]))
    SE.move_old_codes(start=True)
    lyr = QgsVectorLayer(f"{os.path.join(SRC, 'Lo rung.gpkg')}|layername=lo", "Lô rừng")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(export(lyr, "ho_so.xlsx")[1], f)
    os._exit(0)


def test_profiles():
    """Codes were the same in every profile of the computer, and after a profile was reset: they still have to be."""
    reset()
    lyr = gpkg(ROWS[::-1])                      # the layer changed since the first codes were given
    put_old(code_name(lyr), OLD_CODES)
    _p, c = export(lyr)
    out = os.path.join(H.W, "ho_so.json")
    env = {**os.environ, "TD_CHILD_SRC": SECRET_DIR, "QGIS_CUSTOM_CONFIG_PATH": os.path.join(H.W, "ho_so_khac")}
    subprocess.run([sys.executable, os.path.abspath(__file__), H.ROOT, "profile", out], env=env, timeout=60, check=False)
    with open(out, encoding="utf-8") as f:
        c2 = json.load(f)
    H.check("another profile, QGIS 4 beside QGIS 3: same codes", c2 == c and c["Nguyễn Văn Thử"] == "TV0007", (c, c2))
    shutil.rmtree(os.path.join(PROFILE, "tindong"), ignore_errors=True)
    S.remove("sn_codes_moved")
    H.check("profile reset: same codes", export(lyr)[1] == c)


# ------------------------------------------------------------------------------------------------ 36
def test_told_when_written():
    """Codes were lost and the workbook could not be written (open in Excel): the export that succeeds has to say it."""
    reset()
    lyr = gpkg(ROWS)
    out, _c = export(lyr)
    with open(os.path.join(NEW, code_name(lyr)), "wb") as f:
        f.write(b'{"codes": {"ab": "TV0')
    real = os.replace

    def rep(a, b, **k):
        if str(b) == out:
            raise PermissionError(13, "in use")
        return real(a, b, **k)
    os.replace = rep
    ifc = H.Iface()
    try:
        export(lyr, iface=ifc)
        H.check("(the workbook is open)", False)
    except PermissionError:
        H.check("(the workbook is open)", not msgs(ifc))
    finally:
        os.replace = real
    export(lyr, iface=ifc)
    H.check("told by the export that gave a workbook", len(msgs(ifc)) == 1 and BUSY in book_text(out), msgs(ifc))
    ifc = H.Iface()
    export(lyr, iface=ifc)
    H.check("… and only once", not msgs(ifc) and BUSY not in book_text(out), msgs(ifc))


def test_broken():
    reset()
    lyr = gpkg(ROWS)
    export(lyr)
    q = os.path.join(NEW, code_name(lyr))
    for n, bad in enumerate((b'{"codes": {"ab": "TV0', b"[1, 2]", b"\xff\xfe\x00")):
        with open(q, "wb") as f:
            f.write(bad)
        ifc = H.Iface()
        p, _c = export(lyr, iface=ifc)
        kept = []
        for x in files(NEW):
            with open(os.path.join(NEW, x), "rb") as f:
                kept.append(f.read())
        H.check(f"broken file {n}: its content is kept under another name", bad in kept, files(NEW))
        H.check(f"broken file {n}: the user is told", len(msgs(ifc)) == 1, msgs(ifc))
        H.check(f"broken file {n}: said in the workbook too", BUSY in book_text(p))
        ifc = H.Iface()
        p, _c = export(lyr, iface=ifc)
        H.check(f"broken file {n}: the next export is normal", not msgs(ifc) and BUSY not in book_text(p), msgs(ifc))
    H.check("earlier broken copies are not overwritten", len(files(NEW)) == 4, files(NEW))


def test_broken_old():
    reset()
    lyr = gpkg(ROWS)
    p = put_old(code_name(lyr), OLD_CODES)
    with open(p, "r+b") as f:
        f.truncate(60)
    with open(p, "rb") as f:
        bad = f.read()
    H.check("start-up", SE.move_old_codes() is True and not os.path.exists(OLD), files(OLD))
    kept = [x for x in files(NEW) if open(os.path.join(NEW, x), "rb").read() == bad]
    H.check("damaged old file: moved to the new codes, not deleted", len(kept) == 1, files(NEW))
    n = len(files(NEW))
    for _i in range(2):                          # … and one that may not be deleted is not copied again and again
        os.makedirs(OLD, exist_ok=True)
        with open(p, "wb") as f:
            f.write(bad)
        SE.move_old_codes()
    H.check("… one copy only", len(files(NEW)) == n, files(NEW))
    H.check("… 0600", kept and stat.S_IMODE(os.stat(os.path.join(NEW, kept[0])).st_mode) == 0o600)
    ifc = H.Iface()
    export(lyr, iface=ifc)
    H.check("… and the next export says that codes may differ", len(msgs(ifc)) == 1, msgs(ifc))


def locked(target):
    """open() that fails for one file, like on Windows while another program holds it."""
    def f(path, *a, **k):
        if str(path) == target:
            raise PermissionError(13, "in use")
        return open(path, *a, **k)
    return f


def test_locked():
    reset()
    lyr = gpkg(ROWS)
    _p, c0 = export(lyr)
    q = os.path.join(NEW, code_name(lyr))
    with open(q, "rb") as f:
        before = f.read()
    SN.open = locked(q)
    try:
        ifc = H.Iface()
        _p, c = export(gpkg(ROWS[::-1]), iface=ifc)
        H.check("locked file: export still works, the user is told", len(c) == 3 and len(msgs(ifc)) == 1, (c, msgs(ifc)))
    finally:
        del SN.open
    with open(q, "rb") as f:
        H.check("locked file: untouched, no other file", f.read() == before and files(NEW) == [os.path.basename(q)], files(NEW))
    _p, c = export(gpkg(ROWS))
    H.check("old codes back afterwards", c == c0, c)


def test_locked_old():
    reset()
    lyr = gpkg(ROWS)
    p = put_old(code_name(lyr), OLD_CODES)
    SN.open = locked(p)
    try:
        ifc = H.Iface()
        H.check("old file in use: not finished", SE.move_old_codes() is False)
        export(lyr, iface=ifc)
        H.check("… nothing saved, the user is told", not [x for x in files(NEW) if x.endswith(".json")] and len(msgs(ifc)) == 1,
                (files(NEW), msgs(ifc)))
    finally:
        del SN.open
    _p, c = export(lyr)
    H.check("… its codes are used as soon as it can be read", c.get("Nguyễn Văn Thử") == "TV0007", c)


def test_key():
    for what in ("missing", "other", "damaged"):
        reset()
        lyr = gpkg(ROWS)
        export(lyr)
        q, k = os.path.join(NEW, code_name(lyr)), S.code_key_file()
        with open(q, "rb") as f:
            before = f.read()
        if what == "missing":
            os.remove(k)
        else:
            with open(k, "w") as f:
                f.write("ab" * 32 if what == "other" else "ab\x00")
        ifc = H.Iface()
        export(lyr, iface=ifc)
        kept = [x for x in files(NEW) if open(os.path.join(NEW, x), "rb").read() == before]
        H.check(f"key {what}: the file it cannot be used with is kept, the user is told", len(kept) == 1 and
                kept[0] != code_name(lyr) and len(msgs(ifc)) == 1, (files(NEW), msgs(ifc)))
        ifc = H.Iface()
        _p, c = export(lyr, iface=ifc)
        _p, c2 = export(lyr, iface=ifc)
        H.check(f"key {what}: stable again", c == c2 and not msgs(ifc))
    reset()
    lyr = gpkg(ROWS)
    _p, c0 = export(lyr)
    q, k = os.path.join(NEW, code_name(lyr)), S.code_key_file()
    SN.open = locked(k)
    try:
        ifc = H.Iface()
        _p, c = export(lyr, iface=ifc)
        H.check("key in use: nothing changed, the user is told", len(msgs(ifc)) == 1 and files(NEW) == [code_name(lyr)] and
                os.path.isfile(k))
    finally:
        del SN.open
    H.check("key in use: codes back afterwards", export(lyr)[1] == c0)


# ------------------------------------------------------------------------------------------------ two QGIS windows
def child(out):
    """A second QGIS: exports both layers as soon as the start file is there. The layer is "large" (a pause while the codes
    are given), and one of the two windows has its rows in another order (unsaved edits)."""
    build, read = SN.build, SN.lots_from_features
    SN.build = lambda *a, **k: (time.sleep(0.15), build(*a, **k))[1]
    if out.endswith("1"):
        SN.lots_from_features = lambda *a, **k: read(*a, **k)[::-1]
    lyrs = [QgsVectorLayer(f"{os.path.join(SRC, n)}|layername=lo", "Lô rừng") for n in ("b.gpkg", "a.gpkg")]
    while not os.path.exists(out + ".go"):
        time.sleep(0.002)
    res = []
    for i in range(4):
        for j, lyr in enumerate(lyrs):
            p = f"{out}_{i}{j}.xlsx"
            SE.export_stats(None, lyr, p, "test")
            res.append({r[1]: r[0] for r in xlsxr.read_table(p, "Thành viên")[1:] if r and r[0]})
    with open(out, "w", encoding="utf-8") as f:
        json.dump(res, f)
    os._exit(0)


def test_two_windows():
    reset()
    gpkg(ROWS, name="b.gpkg")
    lyr = gpkg(ROWS, name="a.gpkg")
    put_old(code_name(lyr), OLD_CODES)
    outs = [os.path.join(H.W, f"cua_so_{i}") for i in range(2)]
    env = {**os.environ, "TD_CHILD_SRC": SECRET_DIR}
    ps = [subprocess.Popen([sys.executable, os.path.abspath(__file__), H.ROOT, "child", o], env=env) for o in outs]
    time.sleep(4)
    for o in outs:
        open(o + ".go", "w").close()
    for p in ps:
        p.wait(60)
    res = []
    for o in outs:
        with open(o, encoding="utf-8") as f:
            res.append(json.load(f))
    H.check("two windows at once: same person, same code in every workbook", res[0] == res[1] and
            all(res[0][i] == res[0][i % 2] for i in range(8)), res)
    H.check("… codes of the earlier version kept", res[0][1].get("Nguyễn Văn Thử") == "TV0007", res[0][1])
    H.check("… no broken copy, no file left behind", len(files(NEW)) == 2 and
            not [x for x in files(NEW) if not x.endswith(".json")], files(NEW))


def test_busy_window():
    """Another window is exporting right now: wait a moment, then go on without saving."""
    reset()
    lyr = gpkg(ROWS[:2])
    _p, c0 = export(lyr)
    from qgis.PyQt.QtCore import QLockFile
    real, SE.LOCK_WAIT = SE.LOCK_WAIT, 200
    lk = QLockFile(S.code_key_file() + ".lock")
    H.check("(lock taken by the test)", lk.tryLock(100))
    try:
        ifc = H.Iface()
        H.check("busy: known codes", export(lyr, iface=ifc)[1] == c0 and not msgs(ifc), msgs(ifc))
        lyr = gpkg(ROWS)
        H.check("busy: a new code is not saved, the user is told", len(export(lyr, iface=ifc)[1]) == 3 and len(msgs(ifc)) == 1)
    finally:
        lk.unlock()
        SE.LOCK_WAIT = real


# ------------------------------------------------------------------------------------------------ 37 / 48 / 46
def test_colours():
    reset()
    green = {"species|keo lai": "#2e9e44", "f:caplo|a": "#e6a019", "commune|an thu": "#2f74c0",
             "owner_type|ho gia dinh": "#9e1818"}
    S.json_put(TM.MEM, {"owner|nguyen van thu": "#2e9e44", "idno|" + IDS[0]: "#e6a019", "birth|1975": "#e6a019",
                        "f:dienthoai|0900000001": "#e6a019", "f:diachi|so 1 duong thu": "#e6a019",
                        "f:sogiay|" + IDS[1]: "#e6a019", "f:hotenvo|tran thi mau": "#e6a019",
                        "parcel|12": "#e6a019", "name|le van gia": "#e6a019", "owner_code|15": "#e6a019",
                        "member|tv0001": "#e6a019", **green})
    lyr = H.layer(FLD + ["SO_GIAY:string(20)", "DIEN_THOAI:string(20)", "CAP_LO:string(5)", "STT_NGUOI:string(20)"],
                  [r + ["00123456789" + str(i), "09000000" + str(i) + "1", "AB"[i % 2], "12345678" + str(i)]
                   for i, r in enumerate(ROWS)])
    TM.apply_field(lyr, "LOAI_CAY")
    m = S.json_get(TM.MEM, {})
    H.check("stored values of personal fields dropped, the others kept",
            {k: v for k, v in m.items() if k != "species|bach dan"} == green, m)
    H.check("species still remembered", "species|bach dan" in m)
    for f in ("CHU_RUNG", "NAM_SINH", "CCCD", "SO_GIAY", "DIEN_THOAI", "STT_NGUOI"):
        st, _p = TM.apply_field(lyr, f)
        H.check(f"{f}: coloured, not remembered", bool(st) and S.json_get(TM.MEM, {}) == m,
                sorted(set(S.json_get(TM.MEM, {})) - set(m)))
    TM.apply_field(lyr, "CAP_LO")
    H.check("ordinary field remembered", "f:caplo|b" in S.json_get(TM.MEM, {}))
    m = S.json_get(TM.MEM, {})
    from tindong.ui.thematic_dialog import ThematicDialog
    d = ThematicDialog(H.Iface(), lyr, field_name="CHU_RUNG")
    d.other()
    d.rot = 0
    d.apply_now()
    H.check("dialog: owner names coloured, not remembered", d.plan.field == "CHU_RUNG" and len(d.plan.classes) == 3 and
            S.json_get(TM.MEM, {}) == m, sorted(set(S.json_get(TM.MEM, {})) - set(m)))
    d.close()
    old = {"owner|a": "#2e9e44", "species|keo": "#2e9e44"}
    S.json_put(TM.MEM, old)
    st = TH.Stats("LOAI_CAY", "species")
    st.add("Keo")
    H.check("remembered colour used", TH.build(st, None, TM.memory()).classes[0].color == "#2e9e44")
    H.check("cleaned when read", S.json_get(TM.MEM, {}) == {"species|keo": "#2e9e44"})


def test_paths():
    reset()
    lyr = gpkg(ROWS)
    key = AS.source_key(lyr)
    H.check("(the path is known to the function)", "khachhangrieng" in key.lower())
    S.json_put(AS.MEM, {})
    pal = AS.apply(lyr)["palette"]
    m = S.json_get(AS.MEM, {})
    H.check("colour of a file remembered without its path", len(m) == 1 and "hang" not in json.dumps(m).lower() and
            "gpkg" not in json.dumps(m), m)
    other = os.path.join(SECRET_DIR, "khac.shp")
    S.json_put(AS.MEM, {key: {"color": "#123456", "dash": "dash", "palette": pal}, other: {"color": "#654321", "palette": pal}})
    st = AS.apply(lyr)
    H.check("colour stored by an earlier version still used", (st["color"], st["dash"]) == ("#123456", "dash"), st)
    m = S.json_get(AS.MEM, {})
    H.check("all entries converted, none lost", len(m) == 2 and "gpkg" not in json.dumps(m) and "khac" not in json.dumps(m) and
            {v["color"] for v in m.values()} == {"#123456", "#654321"}, m)
    H.check("still used the second time", AS.apply(lyr)["color"] == "#123456")


# ------------------------------------------------------------------------------------------------ 58
def test_bundle():
    from osgeo import ogr
    from tindong.core import admin_index as AI
    src = os.path.join(H.W, "MayTacGia", "Ranh")
    os.makedirs(src)

    def gj(name, props):
        ring = [[105, 21], [105.1, 21], [105.1, 21.1], [105, 21.1], [105, 21]]
        with open(os.path.join(src, name), "w", encoding="utf-8") as f:
            json.dump({"type": "FeatureCollection", "features": [
                {"type": "Feature", "properties": props, "geometry": {"type": "Polygon", "coordinates": [ring]}}]}, f)
    gj("tinh.geojson", {"ma_tinh": "01", "ten_tinh": "Tỉnh Thử"})
    gj("xa.geojson", {"ma_xa": "0001", "ten_xa": "Xã Thử", "ma_tinh": "01", "ten_tinh": "Tỉnh Thử"})
    data, cache, cache2 = (os.path.join(H.W, n) for n in ("goi", "dem", "dem2"))
    AI.make_bundle(src, data)
    with lzma.open(os.path.join(data, AI.BUNDLE_NAME)) as f:
        raw = f.read()
    H.check("package: no folder of the author's computer", b"MayTacGia" not in raw and H.W.encode() not in raw)
    g = os.path.join(H.W, "xem.gpkg")
    with open(g, "wb") as f:
        f.write(raw)
    ds = ogr.Open(g)
    meta = {f.GetField("khoa"): f.GetField("gia_tri") for f in ds.GetLayerByName("chi_muc")}
    ds = None
    H.check("package: file names kept", meta.get("thu_muc") == "Ranh" and
            sorted(v["path"] for v in json.loads(meta["nguon"]).values()) == ["tinh.geojson", "xa.geojson"], meta)
    H.check("package installs", AI.install_bundle(data, cache2)["counts"] == {"1": 1, "2": 1})
    r = AI.build(src, cache)
    H.check("folder unchanged: no rebuild", AI.needs_build(src, cache) == (False, "bộ đệm còn mới"), AI.needs_build(src, cache))
    H.check("signature still from the full source", r.signature == AI.signature(AI.scan_folder(src)[0]) == meta["dau_van_tay"])
    gj("xa.geojson", {"ma_xa": "0001", "ten_xa": "Xã Thử Hai", "ma_tinh": "01", "ten_tinh": "Tỉnh Thử"})
    H.check("a changed file is seen", AI.needs_build(src, cache) == (True, "tệp ranh đã đổi"), AI.needs_build(src, cache))


def test_docstring():
    found = []
    base = os.path.join(H.ROOT, "tindong")
    for dp, _d, fns in os.walk(base):
        for fn in fns:
            if fn.endswith(".py"):
                with open(os.path.join(dp, fn), encoding="utf-8") as f:
                    found += [(fn, x) for x in re.findall(r"(?<!\d)0\d{11}(?!\d)", f.read()) if x != "001234567890"]
    H.check("no 12-digit number that could be someone's", not found, [f for f, _x in found])


SRC = os.environ.get("TD_CHILD_SRC", "")
if len(sys.argv) > 3 and sys.argv[2] == "child":
    child(sys.argv[3])
if len(sys.argv) > 3 and sys.argv[2] == "profile":
    profile_child(sys.argv[3])
if any(os.path.exists(p) for p in (os.path.dirname(OLD), os.path.join(HOME, "TinDong_SoNhom"), USER, os.path.join(PROFILE, "tindong"))):
    sys.exit("This test deletes the plugin's folders of this account: run it with an account (HOME) that has none")
for t in [v for k, v in list(globals().items()) if k.startswith("test_")]:
    print("==", t.__name__, flush=True)
    H.run(t.__name__, t)
H.done()
