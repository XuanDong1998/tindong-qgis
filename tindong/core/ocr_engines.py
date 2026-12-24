"""Nhận chữ trong ảnh, chạy hoàn toàn trên máy — không gửi ảnh đi đâu, không dùng AI.

Thứ tự tự chọn:
  1. Windows OCR (Windows.Media.Ocr, có sẵn trong Windows 10/11): gọi qua PowerShell, không cài thêm. Cần một gói
     nhận chữ (OCR) của Windows, thường có sẵn theo ngôn ngữ hệ điều hành (tiếng Anh).
  2. Tesseract (miễn phí, mã nguồn mở, Apache 2.0) nếu máy đã cài — tìm trong PATH và thư mục cài mặc định.
  3. Bộ đọc chữ số tích hợp của plugin (ocr_digits): cho ảnh chụp màn hình bảng in, chỉ đọc số và dấu . , - ° ' ".
Mọi bộ máy trả danh sách từ kèm khung (x, y, rộng, cao) theo điểm ảnh của ảnh đầu vào.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess  # nosec B404 - only runs local OCR tools (PowerShell / Tesseract) with fixed argument lists
import tempfile
from dataclasses import dataclass, field

from .layer_src import windows_dir

ENGINES = {"auto": "Tự chọn", "windows": "Windows OCR (có sẵn trong Windows)", "tesseract": "Tesseract (nếu đã cài)",
           "builtin": "Bộ đọc số tích hợp"}


@dataclass
class Word:
    text: str
    x: float
    y: float
    w: float
    h: float
    conf: float = 1.0


@dataclass
class OcrResult:
    engine: str
    words: list = field(default_factory=list)
    lang: str = ""
    error: str = ""
    scale: float = 1.0       # ảnh đã phóng bao nhiêu lần trước khi đọc (khung từ đã chia lại về ảnh gốc)
    note: str = ""


PS_SCRIPT = r'''
param([Parameter(Mandatory=$true)][string]$ImagePath, [string]$Lang = "")
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
try {
  Add-Type -AssemblyName System.Runtime.WindowsRuntime
  $null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
  $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
  $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
  $null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics, ContentType = WindowsRuntime]
  $null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
  $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
      $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
      $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
  function Await($op, [Type]$t) {
    $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op))
    $null = $task.Wait(-1)
    return $task.Result
  }
  $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImagePath)) ([Windows.Storage.StorageFile])
  $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
  $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
  $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
  $bitmap = [Windows.Graphics.Imaging.SoftwareBitmap]::Convert($bitmap, [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8)
  $engine = $null
  if ($Lang) {
    try {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new($Lang))
    } catch { $engine = $null }
  }
  if ($null -eq $engine) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
  if ($null -eq $engine) {
    foreach ($l in [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages) {
      $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($l)
      if ($null -ne $engine) { break }
    }
  }
  if ($null -eq $engine) { @{ error = "no_language" } | ConvertTo-Json -Compress; exit 2 }
  $res = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
  $lines = New-Object System.Collections.ArrayList
  foreach ($ln in $res.Lines) {
    $ws = New-Object System.Collections.ArrayList
    foreach ($w in $ln.Words) {
      $r = $w.BoundingRect
      $null = $ws.Add([ordered]@{ t = $w.Text; x = $r.X; y = $r.Y; w = $r.Width; h = $r.Height })
    }
    $null = $lines.Add([ordered]@{ text = $ln.Text; words = $ws })
  }
  [ordered]@{ lang = $engine.RecognizerLanguage.LanguageTag; lines = $lines } | ConvertTo-Json -Depth 6 -Compress
} catch {
  @{ error = $_.Exception.Message } | ConvertTo-Json -Compress
  exit 1
}
'''


def _no_window() -> dict:
    """Không bật cửa sổ đen khi gọi chương trình ngoài trên Windows."""
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        return {"startupinfo": si, "creationflags": 0x08000000}
    return {}


def _in_path(name: str) -> str | None:
    """Full path of a program in the folders of PATH, never in the current folder: shutil.which looks there first on
    Windows, and a program sent along with a project would be started."""
    try:
        here = os.path.normcase(os.path.realpath(os.getcwd()))
    except OSError:
        here = ""
    for d in os.environ.get("PATH", "").split(os.pathsep):
        d = d.strip().strip('"')
        p = os.path.join(d, name + (".exe" if os.name == "nt" else ""))
        if os.path.isabs(d) and os.path.isfile(p) and os.access(p, os.X_OK) and \
                os.path.normcase(os.path.realpath(d)) != here:
            return p
    return None


def powershell_path(env=None, exists=os.path.exists) -> str | None:
    """The PowerShell that comes with Windows (env, exists: for tests)."""
    p = windows_dir(env) + r"\System32\WindowsPowerShell\v1.0\powershell.exe"
    return p if exists(p) else _in_path("powershell")


def windows_available() -> bool:
    return os.name == "nt" and bool(powershell_path())


def _as_list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def parse_windows_json(text: str) -> OcrResult:
    """Kết quả JSON của tập lệnh PowerShell → OcrResult (mảng 1 phần tử bị PowerShell gộp thành đối tượng)."""
    try:
        d = json.loads(text.strip().splitlines()[-1] if text.strip() else "{}")
    except (ValueError, IndexError):
        return OcrResult("windows", error="không đọc được kết quả của Windows OCR")
    if d.get("error"):
        err = d["error"]
        if err == "no_language":
            err = ("Windows chưa có gói nhận chữ (OCR). Cài trong Settings ▸ Time & language ▸ Language & region ▸ "
                   "(ngôn ngữ) ▸ Language options ▸ Optical character recognition, rồi thử lại.")
        return OcrResult("windows", error=err)
    words = []
    for ln in _as_list(d.get("lines")):
        for w in _as_list(ln.get("words")):
            words.append(Word(str(w.get("t", "")), float(w.get("x", 0)), float(w.get("y", 0)), float(w.get("w", 0)),
                              float(w.get("h", 0)), 0.9))
    return OcrResult("windows", words, lang=str(d.get("lang", "")))


def run_windows(image_path: str, lang: str = "", timeout: int = 90) -> OcrResult:
    exe = powershell_path() if windows_available() else None
    if not exe:
        return OcrResult("windows", error="chỉ có trên Windows 10/11")
    d = tempfile.mkdtemp(prefix="td_ocr_")
    ps = os.path.join(d, "td_ocr.ps1")
    with open(ps, "w", encoding="utf-8-sig") as f:
        f.write(PS_SCRIPT)
    try:
        p = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", ps,  # nosec B603 - argument list, no shell; executable is a local OCR tool, not user text
                            "-ImagePath", os.path.abspath(image_path), "-Lang", lang], capture_output=True,
                           timeout=timeout, **_no_window())
        out = p.stdout.decode("utf-8", errors="replace")
        if not out.strip():
            return OcrResult("windows", error=(p.stderr.decode("utf-8", errors="replace").strip()[:300]
                                               or "Windows OCR không trả kết quả"))
        return parse_windows_json(out)
    except subprocess.TimeoutExpired:
        return OcrResult("windows", error="Windows OCR chạy quá lâu")
    except OSError as e:
        return OcrResult("windows", error=str(e))
    finally:
        shutil.rmtree(d, ignore_errors=True)


def tesseract_path() -> str | None:
    p = _in_path("tesseract")
    if p:
        return p
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", ""),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
        cand = os.path.join(base, "Tesseract-OCR", "tesseract.exe") if os.path.isabs(base) else ""
        if cand and os.path.exists(cand):
            return cand
    return None


def tesseract_langs(exe: str) -> list:
    try:
        p = subprocess.run([exe, "--list-langs"], capture_output=True, timeout=20, **_no_window())  # nosec B603 - argument list, no shell; executable is a local OCR tool, not user text
        lines = p.stdout.decode("utf-8", errors="replace").splitlines()
        return [ln.strip() for ln in lines[1:] if ln.strip()]
    except (OSError, subprocess.TimeoutExpired):
        return []


def parse_tesseract_tsv(tsv: str) -> list:
    words = []
    for ln in tsv.splitlines()[1:]:
        c = ln.split("\t")
        if len(c) < 12 or c[0] != "5" or not c[11].strip():
            continue
        try:
            conf = float(c[10])
        except ValueError:
            conf = -1
        words.append(Word(c[11].strip(), float(c[6]), float(c[7]), float(c[8]), float(c[9]),
                          max(0.0, conf) / 100.0 if conf >= 0 else 0.5))
    return words


def run_tesseract(image_path: str, timeout: int = 120) -> OcrResult:
    exe = tesseract_path()
    if not exe:
        return OcrResult("tesseract", error="máy chưa cài Tesseract")
    langs = tesseract_langs(exe)
    lang = "+".join(x for x in ("vie", "eng") if x in langs) or "eng"
    try:
        p = subprocess.run([exe, os.path.abspath(image_path), "stdout", "--psm", "6", "-l", lang, "-c",  # nosec B603 - argument list, no shell; executable is a local OCR tool, not user text
                            "preserve_interword_spaces=1", "tsv"], capture_output=True, timeout=timeout,
                           **_no_window())
        if p.returncode != 0:
            return OcrResult("tesseract", error=p.stderr.decode("utf-8", errors="replace").strip()[:300])
        return OcrResult("tesseract", parse_tesseract_tsv(p.stdout.decode("utf-8", errors="replace")), lang=lang)
    except subprocess.TimeoutExpired:
        return OcrResult("tesseract", error="Tesseract chạy quá lâu")
    except OSError as e:
        return OcrResult("tesseract", error=str(e))


def run_builtin(image_path: str) -> OcrResult:
    from . import ocr_digits as D

    try:
        words = D.read_image(image_path)
        return OcrResult("builtin", words, note="chỉ đọc số và dấu . , - ° ' \"")
    except Exception as e:  # noqa: BLE001
        return OcrResult("builtin", error=str(e))


def available() -> dict:
    return {"windows": windows_available(), "tesseract": bool(tesseract_path()), "builtin": True}


def recognize(image_path: str, engine: str = "auto", lang: str = "", builtin_path: str = "") -> OcrResult:
    """Đọc ảnh bằng bộ máy đã chọn; 'auto' thử Windows → Tesseract → tích hợp, bộ nào ra chữ thì dùng.
    builtin_path: ảnh gốc chưa phóng cho bộ đọc tích hợp (nó tự chọn mức phóng)."""
    order = [engine] if engine != "auto" else ["windows", "tesseract", "builtin"]
    errors = []
    for e in order:
        if e == "windows" and windows_available():
            r = run_windows(image_path, lang)
        elif e == "tesseract" and tesseract_path():
            r = run_tesseract(image_path)
        elif e == "builtin":
            r = run_builtin(builtin_path or image_path)
        else:
            continue
        if r.words and not r.error:
            if errors:
                r.note = (r.note + "; " if r.note else "") + "; ".join(errors)
            return r
        errors.append(f"{ENGINES.get(e, e)}: {r.error or 'không ra chữ'}")
    return OcrResult(engine, error="; ".join(errors) or "không có bộ nhận chữ nào chạy được")
