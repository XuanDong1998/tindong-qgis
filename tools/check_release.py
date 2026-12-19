"""Pre-release gate for the plugin package — run it before every zip that goes to plugins.qgis.org.

It repeats what the repository checks on upload, so a version is not published with findings that a later version
has to clean up:

  1. Flake8 with the rules the repository has ENABLED (Security Scanning > Rules Reference, snapshot 19/12/2026):
     critical E9xx / F821 / F823 / F831 and the warnings E101, E711–E714, E721, E722, E731, E741–E743, F402–F405,
     F811, F822, F901, W605. (Info rules such as E501 or F401 are disabled there.)
  2. Bandit — every finding blocks the version on the repository (it cannot be removed afterwards).
  3. detect-secrets — the same.
  4. Qt6 check (informational on the repository, shown in the version's “Qt6 Check” tab): access to an enum member
     without its enum, e.g. QgsFeatureRequest.NoGeometry instead of QgsFeatureRequest.Flag.NoGeometry. Needs QGIS's
     Python (run it with the python of a QGIS install); skipped with a note otherwise.
  5. Package hygiene: no __pycache__, .pyc, hidden or executable files; metadata version matches the guide footers.

Usage:  python tools/check_release.py Tin_Dong_cong_khai_<version>.zip   (or the tindong folder)
Exit status 0 = clean; 1 = something to fix (listed).  Needs: flake8, bandit, detect-secrets (pip install …).
"""
import ast
import os
import re
import shutil
# fixed tool commands as argument lists, never a shell
import subprocess  # nosec B404
import sys

FLAKE8_SELECT = ("E901,E902,E999,F821,F823,F831,E101,E711,E712,E713,E714,E721,E722,E731,E741,E742,E743,"
                 "F402,F403,F404,F405,F811,F822,F901,W605")

# Kept on purpose: QGIS 3.34–3.37 has no QMetaType field types, so compat.py falls back to QVariant.Type there.
QT6_ALLOWED = {("compat.py", "QVariant")}


def run(cmd: list) -> tuple:
    """(exit code, stdout, stderr) of cmd = [python, -m, module, …]; when this python lacks the module, the tool's own
    command on PATH is used."""
    p = subprocess.run(cmd, capture_output=True, text=True)  # nosec B603
    if "No module named" in (p.stderr or "") and cmd[1:2] == ["-m"]:
        exe = shutil.which(cmd[2].replace("_", "-"))
        if exe:
            p = subprocess.run([exe] + cmd[3:], capture_output=True, text=True)  # nosec B603
    return p.returncode, p.stdout or "", p.stderr or ""


def check_flake8(pkg: str) -> list:
    code, out, err = run([sys.executable, "-m", "flake8", "--isolated", f"--select={FLAKE8_SELECT}", pkg])
    if "No module named" in err:
        return ["flake8 is not installed (pip install flake8)"]
    return [ln for ln in out.splitlines() if ln.strip()]


def check_bandit(pkg: str) -> list:
    code, out, err = run([sys.executable, "-m", "bandit", "-q", "-r", pkg, "-f", "custom",
                          "--msg-template", "{relpath}:{line}: {test_id} {msg}"])
    if "No module named" in err:
        return ["bandit is not installed (pip install bandit)"]
    return [ln for ln in out.splitlines() if re.match(r".+:\d+: B\d+", ln)]


def check_secrets(pkg: str) -> list:
    code, out, err = run([sys.executable, "-m", "detect_secrets", "scan", pkg])
    if "No module named" in err:
        return ["detect-secrets is not installed (pip install detect-secrets)"]
    try:
        import json
        res = json.loads(out).get("results", {})
    except ValueError:
        return ["detect-secrets: unreadable output"]
    return [f"{f}:{h.get('line_number')}: {h.get('type')}" for f, hits in res.items() for h in hits]


def check_qt6(pkg: str) -> list:
    try:
        from qgis import core, gui
        from qgis.PyQt import QtCore, QtGui, QtWidgets
    except ImportError:
        print("  (Qt6 check skipped: run this script with the Python of a QGIS install)")
        return []
    mods = (core, gui, QtCore, QtGui, QtWidgets)

    def cls_of(name):
        for m in mods:
            c = getattr(m, name, None)
            if isinstance(c, type):
                return c
        return None

    out = []
    for dp, dns, fns in os.walk(pkg):
        dns[:] = [d for d in dns if d != "__pycache__"]
        for fn in fns:
            if not fn.endswith(".py"):
                continue
            path = os.path.join(dp, fn)
            rel = os.path.relpath(path, pkg).replace(os.sep, "/")
            tree = ast.parse(open(path, encoding="utf-8").read())
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)):
                    continue
                c = cls_of(node.value.id)
                if c is None or (rel, node.value.id) in QT6_ALLOWED:
                    continue
                v = getattr(c, node.attr, None)
                if v is None or isinstance(v, type):
                    continue
                q = getattr(type(v), "__qualname__", "")
                if q.startswith(c.__name__ + ".") and q != f"{c.__name__}.{node.attr}":
                    out.append(f"{rel}:{node.lineno}: {node.value.id}.{node.attr} -> write {q}.{node.attr}")
    return out


def check_package(pkg: str) -> list:
    out = []
    for dp, dns, fns in os.walk(pkg):
        dns[:] = [d for d in dns if d != "__pycache__"]       # left out by the packager (the zip is checked below)
        for d in dns:
            if d.startswith("."):
                out.append(f"{os.path.relpath(os.path.join(dp, d), pkg)}: folder must not be packaged")
        for fn in fns:
            p = os.path.join(dp, fn)
            rel = os.path.relpath(p, pkg)
            if fn.endswith((".pyc", ".pyo")) or fn.startswith("."):
                out.append(f"{rel}: file must not be packaged")
            elif os.name != "nt" and os.stat(p).st_mode & 0o111:
                out.append(f"{rel}: executable bit set")
    meta = open(os.path.join(pkg, "metadata.txt"), encoding="utf-8").read()
    m = re.search(r"^version=(\S+)", meta, re.M)
    ver = m.group(1) if m else "?"
    docs = os.path.join(pkg, "docs")
    if os.path.isdir(docs):
        for fn in sorted(os.listdir(docs)):
            if fn.startswith("guide_") and fn.endswith(".html"):
                foot = re.search(r"<footer>[^<]*?([\d.]+)</footer>", open(os.path.join(docs, fn), encoding="utf-8").read())
                if foot and foot.group(1) != ver:
                    out.append(f"docs/{fn}: footer says {foot.group(1)}, metadata says {ver}")
    return out


def main() -> int:
    pkg = sys.argv[1] if len(sys.argv) > 1 else "tindong"
    if pkg.lower().endswith(".zip"):
        # the zip itself — what the repository receives: unpack to a temporary folder and check that
        import tempfile
        import zipfile
        tmp = tempfile.mkdtemp(prefix="check_release_")
        with zipfile.ZipFile(pkg) as z:
            tops = {n.split("/")[0] for n in z.namelist()}
            if len(tops) != 1:
                print(f"Package: the zip must hold one top folder, found {sorted(tops)}")
                return 1
            wrong = [i.filename for i in z.infolist()
                     if (i.external_attr >> 16) & 0o111 or "__pycache__" in i.filename
                     or i.filename.endswith((".pyc", ".pyo")) or any(p.startswith(".") for p in i.filename.split("/") if p)]
            if wrong:
                print(f"Package: {len(wrong)} entries must not be in the zip (cache, hidden or executable):")
                for n in wrong[:20]:
                    print("   ", n)
                return 1
            z.extractall(tmp)  # our own build output
        pkg = os.path.join(tmp, tops.pop())
    steps = (("Flake8 (rules enabled on plugins.qgis.org)", check_flake8), ("Bandit", check_bandit),
             ("detect-secrets", check_secrets), ("Qt6 enum scope", check_qt6), ("Package", check_package))
    bad = 0
    for title, fn in steps:
        found = fn(pkg)
        print(f"{title}: {len(found)}")
        for ln in found[:50]:
            print("   ", ln)
        bad += len(found)
    print("RESULT:", "clean" if not bad else f"{bad} to fix")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
