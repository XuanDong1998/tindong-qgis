"""core/safe.py: data never becomes HTML, a formula or a network address by accident."""
import _head as H
from tindong.core import safe as K

for v, want in (("=1+1", "'=1+1"), ("+84 912", "'+84 912"), ("-12,5", "-12,5"), ("-1.234,5", "-1.234,5"), ("-A", "'-A"),
                ("@x", "'@x"), (" =1", "' =1"), ("Keo lai", "Keo lai"), ("", ""), (None, None), (-3.5, -3.5),
                ("\t=1", "'\t=1"), ("+5", "+5"), ("-1e5", "-1e5"), ("-", "'-")):
    H.check(f"cell {v!r}", K.cell(v) == want, K.cell(v))
for p, want in ((r"\\srv\s\a.jpg", "srv"), ("//srv/s/a.jpg", "srv"), (r"\\?\UNC\srv\s\a.jpg", "srv"), (r"\\?\C:\a.jpg", ""),
                (r"C:\a\b.jpg", ""), ("Z:/a.jpg", ""), ("/home/a.jpg", ""), ("file:///C:/a.jpg", ""), ("file://srv/a", "srv"),
                ("file:////srv/a", "srv"), ("file://///srv/a", "srv"), ("https://h.vn/a.jpg", "h.vn"), ("", ""), (None, ""), ("a.jpg", ""),
                ("/vsicurl/https://h.vn/a.tif", "h.vn"), ("/vsizip/C:/a.zip/b.tif", ""), ("/vsis3/kho/a.tif", "/vsis3/kho"),
                ('"\\\\srv\\s"', "srv"), (r"\/srv/s", "srv"), ("file://localhost/a", ""),
                (r"\\?\GLOBALROOT\Device\Mup\srv\s\a.jpg", "GLOBALROOT"), (r"\??\UNC\srv\s\a.jpg", "srv"), (r"\??\C:\a.jpg", ""),
                (r"\\?\Volume{0a1b}\a.jpg", ""), (r"\\.\UNC\srv\s\a.jpg", "srv")):
    H.check(f"host {p!r}", K.remote_host(p) == want, K.remote_host(p))
for p, want in ((r"D:\a\.bat", ".bat"), ("a.JPG", ".jpg"), ("a.exe. .", ".exe"), ("abc", ""), (r"\\s\x.app\a", ""), ("", ""), ("x.jpg.lnk", ".lnk")):
    H.check(f"ext {p!r}", K.ext_of(p) == want, K.ext_of(p))
H.check("esc", K.esc('<b a="1">&') == "&lt;b a=&quot;1&quot;&gt;&amp;")
H.check("tip plain", K.tip("Lô 1\nKeo") == "Lô 1\nKeo")
H.check("tip tag", K.tip("<img src=x>\nb") == "<qt>&lt;img src=x&gt;<br>b</qt>")
H.done()
