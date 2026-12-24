"""Loading the plugin over what 1.0.3 left on the computer: nothing is converted while QGIS starts, everything a little later,
and it is done once. Uses the full stand-in of the QGIS window from tests/_audit_head.py. All data is made up."""
import json
import os
import sys

HOME = os.path.expanduser("~")
OLD = os.path.join(HOME, "TinDong_ThongKe", "ma_thanh_vien")
OF = os.path.join(OLD, "lorung_0a1b2c.json")


def put():
    os.makedirs(OLD, exist_ok=True)
    with open(OF, "w", encoding="utf-8") as f:
        json.dump({"codes": {"id:001234567890": "TV0005", "nm:nguyenvanthu|1975": "TV0002"}, "next": 6, "anon": [], "log": []}, f)


if os.path.exists(os.path.dirname(OLD)):
    sys.exit("Run it with HOME pointing to an empty folder")
put()
TESTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(TESTS)
sys.path[:0] = [ROOT, TESTS]
from tindong import settings as S  # noqa: E402

PATH = "d:\\khach\\nguyen van thu\\lo.shp"
import _audit_head as A  # noqa: E402

A.check("start-up does not wait for it", os.path.isfile(OF))
S.json_put("tm_colors", {"owner|nguyen van thu": "#2e9e44", "species|keo lai": "#2e9e44"})
S.json_put("as_mem", {PATH: {"color": "#123456", "dash": "solid", "palette": "dark"}})
late = [t for t in A.PL._timers if t.interval() >= 10000]
A.check("one task is waiting", len(late) == 1 and late[0].isSingleShot() and late[0].isActive(), late)
for t in late:
    t.start(0)
A.pump(0.5)
new = os.path.join(S.user_dir(), "ma_thanh_vien", "lorung_0a1b2c.json")
A.check("codes moved into the account's private folder", os.path.isfile(new) and not os.path.exists(OLD))
if os.path.isfile(new):
    with open(new, encoding="utf-8") as f:
        t = f.read()
    A.check("codes kept, owner keys unreadable", sorted(json.loads(t)["codes"].values()) == ["TV0002", "TV0005"] and
            "001234567890" not in t and "nguyen" not in t, t)
A.check("remembered colours: no owner name, species kept", S.json_get("tm_colors", {}) == {"species|keo lai": "#2e9e44"},
        S.json_get("tm_colors", {}))
m = S.json_get("as_mem", {})
A.check("remembered colours: no path, colour kept", [v["color"] for v in m.values()] == ["#123456"] and "khach" not in str(m), m)
put()
if hasattr(A.PL, "_tidy_private"):
    real = S.old_code_dirs
    S.old_code_dirs = lambda *a, **k: A.check("the drives are not looked at again", False) or []
    A.PL._tidy_private()
    S.old_code_dirs = real
    A.check("later starts do nothing", os.path.isfile(OF))
    # never an error at start-up, whatever goes wrong
    S.remove("sn_codes_moved")
    S.old_code_dirs = lambda *a, **k: 1 / 0
    A.PL._tidy_private()
    S.old_code_dirs = real
    A.check("no message box", not A.MSGS, A.MSGS)
A.PL.unload()
A.pump(0.2)
for e in A.ERR:
    A.check("no error", False, e)
print(f"{A.RES['ok']} passed, {A.RES['fail']} failed", flush=True)
os._exit(1 if A.RES["fail"] else 0)
