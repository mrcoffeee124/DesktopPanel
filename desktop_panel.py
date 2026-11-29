"""Win+Space ile açılan masaüstü paneli (Windows + PySide6)  -  v3 (rofi teması)

Tek sütun, geniş satırlı liste: Masaüstü, Bu bilgisayar, Diğer yerler (MEGA/Ağ/Linux).
Yazınca hepsinde isimle arar; masaüstündeki klasörlerin İÇİNDEKİLERİ de klasöre girmeden bulur.

Kurulum:   pip install PySide6
Çalıştır:  pythonw desktop_panel.py   (konsol penceresi açmaz)   |   exe için: build_exe.bat
Kapatmak:  sistem tepsisindeki simgeye sağ tık -> Çıkış
Veri/log: %LOCALAPPDATA%/DesktopPanel (log sadece bir hata olursa oluşur; script klasörü temiz kalır)

Kısayollar
  Win+Space        paneli aç / kapat
  yaz              isimle ara (birden fazla kelime: hepsi eşleşmeli)
  ↑ ↓ PgUp PgDn    gezin          Enter: aç (klasörse panelde gir)
  Ctrl+Enter       Explorer'da aç / göster
  ← → ↑ ↓          kartlar arasında gez          Ctrl+G: kart / liste görünümü
  Backspace        (arama boşken) üst klasör     Alt+←: geri
  fare geri tuşu   geri           sağ tık: Aç / Explorer'da göster / Yolu kopyala
  F5               masaüstünü, dizini ve yerleri yenile   Esc: aramayı sil / kapat
  Ctrl+J/N  Ctrl+K/P   aşağı / yukarı (rofi gibi)         Ctrl+U: aramayı sil
"""
import ctypes
import hashlib
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
import uuid
import zlib
from collections import OrderedDict, deque
from ctypes import wintypes

_FROZEN = getattr(sys, "frozen", False)          # PyInstaller ile exe yapıldı mı
_HERE = os.path.dirname(sys.executable) if _FROZEN else os.path.dirname(os.path.abspath(__file__))
_RES = getattr(sys, "_MEIPASS", _HERE)           # exe içine gömülü dosyaların (ikon) yeri

DATA_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or _HERE, "DesktopPanel")
try:
    os.makedirs(DATA_DIR, exist_ok=True)
except OSError:
    DATA_DIR = _HERE


class _LazyLog:
    """Hata günlüğü: dosya ancak ilk hatada oluşur (hata yoksa hiç dosya olmaz)."""

    def __init__(self, path):
        self._path, self._f = path, None

    def write(self, text):
        if not text.strip():
            return len(text)
        if self._f is None:
            try:
                mode = "w" if os.path.exists(self._path) and os.path.getsize(self._path) > 200_000 else "a"
                self._f = open(self._path, mode, encoding="utf-8", buffering=1)
            except OSError:
                return len(text)
        return self._f.write(text)

    def flush(self):
        if self._f:
            self._f.flush()

    def isatty(self):
        return False


# pythonw konsol açmaz (stdout/stderr None olur): normal yazıları at, hataları günlüğe yaz
if sys.stdout is None or sys.stderr is None:
    sys.stdout = open(os.devnull, "w")
    sys.stderr = _LazyLog(os.path.join(DATA_DIR, "desktop_panel.log"))


def _excepthook(tp, val, tb):
    traceback.print_exception(tp, val, tb)
    sys.stderr.flush()


sys.excepthook = _excepthook

from PySide6.QtCore import (QAbstractAnimation, QEasingCurve, QEvent, QFileInfo, QObject,
                            QParallelAnimationGroup, QPoint, QPointF, QPropertyAnimation, QRect, QRectF,
                            QSize, Qt, QTimer, QVariantAnimation, Signal, QStandardPaths, QUrl)
from PySide6.QtGui import (QColor, QCursor, QFont, QFontMetrics, QGuiApplication, QIcon,
                           QImage, QImageIOHandler, QImageReader, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFileIconProvider, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget,
                               QListWidgetItem, QMenu, QSlider, QStyle, QStyledItemDelegate,
                               QSystemTrayIcon, QVBoxLayout, QWidget)
try:
    from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
    _HAS_MULTIMEDIA = True
except ImportError:
    _HAS_MULTIMEDIA = False

# ---------------------------------------------------------------- ayarlar
ROOTS = [
    QStandardPaths.writableLocation(QStandardPaths.DesktopLocation),
    os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "Desktop"),
]
ROOTS = [os.path.normpath(r) for r in ROOTS if r and os.path.isdir(r)]   # hep ters eğik çizgi
PER_FILE_ICON = {"", ".exe", ".lnk", ".url", ".ico", ".cur", ".ani", ".scr", ".dll", ".cpl", ".msc",
                 ".appref-ms", ".library-ms", ".search-ms", ".theme", ".msi"}   # ikonu dosyaya özel türler
PANEL_SIZE = (620, 358)          # görünen panel boyutu (gölge payı hariç)
VIEW_GRID = False                # False: rofi gibi liste (varsayılan), True: büyük ikonlu kartlar (Ctrl+G)
TILE_W, TILE_H, ICON_PX = 100, 104, 52   # kart boyutu ve kart görünümündeki ikon boyutu
ICON_LIST_PX = 76                # liste görünümündeki ikon boyutu
HEADER_W = PANEL_SIZE[0] - 28 - 14 - 12  # kart görünümünde bölüm başlığı genişliği
MARGIN = 16                      # gölge için ekstra pay
SLIDE_PX = 28                    # açılırken kayma mesafesi
OPEN_MS, CLOSE_MS = 230, 140     # açılış / kapanış süresi (ms)
GLIDE_MS = 0                     # 0: rofi gibi anında vurgu (koyu yazı), >0: kayan vurgu (ms)
SCROLL_MS, WHEEL_PX = 240, 88    # kaydırma yumuşaklığı (büyük = daha akıcı/yavaş durur), çentik başına piksel
TRIM_AFTER_MS = 15000            # panel kapandıktan bu kadar ms sonra RAM küçültülür
ICON_CACHE_MAX = 0               # bellekte tutulacak en fazla ikon sayısı (0 = sınırsız)
MAX_RESULTS = 300                # arama sonucu üst sınırı
MAX_FOLDER_ROWS = 1500           # çok büyük klasörlerde gösterilecek en fazla satır
PLACES_TTL = 300                 # yer imlerini en geç bu kadar saniyede bir yenile
START_MENU_APPS = False          # True: Başlat menüsü uygulamaları da aramada çıkar
TYPE_WHILE_WIN_HELD = True       # Win basılıyken yazmaya devam edebil (Win+M vb. tetiklenmesin)

# rofi teması (Catppuccin Mocha). İstersen renkleri buradan değiştir.
FONT_FAMILIES = ["JetBrainsMono Nerd Font", "JetBrains Mono", "Cascadia Mono", "Consolas"]
THEME = {
    "bg": "#000000", "border": "#2a2a30", "input_bg": "#101013", "fg": "#e4e4e8",
    "dim": "#6b6b75", "sel_bg": "#e4e4e8", "sel_fg": "#000000", "sel_dim": "#5a5a64",
    "hover": "#141417", "prompt": "#e4e4e8", "scroll": "#2a2a30", "scroll_hover": "#3c3c44",
    "radius": 12,
}
HL_INVERT = GLIDE_MS <= 0        # seçili satır dolu renk + koyu yazı (kayan vurguda kapalı)


def _c(name):
    return QColor(THEME[name])


def _qss(text):
    for k, v in THEME.items():
        text = text.replace("@" + k + "@", str(v))
    return text


CACHE_FILE = os.path.join(DATA_DIR, "desktop_panel_cache.json")
USAGE_FILE = os.path.join(DATA_DIR, "desktop_panel_usage.json")
for _n in ("desktop_panel_cache.json", "desktop_panel_usage.json"):   # eski konumdan bir kez taşı
    _old, _new = os.path.join(_HERE, _n), os.path.join(DATA_DIR, _n)
    if DATA_DIR != _HERE and os.path.exists(_old) and not os.path.exists(_new):
        try:
            os.replace(_old, _new)
        except OSError:
            pass

# ------------------------------------------------------------ Win32 tanımları
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WH_KEYBOARD_LL = 13
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0104, 0x0105
WM_TIMER = 0x0113
VK_LWIN, VK_RWIN, VK_SPACE = 0x5B, 0x5C, 0x20
LLKHF_INJECTED = 0x10
KEYEVENTF_KEYUP = 0x0002
ERROR_ALREADY_EXISTS = 183

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
kernel32.GetCurrentThreadId.argtypes = []
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.GetCurrentProcess.restype = wintypes.HANDLE
kernel32.GetCurrentProcess.argtypes = []
kernel32.SetThreadPriority.restype = wintypes.BOOL
kernel32.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]
kernel32.GetCurrentThread.restype = wintypes.HANDLE
kernel32.GetCurrentThread.argtypes = []
kernel32.K32EmptyWorkingSet.restype = wintypes.BOOL
kernel32.K32EmptyWorkingSet.argtypes = [wintypes.HANDLE]

user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HMODULE, wintypes.DWORD]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.CallNextHookEx.restype = LRESULT
user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.GetMessageW.restype = ctypes.c_int
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.SetTimer.restype = ctypes.c_size_t
user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.keybd_event.restype = None
user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetForegroundWindow.argtypes = []
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.ShowWindow.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.AttachThreadInput.restype = wintypes.BOOL
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]

shell32 = ctypes.WinDLL("shell32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32")
comctl32 = ctypes.WinDLL("comctl32")


class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]


class SHFILEINFOW(ctypes.Structure):
    _fields_ = [("hIcon", wintypes.HICON), ("iIcon", ctypes.c_int), ("dwAttributes", wintypes.DWORD),
                ("szDisplayName", wintypes.WCHAR * 260), ("szTypeName", wintypes.WCHAR * 80)]


class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD), ("yHotspot", wintypes.DWORD),
                ("hbmMask", wintypes.HBITMAP), ("hbmColor", wintypes.HBITMAP)]


class BITMAP(ctypes.Structure):
    _fields_ = [("bmType", wintypes.LONG), ("bmWidth", wintypes.LONG), ("bmHeight", wintypes.LONG),
                ("bmWidthBytes", wintypes.LONG), ("bmPlanes", wintypes.WORD),
                ("bmBitsPixel", wintypes.WORD), ("bmBits", ctypes.c_void_p)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


shell32.SHGetFileInfoW.restype = ctypes.c_size_t
shell32.SHGetFileInfoW.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(SHFILEINFOW),
                                   wintypes.UINT, wintypes.UINT]
shell32.SHParseDisplayName.restype = ctypes.c_long
shell32.SHParseDisplayName.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p,
                                       ctypes.POINTER(ctypes.c_void_p), wintypes.ULONG,
                                       ctypes.POINTER(wintypes.ULONG)]
shell32.SHGetImageList.restype = ctypes.c_long
shell32.SHGetImageList.argtypes = [ctypes.c_int, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
comctl32.ImageList_GetIcon.restype = wintypes.HICON
comctl32.ImageList_GetIcon.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.UINT]
ole32.CoTaskMemFree.restype = None
ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
ole32.CoInitializeEx.restype = ctypes.c_long
ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_ulong]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


IID_IShellItemImageFactory = GUID.from_buffer_copy(
    uuid.UUID("bcc18b79-ba16-442f-80c4-8a59c30c463b").bytes_le)
_GETIMAGE = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, SIZE, ctypes.c_uint,
                               ctypes.POINTER(wintypes.HBITMAP))
_RELEASE = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
shell32.SHCreateItemFromParsingName.restype = ctypes.c_long
shell32.SHCreateItemFromParsingName.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p,
                                                ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
user32.PrivateExtractIconsW.restype = wintypes.UINT
user32.PrivateExtractIconsW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.POINTER(wintypes.HICON), ctypes.POINTER(wintypes.UINT),
                                        wintypes.UINT, wintypes.UINT]
user32.GetIconInfo.restype = wintypes.BOOL
user32.GetIconInfo.argtypes = [wintypes.HICON, ctypes.POINTER(ICONINFO)]
user32.DestroyIcon.restype = wintypes.BOOL
user32.DestroyIcon.argtypes = [wintypes.HICON]
user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.restype = ctypes.c_int
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
gdi32.GetObjectW.restype = ctypes.c_int
gdi32.GetObjectW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p]
gdi32.GetDIBits.restype = ctypes.c_int
gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                            ctypes.c_void_p, ctypes.POINTER(BITMAPINFO), wintypes.UINT]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]

SHGFI_ICON, SHGFI_PIDL, SHGFI_SYSICONINDEX = 0x100, 0x8, 0x4000
SHIL_JUMBO = 4   # 256x256


def _dib_bytes(hdc, hbm, w, h):
    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = w
    bmi.bmiHeader.biHeight = -h          # yukarıdan aşağıya
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    buf = (ctypes.c_ubyte * (w * h * 4))()
    gdi32.GetDIBits(hdc, hbm, 0, h, buf, ctypes.byref(bmi), 0)
    return bytearray(buf)


def hicon_to_qimage(hicon):
    ii = ICONINFO()
    if not user32.GetIconInfo(hicon, ctypes.byref(ii)):
        return None
    hdc = None
    try:
        if not ii.hbmColor:
            return None
        bm = BITMAP()
        gdi32.GetObjectW(ii.hbmColor, ctypes.sizeof(BITMAP), ctypes.byref(bm))
        w, h = bm.bmWidth, bm.bmHeight
        if w <= 0 or h <= 0:
            return None
        hdc = user32.GetDC(None)
        data = _dib_bytes(hdc, ii.hbmColor, w, h)
        if not any(data[3::4]):          # alfa kanalı yok: maskeden üret
            mask = _dib_bytes(hdc, ii.hbmMask, w, h) if ii.hbmMask else None
            for i in range(0, len(data), 4):
                data[i + 3] = 0 if (mask and mask[i]) else 255
        return QImage(bytes(data), w, h, w * 4, QImage.Format_ARGB32).copy()
    finally:
        if hdc:
            user32.ReleaseDC(None, hdc)
        if ii.hbmColor:
            gdi32.DeleteObject(ii.hbmColor)
        if ii.hbmMask:
            gdi32.DeleteObject(ii.hbmMask)


_JUMBO = None


def _jumbo_list():
    """Sistem 256x256 ikon listesi (bir kez alınır, serbest bırakılmaz)."""
    global _JUMBO
    if _JUMBO is None:
        himl = ctypes.c_void_p()
        g = GUID.from_buffer_copy(uuid.UUID("46EB5926-582E-4017-9FDF-E8998DAA0950").bytes_le)
        hr = shell32.SHGetImageList(SHIL_JUMBO, ctypes.byref(g), ctypes.byref(himl))
        _JUMBO = himl.value if hr == 0 and himl.value else 0
    return _JUMBO


def _hicon_to_image(hicon):
    try:
        return hicon_to_qimage(hicon)
    finally:
        user32.DestroyIcon(hicon)


def shell_icon(path):
    """Yedek yöntem: sistemin 256x256 ikon listesi (QImage döner)."""
    fi = SHFILEINFOW()
    pidl = ctypes.c_void_p()
    try:
        target, extra = path, 0
        if path.startswith("::"):
            if shell32.SHParseDisplayName(path, None, ctypes.byref(pidl), 0, None) != 0 or not pidl.value:
                return None
            target, extra = pidl, SHGFI_PIDL
        himl = _jumbo_list()
        if himl and shell32.SHGetFileInfoW(target, 0, ctypes.byref(fi), ctypes.sizeof(fi),
                                           SHGFI_SYSICONINDEX | extra):
            hicon = comctl32.ImageList_GetIcon(himl, fi.iIcon, 0)
            if hicon:
                img = _hicon_to_image(hicon)
                if img is not None:
                    return img
        fi = SHFILEINFOW()
        if shell32.SHGetFileInfoW(target, 0, ctypes.byref(fi), ctypes.sizeof(fi), SHGFI_ICON | extra) \
                and fi.hIcon:
            return _hicon_to_image(fi.hIcon)
        return None
    except Exception:
        traceback.print_exc()
        return None
    finally:
        if pidl.value:
            ole32.CoTaskMemFree(pidl)


def shell_image(path, size=128, thumb=False):
    """Explorer'ın kendi ikon üreticisi (IShellItemImageFactory): istenen boyutta, yüksek kalite,
    kısayol / exe / sürücü / ::{GUID} yolları için çalışır. Başarısızsa None."""
    item = ctypes.c_void_p()
    hbm = wintypes.HBITMAP()
    obj = None
    try:
        hr = shell32.SHCreateItemFromParsingName(path, None, ctypes.byref(IID_IShellItemImageFactory),
                                                 ctypes.byref(item))
        if hr != 0 or not item.value:
            return None
        obj = item.value
        vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0]
        fns = ctypes.cast(vtbl, ctypes.POINTER(ctypes.c_void_p))
        get_image = _GETIMAGE(fns[3])
        # SIIGBF_ICONONLY (0x4): küçük resim değil ikon istiyoruz
        # 0x8 = sadece küçük resim, 0x4 = sadece ikon; 0x1 = ikon daha küçükse büyütüp çerçeveleme
        flags = 0x8 if thumb else 0x5
        if get_image(obj, SIZE(size, size), flags, ctypes.byref(hbm)) != 0 or not hbm.value:
            return None
        bm = BITMAP()
        gdi32.GetObjectW(hbm, ctypes.sizeof(BITMAP), ctypes.byref(bm))
        w, h = bm.bmWidth, bm.bmHeight
        if w <= 0 or h <= 0:
            return None
        hdc = user32.GetDC(None)
        try:
            data = _dib_bytes(hdc, hbm, w, h)
        finally:
            user32.ReleaseDC(None, hdc)
        if not any(data[3::4]):
            for i in range(3, len(data), 4):
                data[i] = 255
        return QImage(bytes(data), w, h, w * 4, QImage.Format_ARGB32_Premultiplied).copy()
    except Exception:
        traceback.print_exc()
        return None
    finally:
        if hbm.value:
            gdi32.DeleteObject(hbm)
        if obj:
            try:
                _RELEASE(ctypes.cast(ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0],
                                     ctypes.POINTER(ctypes.c_void_p))[2])(obj)
            except Exception:
                pass


def extract_icon_image(file, index=0, size=128):
    """.ico / .exe / .dll içinden istenen boyuta en yakın ikonu al."""
    hicon, iid = wintypes.HICON(), wintypes.UINT()
    n = user32.PrivateExtractIconsW(file, index, size, size, ctypes.byref(hicon), ctypes.byref(iid), 1, 0)
    if n in (0, 0xFFFFFFFF) or not hicon.value:
        return None
    return _hicon_to_image(hicon)


# ---- .url (internet kısayolu / Steam oyunu) ikonları
_MONO_COLORS = ["#f38ba8", "#fab387", "#f9e2af", "#a6e3a1", "#94e2d5", "#89b4fa", "#cba6f7", "#f5c2e7"]
_STEAM_ROOT = None


def parse_url_file(path):
    try:
        with open(path, "rb") as f:
            raw = f.read(8192)
    except OSError:
        return {}
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1254", "replace")
    out = {}
    for line in text.splitlines():
        if "=" in line and not line.lstrip().startswith("["):
            k, v = line.split("=", 1)
            out.setdefault(k.strip().lower(), v.strip())
    return out


def steam_root():
    global _STEAM_ROOT
    if _STEAM_ROOT is None:
        root = ""
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                root = winreg.QueryValueEx(k, "SteamPath")[0]
        except Exception:
            pass
        if not root or not os.path.isdir(root):
            root = r"C:\Program Files (x86)\Steam"
        _STEAM_ROOT = os.path.normpath(root)
    return _STEAM_ROOT


def _round_art(img, wide, size=128):
    """Oyun görselini 128x128 saydam zemine yuvarlak köşeli yerleştir (oran bozulmaz)."""
    out = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    if wide:                                   # geniş banner: ortadan kare kırp
        s = min(img.width(), img.height())
        img = img.copy((img.width() - s) // 2, 0, s, s)
    sc = img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    x, y = (size - sc.width()) // 2, (size - sc.height()) // 2
    p = QPainter(out)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(x, y, sc.width(), sc.height()), size * 0.14, size * 0.14)
    p.setClipPath(clip)
    p.drawImage(x, y, sc)
    p.end()
    return out


def steam_art_image(appid):
    """Steam'in indirdiği oyun görselleri (appcache/librarycache) içinden en uygununu seç:
    kare ikon (>=64px) > dikey kapak > geniş banner (ortadan kırp) > küçük kare ikon."""
    lib = os.path.join(steam_root(), "appcache", "librarycache")
    cands = []
    d = os.path.join(lib, appid)
    if os.path.isdir(d):
        for dp, _dn, files in os.walk(d):
            cands += [os.path.join(dp, f) for f in files]
    try:
        cands += [os.path.join(lib, f) for f in os.listdir(lib) if f.startswith(appid + "_")]
    except OSError:
        pass
    best = None                                 # (öncelik, -alan, img, wide)
    for c in cands[:40]:
        low = c.lower()
        if not low.endswith((".jpg", ".jpeg", ".png")) or "logo" in os.path.basename(low):
            continue
        img = QImage(c)
        if img.isNull() or img.height() == 0:
            continue
        ratio = img.width() / img.height()
        if 0.9 <= ratio <= 1.1:
            pri, wide = (0 if min(img.width(), img.height()) >= 64 else 3), False
        elif 0.6 <= ratio <= 0.72:
            pri, wide = 1, False
        elif ratio >= 1.5 and not low.endswith(".png"):
            pri, wide = 2, True
        else:
            continue
        key = (pri, -img.width() * img.height())
        if best is None or key < best[0]:
            best = (key, img, wide)
    return _round_art(best[1], best[2]) if best else None


def url_icon_image(path):
    """.url dosyası: önce IconFile=, sonra Steam görseli. Bulunamazsa None (harf rozetine düşer)."""
    info = parse_url_file(path)
    icon = os.path.expandvars((info.get("iconfile") or "").strip('"'))
    if icon and os.path.isfile(icon):
        try:
            idx = int(info.get("iconindex") or 0)
        except ValueError:
            idx = 0
        img = extract_icon_image(icon, idx, 128)
        if img is not None:
            return _trim_icon(img)
    m = re.search(r"steam://(?:rungameid|run|launch)/(\d+)", info.get("url", ""), re.I)
    if m:
        return steam_art_image(m.group(1))
    return None


def monogram_image(label, size=128):
    """İkonu bulunamayan öğeler için renkli, yuvarlak köşeli harf rozeti (isme göre sabit renk)."""
    letter = next((ch for ch in label if ch.isalnum()), "?").upper()
    col = QColor(_MONO_COLORS[zlib.crc32(label.encode("utf-8", "ignore")) % len(_MONO_COLORS)])
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
    g = QLinearGradient(0, 0, 0, size)
    g.setColorAt(0, col.lighter(112))
    g.setColorAt(1, col.darker(118))
    p.setPen(Qt.NoPen)
    p.setBrush(g)
    pad = size * 0.06
    p.drawRoundedRect(QRectF(pad, pad, size - 2 * pad, size - 2 * pad), size * 0.24, size * 0.24)
    f = QFont()
    f.setBold(True)
    f.setPixelSize(int(size * 0.52))
    p.setFont(f)
    p.setPen(_c("bg"))
    p.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, letter)
    p.end()
    return img


BUILTIN_VIEWER = True                           # resimler kendi gezginimizde açılsın (ok tuşlarıyla klasörde gez)
VIEW_EXTS = {".jpg", ".jpeg", ".jfif", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
THUMBS = True                                  # resim/video dosyalarında gerçek önizleme göster
IMAGE_EXTS = {".jpg", ".jpeg", ".jfif", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
SHELL_THUMB_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v", ".flv", ".mpg", ".mpeg",
                    ".mts", ".m2ts", ".3gp", ".ts", ".heic", ".heif", ".avif"}
VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v", ".flv", ".mpg", ".mpeg",
              ".mts", ".m2ts", ".3gp", ".ts"}
AUDIO_EXTS = {".mp3", ".flac", ".ogg", ".wav", ".aac", ".m4a", ".wma", ".opus", ".aiff", ".ape"}
THUMB_EXTS = IMAGE_EXTS | SHELL_THUMB_EXTS


def _read_image_thumb(path, size):
    """Qt ile oku (webp dahil, Windows codec'ine bağlı değil); büyük resimleri küçük çözerek hızlı aç."""
    r = QImageReader(path)
    r.setAutoTransform(True)
    sz = r.size()
    if sz.isValid() and sz.width() > 0 and sz.height() > 0 and r.transformation() == QImageIOHandler.TransformationNone:
        k = size / min(sz.width(), sz.height())
        if k < 1:
            r.setScaledSize(QSize(max(1, round(sz.width() * k)), max(1, round(sz.height() * k))))
    img = r.read()
    return None if img.isNull() else img


def _cover_square(img, size=128):
    """Önizlemeyi ortadan kare kırp (ikon kutusunu doldursun), köşeleri yuvarla."""
    sc = img.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    sc = sc.copy((sc.width() - size) // 2, (sc.height() - size) // 2, size, size)
    out = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, size, size), size * 0.12, size * 0.12)
    p.setClipPath(clip)
    p.drawImage(0, 0, sc)
    p.end()
    return out


def make_thumb_image(path, size=128):
    """Resim ve video için önizleme (QImage) ya da None. Arka plan iş parçacığında çalışır."""
    ext = os.path.splitext(path)[1].lower()
    img = None
    if ext in IMAGE_EXTS:
        img = _read_image_thumb(path, size)
    if img is None and ext in THUMB_EXTS:
        img = shell_image(path, size, thumb=True)       # video / heic: Explorer'ın kendi önizlemesi
    return _cover_square(img, size) if img is not None and not img.isNull() else None


THUMB_DIR = os.path.join(DATA_DIR, "thumbs")
THUMB_KEEP = 3000                                  # diskte en fazla bu kadar önizleme (eskiler silinir)


def _thumb_file(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = hashlib.md5(f"{os.path.normcase(path)}|{st.st_mtime_ns}|{st.st_size}".encode("utf-8", "ignore")).hexdigest()
    return os.path.join(THUMB_DIR, key + ".png")


def thumb_cache_get(path):
    """Daha önce üretilmiş önizleme varsa anında (≈1 ms) döndür; dosya değiştiyse anahtar da değişir."""
    f = _thumb_file(path)
    if f and os.path.exists(f):
        img = QImage(f)
        if not img.isNull():
            return img
    return None


def thumb_cache_put(path, img):
    f = _thumb_file(path)
    if f:
        try:
            os.makedirs(THUMB_DIR, exist_ok=True)
            img.save(f, "PNG")
        except Exception:
            pass


def _prune_thumbs():
    try:
        files = [e for e in os.scandir(THUMB_DIR) if e.name.endswith(".png")]
        if len(files) > THUMB_KEEP:
            files.sort(key=lambda e: e.stat().st_mtime)
            for e in files[:len(files) - THUMB_KEEP + 500]:
                os.remove(e.path)
    except OSError:
        pass


class ThumbWorker(QObject):
    """Önizlemeleri arka planda üretir. Öncelikli kuyruk: ekrandaki satırlar önce, sonra yakınlar,
    en son (boş zamanda) klasörün geri kalanı. Qt resim çözme GIL'i bıraktığı için çok çekirdek işe yarar."""
    ready = Signal(str, QImage)

    def __init__(self):
        super().__init__()
        self.gen = 0
        self._seq = 0
        self._q = queue.PriorityQueue()
        for _ in range(min(4, max(2, (os.cpu_count() or 2) - 1))):
            threading.Thread(target=self._run, daemon=True).start()
        threading.Thread(target=_prune_thumbs, daemon=True).start()

    def request(self, path, prio=0):
        self._seq += 1
        self._q.put((prio, self._seq, path, self.gen))

    def _run(self):
        try:
            ole32.CoInitializeEx(None, 2)               # bu iş parçacığı için COM (STA)
            kernel32.SetThreadPriority(kernel32.GetCurrentThread(), -1)   # arayüzü yavaşlatma
        except Exception:
            pass
        while True:
            _prio, _n, path, gen = self._q.get()
            if gen != self.gen:                         # liste kaydı/değişti, bu istek eskidi
                continue
            img = None
            try:
                img = thumb_cache_get(path)
                if img is None:
                    img = make_thumb_image(path)
                    if img is not None:
                        thumb_cache_put(path, img)
            except Exception:
                traceback.print_exc()
            self.ready.emit(path, img if img is not None else QImage())


def _trim_icon(img):
    """Tüm ikonları aynı boyda göster: şeffaf boşluğu, zayıf gölgeyi ve Windows'un küçük ikonların
    etrafına çizdiği çerçeveyi kırpıp içeriği kareye ortala (küçük exe/oyun ikonları kutuyu doldurur)."""
    try:
        im = img.convertToFormat(QImage.Format_ARGB32)       # bayt sırası: B G R A
        w, h = im.width(), im.height()
        if w < 16 or h < 16:
            return img
        data, bpl = bytes(im.constBits()), im.bytesPerLine()

        def bbox(x0, y0, x1, y1, thr=8):
            top = bottom = None
            left, right = w, -1
            for y in range(y0, y1):
                row = data[y * bpl + x0 * 4 + 3: y * bpl + x1 * 4: 4]
                xs = [i for i, a in enumerate(row) if a > thr]
                if xs:
                    if top is None:
                        top = y
                    bottom = y
                    left, right = min(left, x0 + xs[0]), max(right, x0 + xs[-1])
            return None if top is None else (left, top, right + 1, bottom + 1)

        def frac_opaque(pts):
            return sum(1 for x, y in pts if data[y * bpl + x * 4 + 3] > 40) / len(pts)

        def ring(l, t, r, b):
            return ([(x, t) for x in range(l, r)] + [(x, b - 1) for x in range(l, r)]
                    + [(l, y) for y in range(t, b)] + [(r - 1, y) for y in range(t, b)])

        M = 6                                                  # çerçeve + gölge kalınlığı payı

        def is_frame(l, t, r, b):
            """Kenarda neredeyse sürekli bir çizgi var, hemen içinde ise boşluk: çerçeve."""
            if r - l < 4 * M or b - t < 4 * M:
                return False
            return frac_opaque(ring(l, t, r, b)) >= 0.75 and frac_opaque(ring(l + M, t + M, r - M, b - M)) <= 0.4

        box = bbox(0, 0, w, h)
        if box is None:
            return img
        for _ in range(2):
            if not is_frame(*box):
                break
            nb = bbox(box[0] + M, box[1] + M, box[2] - M, box[3] - M)
            if nb is None:
                break
            box = nb
        l, t, r, b = box
        bw, bh = r - l, b - t
        if bw >= w * 0.87 and bh >= h * 0.87:
            return img                                         # zaten kareyi dolduruyor
        s = max(bw, bh)                                        # içeriği kareye ortala
        out = QImage(s, s, QImage.Format_ARGB32_Premultiplied)
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.drawImage((s - bw) // 2, (s - bh) // 2, img.copy(l, t, bw, bh))
        p.end()
        return out
    except Exception:
        traceback.print_exc()
        return img


def icon_image_for(path, label):
    """Bir yol için en iyi ikon görüntüsü (QImage) ya da None."""
    try:
        if path.lower().endswith(".url"):
            img = url_icon_image(path)
            return img if img is not None else monogram_image(label)
        if path.lower().endswith(".exe"):
            img = extract_icon_image(path, 0, 256)
            if img is not None and not img.isNull():
                return _trim_icon(img)
        img = shell_image(path, 128)
        if img is None:
            img = shell_icon(path)
        return _trim_icon(img) if img is not None else None
    except Exception:
        traceback.print_exc()
        return None


def make_qicon(img, dpr=1.0, sizes=None):
    """Hedef boyutlara (liste/kart) baştan, yumuşak küçültülmüş pikseller: çizerken yeniden
    ölçeklenmez, bu yüzden keskin ve bulanık değil."""
    ic = QIcon()
    for logical in (sizes or (ICON_LIST_PX, ICON_PX)):
        phys = max(1, round(logical * dpr))
        pm = QPixmap.fromImage(img.scaled(phys, phys, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        pm.setDevicePixelRatio(dpr)
        ic.addPixmap(pm)
    return ic


def trim_memory():
    """Python çöpünü topla ve kullanılmayan sayfaları işletim sistemine geri ver
    (Görev Yöneticisi'ndeki RAM düşer; panel açılınca gereken sayfalar kendiliğinden geri gelir)."""
    try:
        import gc
        gc.collect()
        kernel32.K32EmptyWorkingSet(kernel32.GetCurrentProcess())
    except Exception:
        traceback.print_exc()


_MUTEX = None


def single_instance():
    """Aynı anda ikinci bir kopya çalışmasın (iki kanca = çift tetikleme)."""
    global _MUTEX
    _MUTEX = kernel32.CreateMutexW(None, False, "Local\\DesktopPanel_WinSpace_v2")
    return ctypes.get_last_error() != ERROR_ALREADY_EXISTS


def hwnd_of(widget):
    try:
        return int(widget.winId())
    except Exception:
        return 0


def foreground_hwnd():
    try:
        return user32.GetForegroundWindow() or 0
    except Exception:
        return 0


def force_foreground(hwnd):
    """Windows arka plan işlemlerinin odak çalmasını engeller; bu yüzden panel açılsa bile
    yazı yazılamıyordu. Mevcut ön plan penceresinin girişine bağlanıp odağı alıyoruz."""
    if not hwnd:
        return
    try:
        fg = user32.GetForegroundWindow()
        cur = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = False
        if fg_tid and fg_tid != cur:
            attached = bool(user32.AttachThreadInput(fg_tid, cur, True))
        try:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(fg_tid, cur, False)
    except Exception:
        traceback.print_exc()


def _async(fn, *args):
    """Kanca geri çağrısının içinde tuş enjekte etmek kilitlenme riski taşır; ayrı iş parçacığında yap."""
    threading.Thread(target=fn, args=args, daemon=True).start()


def _cancel_start_menu():
    """Win tuşu bırakılınca Başlat menüsü açılmasın diye sahte bir tuş gönder."""
    user32.keybd_event(0xFF, 0, 0, 0)
    user32.keybd_event(0xFF, 0, KEYEVENTF_KEYUP, 0)


def _fake_win_release(vk):
    """Win fiziksel olarak basılı olsa da sisteme 'bırakıldı' de: panelde hızlıca yazarken
    Win+M / Win+E gibi kısayollar tetiklenmesin. Başlat menüsü açılmasın diye önce sahte tuş."""
    _cancel_start_menu()
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)


# ------------------------------------------------- Win+Space klavye kancası
class WinSpaceHook(QObject):
    triggered = Signal()

    def __init__(self):
        super().__init__()
        self._win = False
        self._win_vk = VK_LWIN
        self._used = False
        self._space_down = False
        self._suppress = False      # Win'i sistemden gizliyoruz (gerçek Win hâlâ basılı)
        self._t_trigger = 0.0
        self._hook = None
        self._proc = HOOKPROC(self._callback)  # referansı tut (GC silmesin)
        threading.Thread(target=self._run, daemon=True, name="winspace-hook").start()

    def _next(self, n_code, w_param, l_param):
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    def _callback(self, n_code, w_param, l_param):
        try:
            return self._handle(n_code, w_param, l_param)
        except Exception:
            traceback.print_exc()
            return self._next(n_code, w_param, l_param)

    def _win_really_down(self):
        if self._suppress and time.time() - self._t_trigger < 20:
            return True
        return bool(user32.GetAsyncKeyState(self._win_vk) & 0x8000)

    def _handle(self, n_code, w_param, l_param):
        if n_code != 0:
            return self._next(n_code, w_param, l_param)
        kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
        if kb.flags & LLKHF_INJECTED:
            return self._next(n_code, w_param, l_param)

        vk = kb.vkCode
        down = w_param in (WM_KEYDOWN, WM_SYSKEYDOWN)
        up = w_param in (WM_KEYUP, WM_SYSKEYUP)

        if self._suppress and time.time() - self._t_trigger > 20:
            self._suppress = False  # takılı kalmış olabilir (kilit ekranı vb.)

        if vk in (VK_LWIN, VK_RWIN):
            if down:
                if self._suppress:
                    return 1        # tuş tekrarını ve sahte bırakma sonrası basışı yut
                self._win = True
                self._win_vk = vk
            elif up:
                self._win = False
                if self._suppress:
                    self._suppress = False
                    self._used = False
                    return 1        # sistem zaten 'bırakıldı' sandı
                if self._used:
                    self._used = False
                    _async(_cancel_start_menu)
        elif vk == VK_SPACE:
            if self._win and not self._suppress and not self._win_really_down():
                self._win = False   # Win bırakma olayı kaçmış (Win+L vb.), boşuna yutma
            if down and self._win:
                if not self._space_down:  # tuş tekrarını yoksay
                    self._space_down = True
                    self._used = True
                    print("Win+Space yakalandi", flush=True)
                    self.triggered.emit()
                    if TYPE_WHILE_WIN_HELD and not self._suppress:
                        self._suppress = True
                        self._t_trigger = time.time()
                        _async(_fake_win_release, self._win_vk)
                return 1            # Windows'un dil değiştirmesini engelle
            if up and self._space_down:
                self._space_down = False
                return 1
        return self._next(n_code, w_param, l_param)

    def _install(self):
        h = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc,
                                     kernel32.GetModuleHandleW(None), 0)
        if not h:
            print("HATA: klavye kancasi kurulamadi, kod:", ctypes.get_last_error(), flush=True)
        return h

    def _run(self):
        self._hook = self._install()
        if not self._hook:
            return
        print("Klavye kancasi kuruldu. Win+Space bekleniyor...", flush=True)
        # Windows, geç cevap veren kancayı sessizce siler. 20 sn'de bir yeniden kur (bekçi).
        user32.SetTimer(None, 0, 20000, None)
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_TIMER:
                new = self._install()
                if new:
                    old, self._hook = self._hook, new
                    if old:
                        user32.UnhookWindowsHookEx(old)
                continue
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))


# --------------------------------------------------- küçük yardımcılar (disk)
def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path, data):
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        traceback.print_exc()


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "DesktopPanel"


def _run_command():
    if _FROZEN:                       # exe ise doğrudan kendisi
        return f'"{sys.executable}"'
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        cand = exe[:-len("python.exe")] + "pythonw.exe"
        if os.path.exists(cand):
            exe = cand
    return f'"{exe}" "{os.path.abspath(__file__)}"'


def autostart_enabled():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
            return True
    except Exception:
        return False


def set_autostart(on):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, _run_command())
            else:
                try:
                    winreg.DeleteValue(k, RUN_NAME)
                except FileNotFoundError:
                    pass
    except Exception:
        traceback.print_exc()


# ------------------------------------------------------- yer imleri (arka plan)
# Hızlı erişim, Bu bilgisayar ve Ağ/Linux/MEGA gibi kök öğeleri bir kez okunur,
# bellekte tutulur. Arama sırasında hiçbir klasörün içine bakılmaz.
PS_SCRIPT = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$sh = New-Object -ComObject Shell.Application
function Dump($ns, $src) {
  if ($null -eq $ns) { return }
  foreach ($i in $ns.Items()) {
    [pscustomobject]@{ n = $i.Name; p = $i.Path; f = [bool]$i.IsFolder; fs = [bool]$i.IsFileSystem; s = $src }
  }
}
$all = @()
$all += Dump $sh.Namespace(17) 'pc'
$all += Dump $sh.Namespace(0) 'root'
ConvertTo-Json -InputObject @($all) -Compress
"""

_TR = str.maketrans("ığüşöç", "igusoc")
_DRIVE = re.compile(r"^[A-Za-z]:\\?$")
_WORDS = re.compile(r"[\s._\-()\[\]]+")


def _norm(s):
    """Küçük harf + Türkçe karakterleri sadeleştir (linux = LİNUX, masaustu = masaüstü)."""
    return s.replace("İ", "i").replace("I", "ı").lower().translate(_TR)


def _natural(s):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s.lower())]


class Row:
    """Arama satırı. __slots__ sayesinde sözlükten çok daha az RAM; r["path"] yazımı aynen çalışır."""
    __slots__ = ("label", "norm", "path", "nav", "sub", "src", "real", "isdir")

    def __init__(self, label, norm, path, nav, sub, src, real, isdir):
        self.label, self.norm, self.path, self.nav = label, norm, path, nav
        self.sub, self.src, self.real, self.isdir = sub, src, real, isdir

    def __getitem__(self, k):
        return getattr(self, k)


def make_row(label, path, nav, sub, src, real, isdir):
    norm = _norm(label)
    if norm == label:
        norm = label                      # aynı string nesnesini paylaş
    return Row(label, norm, path, nav, sys.intern(sub), sys.intern(src), real, isdir)


def load_places():
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", PS_SCRIPT],
            capture_output=True, timeout=40, creationflags=0x08000000)
        data = json.loads(out.stdout.decode("utf-8-sig", "replace") or "[]")
    except Exception as e:
        print("Yer imleri okunamadi:", e, flush=True)
        return None
    return _clean_places(data)


def _clean_places(data):
    if isinstance(data, dict):
        data = [data]
    places, seen = [], set()
    for d in data or []:
        if not isinstance(d, dict):
            continue
        src = d.get("s")
        if src == "qa":
            continue  # Hızlı erişim artık yok (eski önbellekte kalmış olabilir)
        if src == "root" and d.get("fs"):
            continue  # masaüstündeki gerçek dosyalar zaten listeleniyor
        name = (d.get("n") or "").strip()
        path = (d.get("p") or "").strip()
        key = (src, path.lower())
        if not name or not path or key in seen:
            continue
        seen.add(key)
        places.append({"n": name, "p": path, "f": bool(d.get("f")),
                       "fs": bool(d.get("fs")), "s": src})
    return places


def _place_row(pl):
    p = pl["p"]
    real = pl["fs"] and not p.startswith("\\\\")
    if _DRIVE.match(p):
        sub = "Sürücü"
    elif pl["s"] == "root":
        sub = "Yer"
    else:
        sub = "Klasör" if pl["f"] else "Dosya"
    src = {"pc": "Bu bilgisayar"}.get(pl["s"], "Yer")
    return make_row(pl["n"], p, real and pl["f"], sub, src, real, pl["f"])


def scan_start_menu():
    rows, seen = [], set()
    for base in (os.path.join(os.environ.get("ProgramData", ""), r"Microsoft\Windows\Start Menu\Programs"),
                 os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs")):
        if not os.path.isdir(base):
            continue
        for dp, _dn, files in os.walk(base):
            for f in files:
                b, ext = os.path.splitext(f)
                key = b.lower()
                if ext.lower() != ".lnk" or key in seen or "uninstall" in key or "kaldır" in key:
                    continue
                seen.add(key)
                rows.append(make_row(b, os.path.join(dp, f), False, "Uygulama", "Uygulama", True, False))
    return rows


def _entry_row(name, folder, isdir, src):
    base, ext = os.path.splitext(name)
    if ext.lower() in (".lnk", ".url"):
        label, sub = base, "Kısayol"
    elif isdir:
        label, sub = name, "Klasör"
    else:
        label, sub = name, (ext[1:].upper() if ext else "Dosya")
    return make_row(label, os.path.join(folder, name), isdir, sub, src, True, isdir)


_SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv", "site-packages", ".idea", ".vscode"}


def scan_tree(roots, max_depth=6, limit=40000):
    """Masaüstü klasörlerinin içindekileri de dizinle (arka planda), böylece klasöre girmeden aranır.
    Sadece masaüstü ağacı taranır; sürücülerin tamamı değil."""
    rows = []
    todo = [(r, 0, r) for r in roots]
    while todo and len(rows) < limit:
        folder, depth, root = todo.pop()
        rel = os.path.relpath(folder, root)
        where = "Masaüstü" if rel == "." else rel.replace(os.sep, " › ")
        try:
            it = os.scandir(folder)
        except OSError:
            continue
        with it:
            for e in it:
                name = e.name
                if name.lower() == "desktop.ini":
                    continue
                try:
                    attrs = getattr(e.stat(follow_symlinks=False), "st_file_attributes", 0)
                    if attrs & 0x6:
                        continue
                    isdir = e.is_dir()
                except OSError:
                    continue
                rows.append(_entry_row(name, folder, isdir, where))
                if isdir and depth < max_depth and not attrs & 0x400 and name.lower() not in _SKIP_DIRS:   # 0x400: bağlantı noktası (döngü olmasın)
                    todo.append((os.path.join(folder, name), depth + 1, root))
    return rows


def scan_folder(folder, src):
    """Tek bir klasörün satırları (içine inmez). scandir olduğu için hızlı."""
    out = []
    try:
        with os.scandir(folder) as it:
            for e in it:
                name = e.name
                if name.lower() == "desktop.ini":
                    continue
                try:
                    attrs = getattr(e.stat(follow_symlinks=False), "st_file_attributes", 0)
                    if attrs & 0x6:        # gizli / sistem
                        continue
                    isdir = e.is_dir()
                except OSError:
                    continue
                out.append(_entry_row(name, folder, isdir, src))
    except OSError as e:
        print("Klasör okunamadı:", folder, e, flush=True)
        return out, True
    out.sort(key=lambda r: (not r["isdir"], _natural(r["label"])))
    return out, False


def match_tier(norm_label, tokens):
    """None = eşleşmedi; küçük sayı = daha iyi eşleşme (0 baştan, 1 kelime başı, 2 içinde)."""
    for t in tokens:
        if t not in norm_label:
            return None
    first = tokens[0]
    if norm_label.startswith(first):
        return 0
    for w in _WORDS.split(norm_label):
        if w.startswith(first):
            return 1
    return 2


def fix_path(path):
    """C:/a/b\\c gibi karışık yolları düzelt (yanlış olursa Explorer 'Belgeler'e düşer,
    Fotoğraflar da aynı klasördeki diğer resimleri bulamaz)."""
    return path if path.startswith("::") else os.path.normpath(path)


def launch(path):
    path = fix_path(path)
    os.startfile("shell:" + path if path.startswith("::") else path)


def reveal(path, isdir, select=False):
    """isdir ve select=False: klasörün İÇİNİ aç. Aksi halde klasörü/dosyayı bulunduğu yerde seçili göster."""
    path = fix_path(path)
    if isdir and not select:
        subprocess.Popen(f'explorer "{path}"')
    else:
        subprocess.Popen(f'explorer /select,"{path}"')


# ----------------------------------------------------------- satır çizimi
ROW_H = 88
ROLE_PATH = Qt.UserRole
ROLE_KIND = Qt.UserRole + 1   # "header" | "up" | "item"
ROLE_NAV = Qt.UserRole + 2    # panel içinde klasöre girilebilir mi
ROLE_SUB = Qt.UserRole + 3    # sağdaki gri küçük yazı
ROLE_REAL = Qt.UserRole + 4   # gerçek dosya sistemi yolu mu
ROLE_ISDIR = Qt.UserRole + 5


def _draw_icon(painter, icon, rect, dpr):
    if not isinstance(icon, QIcon) or icon.isNull():
        return
    pm = icon.pixmap(rect.size(), dpr)
    if pm.isNull():
        return
    r = pm.devicePixelRatio() or 1.0
    w, h = pm.width() / r, pm.height() / r
    painter.drawPixmap(QRectF(rect.x() + (rect.width() - w) / 2, rect.y() + (rect.height() - h) / 2, w, h),
                       pm, QRectF(pm.rect()))


class RowDelegate(QStyledItemDelegate):
    grid = True

    def sizeHint(self, option, index):
        header = index.data(ROLE_KIND) == "header"
        if self.grid:
            return QSize(HEADER_W, 30) if header else QSize(TILE_W, TILE_H)
        return QSize(0, 34 if header else ROW_H)

    @staticmethod
    def _colors(_selected=False):
        return _c("fg"), _c("dim")

    @staticmethod
    def _dpr(option):
        w = option.widget
        return w.devicePixelRatioF() if w is not None else 1.0

    def _paint_tile(self, painter, option, index):
        box = option.rect.adjusted(2, 2, -2, -2)
        selected = bool(option.state & QStyle.State_Selected)
        painter.setPen(Qt.NoPen)
        painter.setBrush(Qt.NoBrush)
        if selected:
            painter.setPen(QPen(_c("fg"), 1.0))
        painter.drawRoundedRect(box, 10, 10)
        ic = QRect(box.x() + (box.width() - ICON_PX) // 2, box.y() + 9, ICON_PX, ICON_PX)
        _draw_icon(painter, index.data(Qt.DecorationRole), ic, self._dpr(option))
        f = QFont(option.font)
        f.setPointSizeF(9)
        painter.setFont(f)
        label = str(index.data(Qt.DisplayRole))
        text = painter.fontMetrics().elidedText(label, Qt.ElideRight, (box.width() - 8) * 2 - 12)
        tr = QRect(box.x() + 4, ic.bottom() + 6, box.width() - 8, box.bottom() - ic.bottom() - 8)
        painter.setPen(self._colors(selected)[0])
        painter.drawText(tr, Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, text)

    def paint(self, painter, option, index):
        # Qt'nin kendi selection/focus boyamasını tamamen kapat;
        # vurguyu GlideList.paintEvent kendisi çiziyor.
        option = option.__class__(option)
        option.state &= ~(QStyle.State_Selected | QStyle.State_HasFocus)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.TextAntialiasing)
        try:
            r = option.rect
            if index.data(ROLE_KIND) == "header":
                f = QFont(option.font)
                f.setPointSizeF(9)
                f.setBold(True)
                painter.setFont(f)
                painter.setPen(_c("dim"))
                painter.drawText(r.adjusted(14, 10, -8, 0), Qt.AlignLeft | Qt.AlignVCenter,
                                 str(index.data(Qt.DisplayRole)))
                return
            if self.grid:
                self._paint_tile(painter, option, index)
                return

            box = r.adjusted(4, 2, -4, -2)
            selected = bool(option.state & QStyle.State_Selected)
            fg, dim = self._colors(selected)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(box, 10, 10)

            ix = box.x() + 14
            _draw_icon(painter, index.data(Qt.DecorationRole),
                       QRect(ix, box.y() + (box.height() - ICON_LIST_PX) // 2, ICON_LIST_PX, ICON_LIST_PX),
                       self._dpr(option))

            sub = index.data(ROLE_SUB) or ""
            f_sub = QFont(option.font)
            f_sub.setPointSizeF(10.5)
            sub = QFontMetrics(f_sub).elidedText(sub, Qt.ElideLeft, 220)   # uzun klasör yolu kısalsın
            sub_w = QFontMetrics(f_sub).horizontalAdvance(sub) + 10 if sub else 0

            f_txt = QFont(option.font)
            f_txt.setPointSizeF(14)
            painter.setFont(f_txt)
            tx = ix + ICON_LIST_PX + 16
            text_rect = QRect(tx, box.y(), box.right() - tx - sub_w - 12, box.height())
            text = painter.fontMetrics().elidedText(str(index.data(Qt.DisplayRole)),
                                                    Qt.ElideRight, max(10, text_rect.width()))
            painter.setPen(fg)
            painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, text)

            if sub:
                painter.setFont(f_sub)
                painter.setPen(dim)
                painter.drawText(QRect(box.right() - sub_w - 10, box.y(), sub_w, box.height()),
                                 Qt.AlignVCenter | Qt.AlignRight, sub)
        finally:
            painter.restore()


# ------------------------------------------- kayan vurgulu, yumuşak kaydırmalı liste
class GlideList(QListWidget):
    """Seçili öğenin vurgusu bir kartın üstünden ötekine kayar; tekerlek ve ok tuşlarıyla
    kaydırma da animasyonlu (ani sıçrama yok)."""

    def __init__(self):
        super().__init__()
        self.hl_margin = (2, 2)
        self.hl_radius = 12
        self._hl = None            # şu an çizilen vurgu (içerik koordinatları)
        self._hl_target = None
        self._snap = True
        self._hl_anim = QVariantAnimation(self)
        self._hl_anim.setDuration(max(1, GLIDE_MS))
        self._hl_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._hl_anim.valueChanged.connect(self._on_hl)
        self._sc_target = 0.0
        self._sc_pos = 0.0
        self._sc_t = 0.0
        self._sc_timer = QTimer(self)
        self._sc_timer.setTimerType(Qt.PreciseTimer)
        self._sc_timer.setInterval(8)          # ~120 kare/sn, ekran daha yavaşsa kare atlar
        self._sc_timer.timeout.connect(self._sc_tick)

    def snap(self):
        """Liste yeniden kurulunca vurgu animasyonsuz yerine otursun."""
        self._snap = True
        self._hl_anim.stop()
        self._sc_timer.stop()

    def _on_hl(self, v):
        self._hl = v
        self.viewport().update()

    def _scroll_to(self, value):
        sb = self.verticalScrollBar()
        self._sc_target = float(max(sb.minimum(), min(sb.maximum(), value)))
        if not self._sc_timer.isActive():
            self._sc_pos = float(sb.value())
            self._sc_t = time.perf_counter()
            self._sc_timer.start()

    def _sc_tick(self):
        """Her karede hedefe üstel yaklaş: art arda tekerlek çentikleri sıçramadan birleşir."""
        import math
        now = time.perf_counter()
        dt, self._sc_t = now - self._sc_t, now
        k = 1.0 - math.exp(-dt / (SCROLL_MS / 1000.0 / 4.0))
        d = self._sc_target - self._sc_pos
        if abs(d) < 0.5:
            self._sc_pos = self._sc_target
            self._sc_timer.stop()
        else:
            self._sc_pos += d * k
        self.verticalScrollBar().setValue(int(round(self._sc_pos)))

    def wheelEvent(self, e):
        sb = self.verticalScrollBar()
        base = self._sc_target if self._sc_timer.isActive() else sb.value()
        px = e.pixelDelta().y()
        if px:                                  # hassas touchpad
            self._scroll_to(base - px)
        else:
            dy = e.angleDelta().y()
            if not dy:
                return super().wheelEvent(e)
            self._scroll_to(base - dy / 120.0 * WHEEL_PX)
        e.accept()

    def scrollTo(self, index, hint=QAbstractItemView.EnsureVisible):
        sb = self.verticalScrollBar()
        before = sb.value()
        super().scrollTo(index, hint)
        after = sb.value()
        if after != before:            # hedefi hesaplattık, şimdi oraya kayarak git
            sb.setValue(before)
            self._scroll_to(after)

    def paintEvent(self, e):
        idx = self.currentIndex()
        it = self.currentItem()
        sb = self.verticalScrollBar()
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.Antialiasing)
        if idx.isValid() and it is not None and (it.flags() & Qt.ItemIsSelectable):
            mx, my = self.hl_margin
            vr = self.visualRect(idx)
            if not vr.isNull():
                r = QRectF(vr).adjusted(mx, my, -mx, -my).translated(0, sb.value())
                if self._hl is None or self._snap or GLIDE_MS <= 0:
                    self._hl_anim.stop()
                    self._hl = self._hl_target = r
                    self._snap = False
                elif r != self._hl_target:
                    self._hl_target = r
                    self._hl_anim.stop()
                    self._hl_anim.setStartValue(self._hl)
                    self._hl_anim.setEndValue(r)
                    self._hl_anim.start()
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(_c("sel_bg"), 1.0))
                p.drawRoundedRect(QRectF(self._hl).translated(0, -sb.value()),
                                  self.hl_radius, self.hl_radius)
        else:
            self._hl = None
        p.end()
        super().paintEvent(e)


# ------------------------------------------------------------------ panel
class Panel(QWidget):
    places_loaded = Signal()
    video_done    = Signal(dict)   # VLC kapandığında thread'den güvenli tetikle

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setObjectName("panel")
        self.resize(PANEL_SIZE[0] + 2 * MARGIN, PANEL_SIZE[1] + 2 * MARGIN)
        self.icons = QFileIconProvider()
        self._ph_dir = self.icons.icon(QFileIconProvider.Folder)
        self._ph_file = self.icons.icon(QFileIconProvider.File)
        scr = QGuiApplication.primaryScreen()
        self._dpr = scr.devicePixelRatio() if scr else 1.0

        self.stack = []                  # boşsa kökteyiz
        self.places = _clean_places(_read_json(CACHE_FILE, []))   # son bilinen yerler (anında açılış)
        self.place_rows = [_place_row(p) for p in self.places]
        self.app_rows = []
        self.index_rows = []             # masaüstü klasörlerinin içindekiler (arama için)
        self._indexing = False
        self._index_t = 0.0
        self.usage = _read_json(USAGE_FILE, {})
        self._entries = []               # geçerli klasörün (ya da masaüstünün) satırları
        self._icon_cache = OrderedDict()   # en çok ICON_CACHE_MAX ikon (RAM sınırı)
        self._pending = deque()          # ikonu sonra yüklenecek (item, row)
        self._loading = False
        self._last_load = 0.0
        self._shown_at = 0.0
        self._menu_open = False
        self._label = ""
        self.places_loaded.connect(lambda: self.apply_filter(keep_path=self._current_path()))

        self._thumbs = ThumbWorker()
        self._thumbs.ready.connect(self._on_thumb)
        self._thumb_done, self._thumb_inflight = set(), set()
        self._by_path = {}                       # yol -> liste öğesi (önizleme gelince hızlı bul)
        self._ext_icons = {}                     # uzantı -> ikon (aynı türdeki dosyalar ortak ikon kullanır)
        self._thumb_timer = QTimer(self)
        self._thumb_timer.setSingleShot(True)
        self._thumb_timer.timeout.connect(self._queue_visible_thumbs)
        self._icon_timer = QTimer(self)
        self._icon_timer.setSingleShot(True)
        self._icon_timer.timeout.connect(self._load_icons)

        self._trim = QTimer(self)        # panel kapanınca bir süre sonra belleği küçült
        self._trim.setSingleShot(True)
        self._trim.setInterval(TRIM_AFTER_MS)
        self._trim.timeout.connect(lambda: None if self.isVisible() else trim_memory())

        self._watch = QTimer(self)       # odağı kaybedersek (Deactivate olayı gelmese bile) kapan
        self._watch.setInterval(400)
        self._watch.timeout.connect(self._check_focus)

        # açılış / kapanış: yukarı kayarak belirir, aşağı kayarak kaybolur
        self._home = QPoint(0, 0)
        self._closing = False
        self._a_pos = QPropertyAnimation(self, b"pos")
        self._a_op = QPropertyAnimation(self, b"windowOpacity")
        self._anim = QParallelAnimationGroup(self)
        self._anim.addAnimation(self._a_pos)
        self._anim.addAnimation(self._a_op)
        self._anim.finished.connect(self._anim_done)

        self.search = QLineEdit()
        self.search.setPlaceholderText("ara...")
        self.search.setMinimumHeight(34)
        self.search.textChanged.connect(lambda _t: self.apply_filter())
        self.search.installEventFilter(self)

        self.path_label = QLabel()
        self.list = GlideList()
        self.grid = VIEW_GRID
        self.delegate = RowDelegate(self.list)
        self.list.setItemDelegate(self.delegate)
        self.list.setSelectionMode(QListWidget.SingleSelection)
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.setDragEnabled(False)
        self._apply_view_mode()
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setMouseTracking(True)
        self.list.setFocusPolicy(Qt.NoFocus)              # odak hep arama kutusunda kalsın
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self.list.itemDoubleClicked.connect(lambda it: self.on_activate(it))
        self.list.verticalScrollBar().valueChanged.connect(lambda _v: self._on_scroll())
        self.list.viewport().installEventFilter(self)     # farenin geri tuşu için
        self.video_done.connect(self._open)               # thread'den güvenli panel aç

        lay = QVBoxLayout(self)
        lay.setContentsMargins(MARGIN + 14, MARGIN + 14, MARGIN + 14, MARGIN + 14)
        lay.setSpacing(8)
        self.inputbar = QFrame()                       # rofi'nin "inputbar"ı: [prompt] [giriş] [süzülen/toplam]
        self.inputbar.setObjectName("inputbar")
        self.inputbar.setMinimumHeight(44)
        hb = QHBoxLayout(self.inputbar)
        hb.setContentsMargins(14, 2, 14, 2)
        hb.setSpacing(8)
        self.prompt = QLabel("❯")
        self.prompt.setObjectName("prompt")
        self.count = QLabel("")
        self.count.setObjectName("count")
        # Video sırası butonu - sadece kuyruk dolunca görünür
        self.queue_btn = QLabel("▶ Aç")
        self.queue_btn.setObjectName("queue_btn")
        self.queue_btn.setCursor(Qt.PointingHandCursor)
        self.queue_btn.setVisible(False)
        self.queue_btn.mousePressEvent = lambda _e: self._play_queue()
        hb.addWidget(self.prompt)
        hb.addWidget(self.search, 1)
        hb.addWidget(self.queue_btn)
        hb.addWidget(self.count)
        lay.addWidget(self.inputbar)
        lay.addWidget(self.path_label)
        lay.addWidget(self.list, 1)
        self.setStyleSheet(_qss("""
            QFrame#inputbar { background:@input_bg@; border-radius:8px; }
            QLineEdit { background:transparent; border:none; color:@fg@; padding:4px 2px; font-size:16px;
                        selection-background-color:@sel_bg@; selection-color:@sel_fg@;
                        placeholder-text-color:@dim@; }
            QLabel { color:@dim@; font-size:12px; padding:0 4px; }
            QLabel#prompt { color:@prompt@; font-size:17px; font-weight:bold; padding:0; }
            QLabel#count { color:@dim@; font-size:13px; padding:0; }
            QLabel#queue_btn { color:@dim@; font-size:11px; padding:2px 8px;
                               border:1px solid @dim@; border-radius:6px; }
            QLabel#queue_btn[active="true"] { color:#3ddc84; border-color:#3ddc84; }
            QListWidget { background:transparent; border:none; outline:0; }
            QScrollBar:vertical { background:transparent; width:8px; margin:2px; }
            QScrollBar::handle:vertical { background:@scroll@; border-radius:3px; min-height:30px; }
            QScrollBar::handle:vertical:hover { background:@scroll_hover@; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background:transparent; }
            QMenu { background:@bg@; color:@fg@; border:1px solid @input_bg@; border-radius:8px; padding:4px; }
            QMenu::item { padding:7px 22px; border-radius:6px; }
            QMenu::item:selected { background:@sel_bg@; color:@sel_fg@; }
            QToolTip { background:@bg@; color:@fg@; border:1px solid @border@; padding:4px; }
        """))

    def _apply_view_mode(self):
        self.delegate.grid = self.grid
        if self.grid:
            self.list.setViewMode(QListView.IconMode)
            self.list.setMovement(QListView.Static)
            self.list.setResizeMode(QListView.Adjust)
            self.list.setWrapping(True)
            self.list.setSpacing(2)
            self.list.hl_margin, self.list.hl_radius = (2, 2), 12
        else:
            self.list.setViewMode(QListView.ListMode)
            self.list.setWrapping(False)
            self.list.setSpacing(0)
            self.list.hl_margin, self.list.hl_radius = (4, 2), 10
        self.list.setUniformItemSizes(False)

    def toggle_view(self):
        self.grid = not self.grid
        self._icon_cache.clear()               # ikonlar görünüm boyutuna göre üretiliyor
        self._ext_icons.clear()
        self._thumb_done.clear()
        self._apply_view_mode()
        self.apply_filter(keep_path=self._current_path())

    # --- QWidget'ın stylesheet arka planı çizmediği için panel zeminini kendimiz çiziyoruz
    #     (önceki sürümde pencere şeffaf kalıp yazılar masaüstünün üstünde süzülüyordu)
    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(MARGIN, MARGIN, -MARGIN, -MARGIN)
        p.setPen(Qt.NoPen)
        rad = THEME["radius"]
        for i in range(MARGIN - 3, 0, -1):          # yumuşak gölge
            p.setBrush(QColor(0, 0, 0, 4))
            p.drawRoundedRect(r.translated(0, 3).adjusted(-i, -i, i, i), rad + i, rad + i)
        p.setBrush(_c("bg"))
        p.setPen(QPen(_c("border"), 2))              # rofi'deki 2px renkli pencere çerçevesi
        p.drawRoundedRect(r.adjusted(1, 1, -1, -1), rad, rad)

    # --- yer imleri (arka planda, arayüzü bekletmez)
    def reload_places(self, force=False):
        if self._loading or (not force and time.time() - self._last_load < PLACES_TTL):
            return
        self._loading = True

        def work():
            try:
                pl = load_places()
                apps = scan_start_menu() if START_MENU_APPS else None
                changed = False
                if pl is not None:
                    self._last_load = time.time()
                    if pl != self.places:
                        self.places = pl
                        self.place_rows = [_place_row(p) for p in pl]
                        _write_json(CACHE_FILE, pl)
                        changed = True
                if apps is not None:
                    self.app_rows = apps
                    changed = True
                if changed:
                    self.places_loaded.emit()
            except Exception:
                traceback.print_exc()
            finally:
                self._loading = False

        threading.Thread(target=work, daemon=True).start()

    def reload_index(self, force=False):
        if self._indexing or (not force and time.time() - self._index_t < 60):
            return
        self._indexing = True

        def work():
            try:
                rows = scan_tree(ROOTS)
                self._index_t = time.time()
                old = self.index_rows
                if len(rows) != len(old) or any(a.path != b.path for a, b in zip(rows, old)):
                    self.index_rows = rows
                    self.places_loaded.emit()
            except Exception:
                traceback.print_exc()
            finally:
                self._indexing = False

        threading.Thread(target=work, daemon=True).start()

    # --- içerik
    def refresh(self, keep=None):
        """Geçerli klasörü diskten oku (yalnızca klasör değişince / F5)."""
        if self.stack:
            self._entries, failed = scan_folder(self.stack[-1], "Klasör")
            if failed:
                self.flash("Klasör okunamadı (erişim yok?)")
        else:
            self._entries = []
            for root in ROOTS:
                rows, _ = scan_folder(root, "Masaüstü")
                self._entries += rows
            self._entries.sort(key=lambda r: (not r["isdir"], _natural(r["label"])))
        self.apply_filter(keep_path=keep)

    def _ph(self, row):
        return self._ph_dir if row["isdir"] else self._ph_file

    def _real_icon(self, row):
        p = row["path"]
        ic = self._icon_cache.get(p)
        if ic is not None:
            return ic
        ext = os.path.splitext(p)[1].lower()
        share = row["real"] and not row["isdir"] and ext not in PER_FILE_ICON
        if share:                                  # aynı uzantı = aynı ikon: kabuğa bir kez sor
            ic = self._ext_icons.get(ext)
            if ic is not None:
                return ic
        unc = p.startswith("\\\\")
        if not unc:                       # ağ yollarında ikon sorgusu yavaş olabilir, atla
            img = icon_image_for(p, row["label"])
            ic = (make_qicon(img, self._dpr, (ICON_PX if self.grid else ICON_LIST_PX,))
                  if img is not None and not img.isNull() else None)
        if (ic is None or ic.isNull()) and row["real"] and not unc:
            try:
                ic = self.icons.icon(QFileInfo(p))
            except Exception:
                ic = None
        if ic is None or ic.isNull():
            n = _norm(row["label"])
            st = self.style()
            if unc or n in ("ag", "linux", "network"):
                ic = st.standardIcon(QStyle.SP_DriveNetIcon)
            elif n in ("bu bilgisayar", "this pc"):
                ic = st.standardIcon(QStyle.SP_ComputerIcon)
            else:
                ic = self._ph(row)
        if share:
            self._ext_icons[ext] = ic
            return ic
        self._icon_cache[p] = ic
        while ICON_CACHE_MAX and len(self._icon_cache) > ICON_CACHE_MAX:
            self._icon_cache.popitem(last=False)
        return ic

    def _load_icons(self):
        """Gerçek ikonları küçük dilimlerle yükle; arayüz takılmasın, liste anında görünsün."""
        t0 = time.perf_counter()
        while self._pending and time.perf_counter() - t0 < 0.012:
            it, row = self._pending.popleft()
            it.setIcon(self._real_icon(row))
        if self._pending:
            self._icon_timer.start(1)

    def _queue_visible_thumbs(self):
        """Resim/video satırları için önizleme iste: önce ekrandakiler, sonra yakınlar, sonra gerisi."""
        if not THUMBS or not self.isVisible():
            return
        vp = self.list.viewport().rect()
        near = vp.adjusted(0, -vp.height(), 0, vp.height())
        cands = []
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(ROLE_KIND) != "item" or it.data(ROLE_ISDIR) or not it.data(ROLE_REAL):
                continue
            p = it.data(ROLE_PATH)
            if (not p or p.startswith("\\\\") or os.path.splitext(p)[1].lower() not in THUMB_EXTS
                    or p in self._thumb_done or p in self._thumb_inflight):
                continue
            r = self.list.visualItemRect(it)
            prio = 0 if r.intersects(vp) else (1 if r.intersects(near) else 2)
            cands.append((prio, abs(r.center().y() - vp.center().y()), p))
        cands.sort()
        for prio, _d, p in cands[:300]:
            self._thumb_inflight.add(p)
            self._thumbs.request(p, prio)

    def _on_scroll(self):
        self._thumbs.gen += 1                    # kaydırıldı: eski (artık görünmeyen) istekleri iptal et
        self._thumb_inflight.clear()
        self._thumb_timer.start(40)

    def _on_thumb(self, path, img):
        self._thumb_inflight.discard(path)
        self._thumb_done.add(path)
        if img.isNull():
            return
        ic = make_qicon(img, self._dpr, (ICON_PX if self.grid else ICON_LIST_PX,))
        self._icon_cache[path] = ic
        it = self._by_path.get(path)
        if it is not None:
            it.setIcon(ic)

    def _add_header(self, text):
        it = QListWidgetItem(text)
        it.setData(ROLE_KIND, "header")
        it.setFlags(Qt.NoItemFlags)  # tıklanamaz, seçilemez
        self.list.addItem(it)

    def _add_row(self, row, show_source):
        ic = self._icon_cache.get(row["path"])
        if ic is not None:
            self._icon_cache.move_to_end(row["path"])
        lazy = ic is None
        if (lazy and THUMBS and self.list.count() < 12 and row["real"] and not row["isdir"]
                and os.path.splitext(row["path"])[1].lower() in THUMB_EXTS):
            t = thumb_cache_get(row["path"])        # ilk satırlar: önbellekteyse ilk çizimde hazır
            if t is not None:
                ic = make_qicon(t, self._dpr, (ICON_PX if self.grid else ICON_LIST_PX,))
                self._icon_cache[row["path"]] = ic
                self._thumb_done.add(row["path"])
                lazy = False
        if lazy:
            ic = self._ph(row)
        it = QListWidgetItem(ic, row["label"])
        it.setData(ROLE_PATH, row["path"])
        it.setData(ROLE_KIND, "item")
        it.setData(ROLE_NAV, row["nav"])
        it.setData(ROLE_REAL, row["real"])
        it.setData(ROLE_ISDIR, row["isdir"])
        it.setData(ROLE_SUB, row["src"] if show_source else row["sub"])
        it.setToolTip(row["path"])
        self.list.addItem(it)
        self._by_path[row["path"]] = it
        if lazy:
            self._pending.append((it, row))

    def _select_first(self):
        for i in range(self.list.count()):
            if self.list.item(i).flags() & Qt.ItemIsSelectable:
                self.list.setCurrentRow(i)
                break
        self.list.scrollToTop()

    def _select_path(self, path):
        if not path:
            return False
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(ROLE_KIND) == "item" and it.data(ROLE_PATH) == path:
                self.list.setCurrentRow(i)
                self.list.scrollToItem(it, QListWidget.PositionAtCenter)
                return True
        return False

    def _current_path(self):
        it = self.list.currentItem()
        return it.data(ROLE_PATH) if it and it.data(ROLE_KIND) == "item" else None

    @staticmethod
    def _dedupe(rows):
        seen, out = set(), []
        for r in rows:
            k = r.path
            if k not in seen:
                seen.add(k)
                out.append(r)
        return out

    def _rank(self, rows, tokens):
        scored = []
        for r in rows:
            t = match_tier(r["norm"], tokens)
            if t is not None:
                scored.append((t, -self.usage.get(r["path"], 0), len(r["label"]), r["norm"], r))
        scored.sort(key=lambda x: x[:4])
        return [x[4] for x in scored]

    def _set_label(self, text):
        self._label = text
        if self.stack and not self.search.text().strip():
            text = self.path_label.fontMetrics().elidedText(text, Qt.ElideLeft, self.width() - 80)
        self.path_label.setText(text)
        self.path_label.setVisible(bool(text))

    def flash(self, text, ms=2500):
        self.path_label.setText(text)
        self.path_label.setVisible(True)
        QTimer.singleShot(ms, lambda: self._set_label(self._label))

    def _update_prompt(self, shown, total):
        if self.stack:
            name = os.path.basename(self.stack[-1].rstrip("\\/")) or self.stack[-1]
            name = self.prompt.fontMetrics().elidedText(name, Qt.ElideMiddle, 170)
            self.prompt.setText(name + " ❯")
        else:
            self.prompt.setText("❯")
        self.count.setText(f"{shown}/{total}")

    def apply_filter(self, keep_path=None):
        """Bellekteki listeyi süz. Disk okumaz, o yüzden her tuşta anında çalışır."""
        tokens = _norm(self.search.text().strip()).split()
        shown = total = 0
        self.list.setUpdatesEnabled(False)
        try:
            self.list.snap()
            self._pending.clear()
            self.list.clear()
            self._by_path.clear()
            label = ""
            if self.stack:
                if tokens:
                    cur = os.path.normcase(self.stack[-1]) + os.sep
                    sub_rows = [r for r in self.index_rows if os.path.normcase(r["path"]).startswith(cur)]
                    pool = self._dedupe(self._entries + sub_rows)
                    ranked = self._rank(pool, tokens)
                    total, shown = len(pool), len(ranked)
                    for r in ranked[:MAX_RESULTS]:
                        self._add_row(r, True)
                    rows = []
                else:
                    rows = self._entries
                    total = shown = len(rows)
                    up = QListWidgetItem(self.icons.icon(QFileIconProvider.Folder), "..")
                    up.setData(ROLE_KIND, "up")
                    up.setData(ROLE_SUB, "Üst klasör")
                    self.list.addItem(up)
                    label = self.stack[-1]
                    if len(rows) > MAX_FOLDER_ROWS:
                        label += f"   (ilk {MAX_FOLDER_ROWS} öğe gösteriliyor, aramayı kullan)"
                for r in rows[:MAX_FOLDER_ROWS]:
                    self._add_row(r, False)
            elif tokens:
                pool = self._dedupe(self._entries + self.index_rows + self.place_rows + self.app_rows)
                ranked = self._rank(pool, tokens)
                total, shown = len(pool), len(ranked)
                for r in ranked[:MAX_RESULTS]:
                    self._add_row(r, True)
            else:
                by = {"pc": [], "root": []}
                for r, pl in zip(self.place_rows, self.places):
                    by.setdefault(pl["s"], []).append(r)
                for title, rows in (("Masaüstü", self._entries), ("Bu bilgisayar", by["pc"]),
                                    ("Diğer yerler", by["root"])):
                    if rows:
                        if self.grid:                 # kart görünümünde bölüm başlıkları, listede (rofi gibi) yok
                            self._add_header(title)
                        for r in rows:
                            self._add_row(r, not self.grid)
                        total += len(rows)
                shown = total
        finally:
            self.list.setUpdatesEnabled(True)
        self._set_label(label)
        self._update_prompt(shown, total)
        if not self._select_path(keep_path):
            self._select_first()
        if self._pending:
            self._icon_timer.start(0)
        self._thumbs.gen += 1                    # eski önizleme istekleri iptal
        self._thumb_inflight.clear()
        self._thumb_timer.start(0)

    # --- eylemler
    def _bump(self, path):
        self.usage[path] = min(self.usage.get(path, 0) + 1, 99)
        _write_json(USAGE_FILE, self.usage)

    def on_activate(self, item, explorer=False, select=False):
        kind = item.data(ROLE_KIND)
        p = item.data(ROLE_PATH)
        if kind == "up":
            self.go_up()
        elif kind == "item":
            real, isdir = item.data(ROLE_REAL), item.data(ROLE_ISDIR)
            try:
                if (explorer or select) and real:
                    reveal(p, isdir, select)
                elif item.data(ROLE_NAV):
                    self._enter(p)            # gerçek klasörlere panel içinde gir
                    self._clear_search()
                    self.refresh()
                    return
                elif os.path.splitext(p)[1].lower() in AUDIO_EXTS:
                    self._bump(p)
                    open_audio(p)            # panel kapanmaz, mini player açılır
                    return
                elif is_viewable(p):
                    self._bump(p)
                    resume = {"stack": list(self.stack), "query": self.search.text(), "orig": p}
                    self.dismiss()
                    # panel kapanınca gezgini aç; Esc ile kapanınca panel aynı klasörde/aramada,
                    # en son baktığın dosya seçili olarak geri gelir
                    QTimer.singleShot(80, lambda: open_viewer(
                        p, lambda last: self._open({**resume, "last": last})))
                    return
                else:
                    launch(p)                 # dosya / Ağ / Linux / MEGA: doğrudan aç
                self._bump(p)
                self.dismiss()
            except Exception as e:
                traceback.print_exc()
                self.flash(f"Açılamadı: {e}")

    def _play_queue(self):
        """Sıradaki videoları VLC'de aç; VLC kapanınca paneli son videoda geri getir."""
        global _VIDEO_QUEUE
        if not _VIDEO_QUEUE:
            return
        queue = list(_VIDEO_QUEUE)
        _VIDEO_QUEUE.clear()
        _refresh_queue_btn()
        resume = {"stack": list(self.stack), "query": self.search.text(),
                  "orig": queue[-1], "last": queue[-1]}
        self.dismiss()

        panel_ref = self   # thread closure için

        def _watch_proc():
            try:
                vlc_paths = [
                    r"C:\Program Files\VideoLAN\VLC\vlc.exe",
                    r"C:\Program Files (x86)\VideoLAN\VLC\vlc.exe",
                ]
                vlc = next((v for v in vlc_paths if os.path.exists(v)), None)
                if vlc:
                    proc = subprocess.Popen([vlc] + queue)
                    proc.wait()   # VLC kapanana kadar bekle
                else:
                    # VLC yok: ilk videoyu varsayılan oynatıcıda aç, 1 sn bekle
                    os.startfile(queue[0])
                    for path in queue[1:]:
                        time.sleep(0.3)
                        os.startfile(path)
                    time.sleep(1.5)
            except Exception:
                traceback.print_exc()
            # Signal ile main thread'e haber ver (thread'den QTimer güvensiz)
            panel_ref.video_done.emit(resume)

        threading.Thread(target=_watch_proc, daemon=True).start()

    def _enter(self, p):
        """Arama sonucundan iç içe bir klasöre girince '..' doğru üst klasöre götürsün."""
        norm = os.path.normcase(os.path.normpath(p))
        for root in ROOTS:
            nr = os.path.normcase(os.path.normpath(root))
            if norm.startswith(nr + os.sep):
                chain, cur = [], root
                for part in os.path.relpath(p, root).split(os.sep):
                    cur = os.path.join(cur, part)
                    chain.append(cur)
                self.stack = chain
                return
        if self.stack and norm.startswith(os.path.normcase(os.path.normpath(self.stack[-1])) + os.sep):
            self.stack.append(p)
        else:
            self.stack = [p]

    def _clear_search(self):
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)

    def go_back(self):
        """Geri: önce aramayı temizle, sonra bir üst klasöre çık."""
        if self.search.text():
            self._clear_search()
            self.apply_filter()
        else:
            self.go_up()

    def go_up(self):
        if self.stack:
            came_from = self.stack.pop()
            self._clear_search()
            self.refresh(keep=came_from)     # çıktığımız klasör seçili kalsın

    def _context_menu(self, pos):
        item = self.list.itemAt(pos)
        if not item or item.data(ROLE_KIND) != "item":
            return
        self.list.setCurrentItem(item)
        p, real, isdir = item.data(ROLE_PATH), item.data(ROLE_REAL), item.data(ROLE_ISDIR)
        menu = QMenu(self)
        a_open = menu.addAction("Aç")
        a_def = menu.addAction("Varsayılan uygulamayla aç") if real and is_viewable(p) else None
        a_exp = a_sel = a_copy = None
        if real:
            if isdir:
                a_exp = menu.addAction("Explorer'da aç")            # klasörün içini aç
                a_sel = menu.addAction("Konumunu göster")           # bulunduğu klasörde seçili göster
            else:
                a_sel = menu.addAction("Explorer'da göster")
            a_copy = menu.addAction("Yolu kopyala")
        # Video ise "Sıraya ekle" veya "Sıradan çıkar" göster
        a_queue = a_dequeue = None
        if real and not isdir and os.path.splitext(p)[1].lower() in VIDEO_EXTS:
            fp = fix_path(p)
            if fp in _VIDEO_QUEUE:
                a_dequeue = menu.addAction("Sıradan çıkar")
            else:
                a_queue = menu.addAction("Sıraya ekle")
        self._menu_open = True
        try:
            act = menu.exec(self.list.viewport().mapToGlobal(pos))
        finally:
            self._menu_open = False
        if act is a_open:
            self.on_activate(item)
        elif act is not None and act is a_exp:
            self.on_activate(item, explorer=True)
        elif act is not None and act is a_def:
            launch(p)
            self.dismiss()
        elif act is not None and act is a_sel:
            self.on_activate(item, select=True)
        elif act is not None and act is a_copy:
            QApplication.clipboard().setText(fix_path(p))
            self.flash("Yol panoya kopyalandı")
        elif act is not None and act is a_queue:
            queue_video(p)
            self.flash(f"Sıraya eklendi  ({len(_VIDEO_QUEUE)})")
        elif act is not None and act is a_dequeue:
            fp = fix_path(p)
            _VIDEO_QUEUE.remove(fp)
            _refresh_queue_btn()
            self.flash(f"Sıradan çıkarıldı  ({len(_VIDEO_QUEUE)} kaldı)")
        if self.isVisible():
            force_foreground(hwnd_of(self))
            self.search.setFocus()

    # --- aç / kapat
    def toggle(self):
        if self.isVisible() and not self._closing:
            self.dismiss()
        else:
            self._open()

    def _open(self, resume=None):
        try:
            self._trim.stop()
            self._anim.stop()
            self._closing = False
            self.stack = []
            self._clear_search()
            if resume:                         # resim gezgininden dönüş: önceki klasör + arama
                self.stack = list(resume["stack"])
                self.search.blockSignals(True)
                self.search.setText(resume["query"])
                self.search.blockSignals(False)
                self.refresh(keep=resume["orig"])
                self._select_path(resume.get("last"))   # bulunamazsa açtığın dosya seçili kalır
            else:
                self.refresh()
            self.reload_places()
            self.reload_index()
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            g = screen.availableGeometry()
            self._home = QPoint(g.x() + (g.width() - self.width()) // 2,
                                g.y() + (g.height() - self.height()) // 2)
            self._shown_at = time.time()
            if not self.isVisible():
                self.setWindowOpacity(0.0)
                self.move(self._home.x(), self._home.y() + SLIDE_PX)
                self.show()
            self.raise_()
            self.activateWindow()
            self._grab_focus()
            self._run_anim(self._home, 1.0, OPEN_MS, QEasingCurve.OutCubic)
            self._watch.start()
            self._queue_visible_thumbs()      # panel göründü: önizlemeleri hemen iste
            self._thumb_timer.start(60)
            for ms in (40, 150, 400):        # odak ilk seferde kaçarsa tekrar dene
                QTimer.singleShot(ms, self._retry_focus)
        except Exception:
            traceback.print_exc()
            self.setWindowOpacity(1.0)

    def dismiss(self):
        """Kayarak kaybol, sonra gizle."""
        if not self.isVisible() or self._closing:
            return
        self._closing = True
        self._run_anim(QPoint(self._home.x(), self._home.y() + SLIDE_PX // 2), 0.0,
                       CLOSE_MS, QEasingCurve.InCubic)

    def _run_anim(self, pos, opacity, ms, curve):
        self._anim.stop()
        for a, start, end in ((self._a_pos, self.pos(), pos),
                              (self._a_op, self.windowOpacity(), opacity)):
            a.setDuration(ms)
            a.setEasingCurve(curve)
            a.setStartValue(start)
            a.setEndValue(end)
        self._anim.start()

    def _anim_done(self):
        if self._closing:
            self._closing = False
            self.hide()

    def _grab_focus(self):
        force_foreground(hwnd_of(self))
        self.search.setFocus(Qt.ActiveWindowFocusReason)

    def _retry_focus(self):
        if self.isVisible() and not self._menu_open and foreground_hwnd() != hwnd_of(self):
            self._grab_focus()

    def _check_focus(self):
        if not self.isVisible():
            self._watch.stop()
            return
        if self._menu_open or time.time() - self._shown_at < 1.2:
            return
        if foreground_hwnd() != hwnd_of(self) and not self.isActiveWindow() \
                and QApplication.activePopupWidget() is None:
            self.dismiss()

    def hideEvent(self, ev):
        self._watch.stop()
        self._trim.start()
        self._anim.stop()
        self._closing = False
        self.setWindowOpacity(1.0)
        self.move(self._home)
        super().hideEvent(ev)

    # --- klavye / fare
    def _nav(self, dx, dy):
        """Geometriye göre gezin: kart görünümünde satır/sütun, listede alt/üst."""
        n = self.list.count()
        rows = [i for i in range(n) if self.list.item(i).flags() & Qt.ItemIsSelectable]
        if not rows:
            return
        cur = self.list.currentRow()
        if cur not in rows:
            self.list.setCurrentRow(rows[0])
            return
        target = cur
        if dx:
            pos = max(0, min(len(rows) - 1, rows.index(cur) + dx))
            target = rows[pos]
        elif dy:
            r0 = self.list.visualItemRect(self.list.item(cur))
            cx, cy = r0.center().x(), r0.top()
            best = None
            for i in rows:
                r = self.list.visualItemRect(self.list.item(i))
                if (dy > 0 and r.top() > cy + 4) or (dy < 0 and r.top() < cy - 4):
                    key = (abs(r.top() - cy), abs(r.center().x() - cx))
                    if best is None or key < best[0]:
                        best = (key, i)
            if best:
                target = best[1]
        if target != cur:
            self.list.setCurrentRow(target)
            if target == rows[0]:
                self.list.scrollToTop()   # en üstteyiz: başlık da görünsün

    def _on_key(self, ev):
        key = ev.key()
        mods = ev.modifiers()
        ctrl, alt = bool(mods & Qt.ControlModifier), bool(mods & Qt.AltModifier)
        if key == Qt.Key_Down or (ctrl and key in (Qt.Key_J, Qt.Key_N)):
            self._nav(0, 1)
        elif (key == Qt.Key_Up and not alt) or (ctrl and key in (Qt.Key_K, Qt.Key_P)):
            self._nav(0, -1)
        elif key in (Qt.Key_PageDown, Qt.Key_PageUp):
            for _ in range(3):
                self._nav(0, 1 if key == Qt.Key_PageDown else -1)
        elif self.grid and not alt and key in (Qt.Key_Left, Qt.Key_Right):
            self._nav(1 if key == Qt.Key_Right else -1, 0)
        elif ctrl and key == Qt.Key_U:
            self._clear_search()
            self.apply_filter()
        elif ctrl and key == Qt.Key_G:
            self.toggle_view()
        elif key in (Qt.Key_Return, Qt.Key_Enter):
            item = self.list.currentItem()
            if item and item.flags() & Qt.ItemIsSelectable:
                self.on_activate(item, explorer=ctrl)
        elif key == Qt.Key_Escape:
            if self.search.text():
                self._clear_search()
                self.apply_filter()
            else:
                self.dismiss()
        elif key == Qt.Key_Backspace and not self.search.text():
            self.go_up()
        elif alt and key in (Qt.Key_Left, Qt.Key_Up):
            self.go_back()
        elif key == Qt.Key_F5:
            self.refresh(keep=self._current_path())
            self.reload_places(force=True)
            self.reload_index(force=True)
            self.flash("Yenilendi")
        else:
            return False
        return True

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QEvent.MouseButtonPress and ev.button() == Qt.BackButton:
            self.go_back()  # farenin yan "geri" tuşu
            return True
        if obj is self.search and t == QEvent.KeyPress and self._on_key(ev):
            return True
        return super().eventFilter(obj, ev)

    def event(self, ev):
        t = ev.type()
        if t == QEvent.MouseButtonPress and ev.button() == Qt.BackButton:
            self.go_back()
            return True
        if (t == QEvent.WindowDeactivate and self.isVisible() and not self._menu_open
                and time.time() - self._shown_at > 0.5
                and QApplication.activePopupWidget() is None):
            self.dismiss()  # panelin dışına tıklayınca kapan
        return super().event(ev)


def natural_key(name):
    """Explorer'daki gibi doğal sıralama: 2.jpg, 10.jpg'den önce gelir."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", name.lower())]


class MediaViewer(QWidget):
    """Tam ekran resim gezgini: aynı klasördeki resim ve videolar arasında ok tuşlarıyla geç.
    Sol/Sağ, Boşluk/Backspace, PgUp/PgDn, Home/End, fare tekerleği = yakınlaştır, sürükle = kaydır,
    0 = sığdır, 1 = %100, Enter = varsayılan uygulamada aç (video/gif için), Esc = kapat."""

    CAP = 3200                                   # bellekte tutulan en büyük kenar (px)

    def __init__(self):
        super().__init__(None, Qt.Window)
        self.setWindowTitle("Resim Gezgini")
        self.setWindowIcon(make_icon())
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.files, self.idx, self.dir = [], 0, 1
        self.pix, self.playable = None, False
        self.zoom, self.fit, self.pan = 1.0, True, QPointF(0, 0)
        self._press, self._moved = None, False
        self.on_close = None                     # kapanınca (son bakılan dosya) ile çağrılır
        self._cache = OrderedDict()              # yol -> QImage | None (en fazla 4)

    # ---- yükleme
    def open(self, path, on_close=None):
        self.on_close = on_close
        folder = os.path.dirname(path)
        try:
            names = [e.name for e in os.scandir(folder)
                     if e.is_file() and os.path.splitext(e.name)[1].lower() in THUMB_EXTS]
        except OSError:
            names = []
        names.sort(key=natural_key)
        self.files = [os.path.join(folder, n) for n in names]
        here = os.path.normcase(path)
        self.idx = next((i for i, f in enumerate(self.files) if os.path.normcase(f) == here), -1)
        if self.idx < 0:
            self.files.append(path)
            self.idx = len(self.files) - 1
        self._cache.clear()
        self.showFullScreen()
        self.raise_()
        self.activateWindow()
        try:
            force_foreground(hwnd_of(self))
        except Exception:
            pass
        self.setFocus()
        self._load()

    def _decode(self, p):
        ext = os.path.splitext(p)[1].lower()
        img = None
        if ext in IMAGE_EXTS:
            r = QImageReader(p)
            r.setAutoTransform(True)
            sz = r.size()
            big = max(sz.width(), sz.height()) if sz.isValid() else 0
            if big > self.CAP and r.transformation() == QImageIOHandler.TransformationNone:
                k = self.CAP / big
                r.setScaledSize(QSize(max(1, round(sz.width() * k)), max(1, round(sz.height() * k))))
            img = r.read()
            if img.isNull():
                img = None
        if img is None:                          # video / heic / okunamayan: Explorer önizlemesi
            img = shell_image(p, 768, thumb=True)
        return img

    def _get(self, p):
        if p in self._cache:
            self._cache.move_to_end(p)
            return self._cache[p]
        img = self._decode(p)
        self._cache[p] = img
        while len(self._cache) > 4:
            self._cache.popitem(last=False)
        return img

    def _load(self):
        if not self.files:
            return
        p = self.files[self.idx]
        img = self._get(p)
        self.pix = QPixmap.fromImage(img) if img is not None else None
        self.playable = os.path.splitext(p)[1].lower() not in VIEW_EXTS
        self.fit, self.pan = True, QPointF(0, 0)
        self._refit()
        self.setWindowTitle(os.path.basename(p))
        self.update()
        QTimer.singleShot(40, self._prefetch)

    def _prefetch(self):
        j = self.idx + self.dir
        if self.isVisible() and 0 <= j < len(self.files) \
                and os.path.splitext(self.files[j])[1].lower() in IMAGE_EXTS:
            try:
                self._get(self.files[j])
            except Exception:
                traceback.print_exc()

    # ---- gezinme / yakınlaştırma
    def go(self, step):
        j = max(0, min(len(self.files) - 1, self.idx + step))
        if j != self.idx:
            self.dir = 1 if step > 0 else -1
            self.idx = j
            self._load()

    def _refit(self):
        if not self.pix:
            return
        k = min(self.width() / self.pix.width(), self.height() / self.pix.height())
        self.zoom = k if self.playable else min(k, 1.0)

    def _zoom_by(self, f):
        if self.pix:
            self.fit = False
            self.zoom = max(0.05, min(32.0, self.zoom * f))
            self.update()

    def resizeEvent(self, e):
        if self.fit:
            self._refit()

    # ---- çizim
    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0))
        p.setRenderHints(QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing | QPainter.Antialiasing)
        if self.pix:
            w, h = self.pix.width() * self.zoom, self.pix.height() * self.zoom
            c = QPointF(self.width() / 2 + self.pan.x(), self.height() / 2 + self.pan.y())
            p.drawPixmap(QRectF(c.x() - w / 2, c.y() - h / 2, w, h), self.pix, QRectF(self.pix.rect()))
        if self.playable:                        # video / gif: oynat işareti
            cx, cy, r = self.width() / 2, self.height() / 2, 46
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 150))
            p.drawEllipse(QPointF(cx, cy), r, r)
            tri = QPainterPath()
            tri.moveTo(cx - 14, cy - 22)
            tri.lineTo(cx + 26, cy)
            tri.lineTo(cx - 14, cy + 22)
            tri.closeSubpath()
            p.setBrush(QColor(255, 255, 255, 235))
            p.drawPath(tri)
        f = QFont(self.font())
        f.setPointSizeF(11)
        p.setFont(f)
        if self.files:
            name = os.path.basename(self.files[self.idx])
            info = f"{self.idx + 1} / {len(self.files)}   {name}"
            if self.pix and not self.playable:
                info += f"   {self.pix.width()}×{self.pix.height()}   %{round(self.zoom * 100)}"
            if self.playable:
                info += "   Enter: oynat"
            fm = p.fontMetrics()
            rect = QRectF(14, 12, min(self.width() - 28, fm.horizontalAdvance(info) + 24), fm.height() + 14)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 160))
            p.drawRoundedRect(rect, 8, 8)
            p.setPen(QColor("#e4e4e8"))
            p.drawText(rect.adjusted(12, 0, -12, 0), Qt.AlignVCenter | Qt.AlignLeft,
                       fm.elidedText(info, Qt.ElideMiddle, int(rect.width() - 24)))
        p.end()

    # ---- girdi
    def keyPressEvent(self, ev):
        k, step = ev.key(), 0
        if k in (Qt.Key_Right, Qt.Key_Space, Qt.Key_PageDown, Qt.Key_Down, Qt.Key_D):
            step = 1
        elif k in (Qt.Key_Left, Qt.Key_Backspace, Qt.Key_PageUp, Qt.Key_Up, Qt.Key_A):
            step = -1
        if step:
            self.go(step)
        elif k == Qt.Key_Home:
            self.go(-len(self.files))
        elif k == Qt.Key_End:
            self.go(len(self.files))
        elif k in (Qt.Key_Escape, Qt.Key_Q):
            self.close()
        elif k in (Qt.Key_Return, Qt.Key_Enter):
            if self.files:
                launch(self.files[self.idx])     # video / gif: varsayılan uygulamada aç
        elif k in (Qt.Key_Plus, Qt.Key_Equal):
            self._zoom_by(1.25)
        elif k == Qt.Key_Minus:
            self._zoom_by(0.8)
        elif k == Qt.Key_0:
            self.fit, self.pan = True, QPointF(0, 0)
            self._refit()
            self.update()
        elif k == Qt.Key_1 and self.pix:
            self.fit, self.zoom, self.pan = False, 1.0, QPointF(0, 0)
            self.update()
        else:
            super().keyPressEvent(ev)

    def wheelEvent(self, ev):
        self._zoom_by(1.15 ** (ev.angleDelta().y() / 120.0))
        ev.accept()

    def mousePressEvent(self, ev):
        if ev.button() == Qt.BackButton:
            self.go(-1)
        elif ev.button() == Qt.ForwardButton:
            self.go(1)
        elif ev.button() == Qt.LeftButton:
            self._press, self._moved = ev.position(), False

    def mouseMoveEvent(self, ev):
        if self._press is not None and ev.buttons() & Qt.LeftButton:
            d = ev.position() - self._press
            if self._moved or abs(d.x()) + abs(d.y()) > 6:
                self._moved = True
                self._press = ev.position()
                self.pan += d
                self.update()

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.LeftButton and self._press is not None and not self._moved:
            x = ev.position().x() / max(1, self.width())
            if x < 0.15:
                self.go(-1)                      # sol kenara tıkla: önceki
            elif x > 0.85:
                self.go(1)                       # sağ kenara tıkla: sonraki
        self._press = None

    def mouseDoubleClickEvent(self, ev):
        if self.playable and self.files:
            launch(self.files[self.idx])
        elif self.fit:
            self.fit, self.zoom, self.pan = False, 1.0, QPointF(0, 0)
            self.update()
        else:
            self.fit, self.pan = True, QPointF(0, 0)
            self._refit()
            self.update()

    def closeEvent(self, ev):
        cb, self.on_close = self.on_close, None
        last = self.files[self.idx] if self.files and 0 <= self.idx < len(self.files) else None
        self._cache.clear()
        self.pix = None
        QTimer.singleShot(2000, trim_memory)
        if cb:
            QTimer.singleShot(60, lambda: cb(last))
        super().closeEvent(ev)


_VIEWER = None
_VIDEO_QUEUE: list = []     # sıraya eklenen video yolları


def open_viewer(path, on_close=None):
    global _VIEWER
    if _VIEWER is None:
        _VIEWER = MediaViewer()
    _VIEWER.open(fix_path(path), on_close)


def queue_video(path):
    """Videoyu sıraya ekle ve panel butonunu güncelle."""
    global _VIDEO_QUEUE
    _VIDEO_QUEUE.append(fix_path(path))
    _refresh_queue_btn()


def is_viewable(path):
    return BUILTIN_VIEWER and os.path.splitext(path)[1].lower() in VIEW_EXTS


_PANEL_REF = None   # Panel örneği - queue butonu güncellemek için


def _refresh_queue_btn(playing=False):
    """Panel'deki '▶ Aç' butonunu kuyruk durumuna göre güncelle."""
    if _PANEL_REF is None:
        return
    btn = _PANEL_REF.queue_btn
    n = len(_VIDEO_QUEUE)
    if n == 0:
        btn.setVisible(False)
        btn.setProperty("active", "false")
    else:
        btn.setVisible(True)
        btn.setText(f"▶ Aç  {n}")
        btn.setProperty("active", "true" if playing else "false")
    # QSS property güncellemesi için style yenile
    btn.style().unpolish(btn)
    btn.style().polish(btn)


def _audio_cover(path):
    """ID3 / Vorbis etiketinden albüm kapağı QPixmap döndür; bulunamazsa None."""
    try:
        import struct

        def _id3v2(f):
            hdr = f.read(10)
            if hdr[:3] != b"ID3":
                return None
            size = ((hdr[6] & 0x7F) << 21 | (hdr[7] & 0x7F) << 14 |
                    (hdr[8] & 0x7F) << 7 | (hdr[9] & 0x7F))
            data = f.read(size)
            i = 0
            ver = hdr[3]
            while i < len(data) - 10:
                if ver >= 3:
                    fid = data[i:i+4].decode("latin-1", "ignore")
                    fsz = struct.unpack(">I", data[i+4:i+8])[0]
                    fi = i + 10
                else:
                    fid = data[i:i+3].decode("latin-1", "ignore")
                    fsz = struct.unpack(">I", b"\x00" + data[i+3:i+6])[0]
                    fi = i + 6
                if fid in ("APIC", "PIC"):
                    raw = data[fi:fi+fsz]
                    # encoding byte atla, mime/type/desc atla, ham resme geç
                    skip = raw.find(b"\xff\xd8")  # JPEG
                    if skip < 0:
                        skip = raw.find(b"\x89PNG")
                    if skip >= 0:
                        return raw[skip:]
                    return None
                i = fi + fsz
            return None

        def _flac_cover(f):
            if f.read(4) != b"fLaC":
                return None
            while True:
                hdr = f.read(4)
                if len(hdr) < 4:
                    break
                last = hdr[0] & 0x80
                btype = hdr[0] & 0x7F
                blen = struct.unpack(">I", b"\x00" + hdr[1:4])[0]
                blk = f.read(blen)
                if btype == 6 and len(blk) >= 8:  # PICTURE block
                    mime_len = struct.unpack(">I", blk[4:8])[0]
                    off = 8 + mime_len
                    if off + 4 <= len(blk):
                        desc_len = struct.unpack(">I", blk[off:off+4])[0]
                        off += 4 + desc_len + 16  # desc + w/h/depth/color
                        if off + 4 <= len(blk):
                            img_len = struct.unpack(">I", blk[off:off+4])[0]
                            return blk[off+4:off+4+img_len]
                if last:
                    break
            return None

        with open(path, "rb") as f:
            sig = f.read(4)
            f.seek(0)
            if sig[:3] == b"ID3":
                raw = _id3v2(f)
            elif sig == b"fLaC":
                raw = _flac_cover(f)
            else:
                raw = None
        if raw:
            img = QImage.fromData(raw)
            if not img.isNull():
                pm = QPixmap.fromImage(img)
                return pm
    except Exception:
        traceback.print_exc()
    return None


def _fmt_time(ms):
    if ms < 0:
        return "--:--"
    s = ms // 1000
    return f"{s // 60}:{s % 60:02d}"


class MiniPlayer(QWidget):
    """Köşede yüzen küçük müzik çalar.
    Sürükleyerek taşınabilir; çift tıkla küçült/büyüt.
    Desteklenen: mp3, flac, ogg, wav, aac, m4a, wma, opus."""

    _W, _H = 300, 88          # genişletilmiş yükseklik
    _MINI_H = 44              # daraltılmış yükseklik (sadece kontroller)
    _MARGIN = 16              # ekran kenarından uzaklık

    def __init__(self):
        super().__init__(None, Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(self._W)

        self._player = QMediaPlayer(self)
        self._audio_out = QAudioOutput(self)
        self._player.setAudioOutput(self._audio_out)
        self._audio_out.setVolume(0.8)

        self._files: list[str] = []
        self._idx = 0
        self._collapsed = False
        self._drag_pos = None
        self._cover: QPixmap | None = None

        # --- üst bar: kapak + başlık
        self._cover_lbl = QLabel()
        self._cover_lbl.setFixedSize(56, 56)
        self._cover_lbl.setAlignment(Qt.AlignCenter)
        self._cover_lbl.setStyleSheet("border-radius:8px; background:#1a1a1f;")

        self._title = QLabel("—")
        self._title.setWordWrap(False)
        self._title.setStyleSheet("color:#e4e4e8; font-size:11px; font-weight:bold;")
        self._artist = QLabel("")
        self._artist.setStyleSheet("color:#6b6b75; font-size:10px;")

        info_col = QVBoxLayout()
        info_col.setContentsMargins(0, 0, 0, 0)
        info_col.setSpacing(2)
        info_col.addStretch()
        info_col.addWidget(self._title)
        info_col.addWidget(self._artist)
        info_col.addStretch()

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(10)
        top_row.addWidget(self._cover_lbl)
        top_row.addLayout(info_col, 1)

        # --- ilerleme çubuğu
        self._seek = QSlider(Qt.Horizontal)
        self._seek.setRange(0, 1000)
        self._seek.setSingleStep(10)
        self._seek.setPageStep(50)
        self._seek.setStyleSheet("""
            QSlider::groove:horizontal { height:3px; background:#2a2a30; border-radius:1px; }
            QSlider::sub-page:horizontal { background:#e4e4e8; border-radius:1px; }
            QSlider::handle:horizontal { width:10px; height:10px; margin:-4px 0;
                background:#e4e4e8; border-radius:5px; }
        """)
        self._seek.sliderPressed.connect(self._on_seek_press)
        self._seek.sliderReleased.connect(self._on_seek_release)
        self._seeking = False

        self._time_lbl = QLabel("--:-- / --:--")
        self._time_lbl.setStyleSheet("color:#6b6b75; font-size:9px;")
        self._time_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        # --- kontrol butonları
        def _btn(sym, tip, cb):
            b = QLabel(sym)
            b.setToolTip(tip)
            b.setAlignment(Qt.AlignCenter)
            b.setFixedSize(32, 32)
            b.setStyleSheet("""
                QLabel { color:#e4e4e8; font-size:16px; border-radius:8px; background:transparent; }
                QLabel:hover { background:#1e1e24; }
            """)
            b.mousePressEvent = lambda _e, fn=cb: fn()
            b.setCursor(Qt.PointingHandCursor)
            return b

        self._btn_prev = _btn("⏮", "Önceki (←)", self.prev)
        self._btn_play = _btn("▶", "Oynat/Duraklat (Space)", self.toggle_play)
        self._btn_next = _btn("⏭", "Sonraki (→)", self.next)
        self._btn_close = _btn("✕", "Kapat", self.close)
        self._btn_close.setStyleSheet("""
            QLabel { color:#6b6b75; font-size:12px; border-radius:8px; background:transparent; }
            QLabel:hover { color:#e4e4e8; background:#1e1e24; }
        """)

        # ses slider
        self._vol = QSlider(Qt.Horizontal)
        self._vol.setRange(0, 100)
        self._vol.setValue(80)
        self._vol.setFixedWidth(60)
        self._vol.setToolTip("Ses")
        self._vol.setStyleSheet("""
            QSlider::groove:horizontal { height:3px; background:#2a2a30; border-radius:1px; }
            QSlider::sub-page:horizontal { background:#6b6b75; border-radius:1px; }
            QSlider::handle:horizontal { width:8px; height:8px; margin:-3px 0;
                background:#6b6b75; border-radius:4px; }
        """)
        self._vol.valueChanged.connect(lambda v: self._audio_out.setVolume(v / 100.0))
        self._vol_icon = QLabel("🔊")
        self._vol_icon.setStyleSheet("font-size:11px; color:#6b6b75;")

        ctrl_row = QHBoxLayout()
        ctrl_row.setContentsMargins(0, 0, 0, 0)
        ctrl_row.setSpacing(4)
        ctrl_row.addWidget(self._btn_prev)
        ctrl_row.addWidget(self._btn_play)
        ctrl_row.addWidget(self._btn_next)
        ctrl_row.addStretch()
        ctrl_row.addWidget(self._vol_icon)
        ctrl_row.addWidget(self._vol)
        ctrl_row.addWidget(self._btn_close)

        # --- ana layout
        self._inner = QWidget(self)
        self._inner.setObjectName("inner")
        self._inner.setStyleSheet("""
            QWidget#inner {
                background: #0d0d10;
                border: 1px solid #2a2a30;
                border-radius: 14px;
            }
        """)
        vlay = QVBoxLayout(self._inner)
        vlay.setContentsMargins(12, 10, 12, 10)
        vlay.setSpacing(6)
        self._top_widget = QWidget()
        tl = QVBoxLayout(self._top_widget)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(4)
        tl.addLayout(top_row)
        tl.addWidget(self._seek)
        tl.addWidget(self._time_lbl)
        vlay.addWidget(self._top_widget)
        vlay.addLayout(ctrl_row)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.addWidget(self._inner)

        # --- sinyal bağlantıları
        self._player.positionChanged.connect(self._on_pos)
        self._player.durationChanged.connect(self._on_dur)
        self._player.playbackStateChanged.connect(self._on_state)
        self._player.mediaStatusChanged.connect(self._on_status)

        # konum zamanlayıcısı yok: positionChanged yeterli
        self._update_timer = QTimer(self)
        self._update_timer.setInterval(500)
        self._update_timer.timeout.connect(self.update)

        self._pos_to_screen()
        self._set_height(self._H)

    # --- yerleşim
    def _pos_to_screen(self):
        scr = QGuiApplication.primaryScreen()
        if scr:
            g = scr.availableGeometry()
            self.move(g.right() - self._W - self._MARGIN - 8,
                      g.bottom() - self._H - self._MARGIN - 8)

    def _set_height(self, h):
        self.setFixedHeight(h)
        self._inner.setFixedHeight(h - 16)

    # --- dosya yükleme
    def play_file(self, path):
        """Yeni dosya yükle ve çal; playlist varsa o klasördeki diğer audio dosyaları da listeye alınır."""
        path = fix_path(path)
        folder = os.path.dirname(path)
        try:
            names = sorted(
                [e.name for e in os.scandir(folder)
                 if e.is_file() and os.path.splitext(e.name)[1].lower() in AUDIO_EXTS],
                key=natural_key
            )
            self._files = [os.path.join(folder, n) for n in names]
        except OSError:
            self._files = [path]
        here = os.path.normcase(path)
        self._idx = next((i for i, f in enumerate(self._files) if os.path.normcase(f) == here), 0)
        self._load_current()
        if not self.isVisible():
            self._pos_to_screen()
            self.show()
        self.raise_()

    def _load_current(self):
        if not self._files:
            return
        p = self._files[self._idx]
        self._player.setSource(QUrl.fromLocalFile(p))
        self._player.play()
        name = os.path.splitext(os.path.basename(p))[0]
        # Uzun isimleri kısalt
        fm = QFontMetrics(self._title.font())
        self._title.setText(fm.elidedText(name, Qt.ElideRight, self._W - 100))
        # Klasör adını artist gibi göster
        folder_name = os.path.basename(os.path.dirname(p))
        self._artist.setText(folder_name)
        # Albüm kapağı
        pm = _audio_cover(p)
        if pm:
            self._cover = pm.scaled(56, 56, Qt.KeepAspectRatioByExpanding,
                                     Qt.SmoothTransformation)
            # ortadan kare kırp
            cx = (self._cover.width() - 56) // 2
            cy = (self._cover.height() - 56) // 2
            self._cover = self._cover.copy(cx, cy, 56, 56)
        else:
            self._cover = None
        self._draw_cover()
        self._seek.setValue(0)
        self._time_lbl.setText("0:00 / --:--")

    def _draw_cover(self):
        if self._cover:
            # Yuvarlak köşeli kırp
            out = QPixmap(56, 56)
            out.fill(Qt.transparent)
            p = QPainter(out)
            p.setRenderHint(QPainter.Antialiasing)
            path = QPainterPath()
            path.addRoundedRect(QRectF(0, 0, 56, 56), 8, 8)
            p.setClipPath(path)
            p.drawPixmap(0, 0, self._cover)
            p.end()
            self._cover_lbl.setPixmap(out)
        else:
            # Nota ikonu fallback
            self._cover_lbl.setText("♪")
            self._cover_lbl.setStyleSheet(
                "border-radius:8px; background:#1a1a1f; color:#6b6b75; font-size:28px;")

    # --- kontroller
    def toggle_play(self):
        if self._player.playbackState() == QMediaPlayer.PlayingState:
            self._player.pause()
        else:
            self._player.play()

    def prev(self):
        if not self._files:
            return
        # 3 saniyeden fazla çalındıysa başa dön, yoksa önceki şarkı
        if self._player.position() > 3000 and len(self._files) > 1:
            self._player.setPosition(0)
        else:
            self._idx = (self._idx - 1) % len(self._files)
            self._load_current()

    def next(self):
        if not self._files:
            return
        self._idx = (self._idx + 1) % len(self._files)
        self._load_current()

    # --- sinyal işleyiciler
    def _on_pos(self, ms):
        if not self._seeking:
            dur = self._player.duration()
            if dur > 0:
                self._seek.setValue(int(ms / dur * 1000))
            self._time_lbl.setText(f"{_fmt_time(ms)} / {_fmt_time(dur)}")

    def _on_dur(self, ms):
        self._time_lbl.setText(f"0:00 / {_fmt_time(ms)}")

    def _on_state(self, state):
        self._btn_play.setText("⏸" if state == QMediaPlayer.PlayingState else "▶")

    def _on_status(self, status):
        if status == QMediaPlayer.EndOfMedia:
            self.next()   # şarkı bitince otomatik ilerle

    def _on_seek_press(self):
        self._seeking = True

    def _on_seek_release(self):
        self._seeking = False
        dur = self._player.duration()
        if dur > 0:
            self._player.setPosition(int(self._seek.value() / 1000 * dur))

    # --- klavye kısayolları
    def keyPressEvent(self, ev):
        k = ev.key()
        if k in (Qt.Key_Space,):
            self.toggle_play()
        elif k == Qt.Key_Left:
            self.prev()
        elif k == Qt.Key_Right:
            self.next()
        elif k in (Qt.Key_Escape, Qt.Key_Q):
            self.close()
        elif k == Qt.Key_Up:
            self._vol.setValue(min(100, self._vol.value() + 5))
        elif k == Qt.Key_Down:
            self._vol.setValue(max(0, self._vol.value() - 5))
        else:
            super().keyPressEvent(ev)

    # --- sürükleme
    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self._drag_pos = ev.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, ev):
        if self._drag_pos and ev.buttons() & Qt.LeftButton:
            self.move(ev.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, ev):
        self._drag_pos = None

    def mouseDoubleClickEvent(self, ev):
        """Çift tıkla küçült / büyüt."""
        self._collapsed = not self._collapsed
        self._top_widget.setVisible(not self._collapsed)
        self._set_height(self._MINI_H if self._collapsed else self._H)

    # --- çizim
    def paintEvent(self, _ev):
        # QWidget#inner zaten çiziyor, burada sadece gölge
        pass

    def closeEvent(self, ev):
        self._player.stop()
        super().closeEvent(ev)


_MINI_PLAYER: MiniPlayer | None = None


def open_audio(path):
    global _MINI_PLAYER
    if not _HAS_MULTIMEDIA:
        launch(path)
        return
    if _MINI_PLAYER is None:
        _MINI_PLAYER = MiniPlayer()
    _MINI_PLAYER.play_file(path)


def make_icon():
    """Uygulama ikonu: panel_icon.png (exe'ye gömülü ya da scriptin yanında), tüm boyutlara
    yumuşak küçültülmüş; dosya yoksa çizilmiş yedek ikon."""
    for base in (_RES, _HERE):
        src = QImage(os.path.join(base, "panel_icon.png"))
        if not src.isNull():
            ic = QIcon()
            for sz in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256):
                ic.addPixmap(QPixmap.fromImage(src.scaled(sz, sz, Qt.KeepAspectRatio, Qt.SmoothTransformation)))
            return ic
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(_c("border"))
    p.drawRoundedRect(4, 4, 56, 56, 14, 14)
    p.setBrush(_c("bg"))
    for y in (18, 30, 42):
        p.drawRoundedRect(16, y, 32, 7, 3, 3)
    p.end()
    return QIcon(pm)


def main():
    if not single_instance():
        print("Zaten çalışıyor, çıkılıyor.", flush=True)
        return
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    fnt = QFont()
    fnt.setFamilies(FONT_FAMILIES)
    fnt.setPointSizeF(10)
    app.setFont(fnt)
    app.setWindowIcon(make_icon())

    panel = Panel()
    global _PANEL_REF
    _PANEL_REF = panel
    panel.reload_places()
    panel.reload_index()
    hook = WinSpaceHook()
    hook.triggered.connect(panel.toggle)

    tray = QSystemTrayIcon(make_icon(), app)
    tray.setToolTip("Masaüstü paneli (Win+Space)")
    menu = QMenu()
    menu.addAction("Paneli aç", panel.toggle)
    act_auto = menu.addAction("Windows ile başlat")
    act_auto.setCheckable(True)
    act_auto.setChecked(autostart_enabled())
    act_auto.toggled.connect(set_autostart)
    menu.addAction("Yeniden yükle", lambda: (panel.refresh(), panel.reload_places(force=True), panel.reload_index(force=True)))
    menu.addSeparator()
    menu.addAction("Çıkış", app.quit)
    tray.setContextMenu(menu)
    tray.activated.connect(lambda r: panel.toggle() if r == QSystemTrayIcon.Trigger else None)
    tray.show()
    QTimer.singleShot(20000, trim_memory)        # açılış taramaları bitince bir kez küçült

    sys.exit(app.exec())


# ================================================================ ilk kurulum
# Sadece exe modunda çalışır. Script olarak açılınca (geliştirme) atlanır.
# Kurulum tamamlandığında DATA_DIR/setup_done yazılır; bir daha gösterilmez.

REQUIRED_PACKAGES = [
    ("PySide6",            "PySide6>=6.5"),
    ("PySide6-QtMultimedia","PySide6>=6.5"),   # aynı paket, kontrol için ayrı isim
]
# Gerçek pip paket isimleri (install için)
_PIP_PACKAGES = ["PySide6"]   # PySide6 zaten QtMultimedia'yı içeriyor


def _setup_done_path():
    return os.path.join(DATA_DIR, "setup_done")


def _needs_setup():
    """Kurulum gerekiyor mu? Sadece exe'de ve setup_done yoksa."""
    return _FROZEN and not os.path.exists(_setup_done_path())


def _mark_done():
    try:
        with open(_setup_done_path(), "w") as f:
            f.write("ok")
    except OSError:
        pass


def _check_importable():
    """PySide6 import edilebiliyor mu?"""
    try:
        import importlib
        importlib.import_module("PySide6.QtWidgets")
        return True
    except ImportError:
        return False


class SetupWindow:
    """tkinter ile çizilen sade kurulum ekranı.
    PySide6 henüz kurulu olmayabileceği için tkinter kullanıyoruz (Python ile geliyor)."""

    W, H = 460, 300

    def __init__(self):
        import tkinter as tk
        from tkinter import ttk

        self.tk = tk
        self.root = tk.Tk()
        self.root.title("Masaüstü Paneli — İlk Kurulum")
        self.root.resizable(False, False)
        self.root.configure(bg="#0d0d10")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Ortala
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.root.geometry(f"{self.W}x{self.H}+{(sw-self.W)//2}+{(sh-self.H)//2}")

        # Başlık
        tk.Label(self.root, text="Masaüstü Paneli", bg="#0d0d10", fg="#e4e4e8",
                 font=("Segoe UI", 16, "bold")).pack(pady=(28, 4))
        tk.Label(self.root, text="Gerekli bileşenler kuruluyor, lütfen bekleyin…",
                 bg="#0d0d10", fg="#6b6b75", font=("Segoe UI", 10)).pack(pady=(0, 18))

        # Progress bar
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Dark.Horizontal.TProgressbar",
                        troughcolor="#1a1a1f", background="#e4e4e8",
                        bordercolor="#0d0d10", lightcolor="#e4e4e8", darkcolor="#e4e4e8")
        self.bar = ttk.Progressbar(self.root, style="Dark.Horizontal.TProgressbar",
                                   length=360, mode="determinate")
        self.bar.pack(pady=(0, 10))

        # Durum yazısı
        self.status_var = tk.StringVar(value="Hazırlanıyor…")
        tk.Label(self.root, textvariable=self.status_var,
                 bg="#0d0d10", fg="#6b6b75", font=("Segoe UI", 9)).pack()

        # Log kutusu
        frame = tk.Frame(self.root, bg="#0d0d10")
        frame.pack(fill="both", expand=True, padx=24, pady=(10, 20))
        self.log = tk.Text(frame, height=5, bg="#0a0a0d", fg="#4a4a54",
                           font=("Consolas", 8), relief="flat", state="disabled",
                           insertbackground="#e4e4e8")
        self.log.pack(fill="both", expand=True)

        self._cancelled = False
        self._done = False

    def _on_close(self):
        self._cancelled = True
        self.root.destroy()
        sys.exit(0)

    def _log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _set_status(self, text):
        self.status_var.set(text)

    def _set_progress(self, pct):
        self.bar["value"] = pct

    def run(self):
        """Kurulumu arka planda başlat, tkinter event loop'u ön planda çalıştır."""
        threading.Thread(target=self._install_thread, daemon=True).start()
        self.root.mainloop()
        return not self._cancelled

    def _install_thread(self):
        import queue as Q
        q = Q.Queue()

        def ui(fn, *a):
            self.root.after(0, fn, *a)

        try:
            ui(self._set_status, "pip güncelleniyor…")
            ui(self._set_progress, 5)
            self._log("pip güncelleniyor…")

            # pip'i güncelle
            r = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--upgrade", "pip", "--quiet"],
                capture_output=True, text=True)
            self._log(r.stdout.strip() or "pip güncel.")
            ui(self._set_progress, 15)

            # Paketleri kur
            total = len(_PIP_PACKAGES)
            for i, pkg in enumerate(_PIP_PACKAGES):
                if self._cancelled:
                    return
                ui(self._set_status, f"Kuruluyor: {pkg}  ({i+1}/{total})")
                self._log(f"→ pip install {pkg}")
                r = subprocess.run(
                    [sys.executable, "-m", "pip", "install", pkg, "--quiet"],
                    capture_output=True, text=True)
                out = (r.stdout + r.stderr).strip()
                for line in out.splitlines()[-6:]:   # son 6 satır yeterli
                    self._log("  " + line)
                if r.returncode != 0:
                    ui(self._set_status, f"HATA: {pkg} kurulamadı!")
                    self._log(f"[!] Hata kodu: {r.returncode}")
                    ui(self._set_progress, 100)
                    self.root.after(3000, self._on_close)
                    return
                prog = 15 + int((i + 1) / total * 75)
                ui(self._set_progress, prog)

            # Doğrula
            ui(self._set_status, "Kontrol ediliyor…")
            self._log("Import test…")
            r = subprocess.run(
                [sys.executable, "-c", "import PySide6.QtWidgets; print('OK')"],
                capture_output=True, text=True)
            if "OK" not in r.stdout:
                ui(self._set_status, "Kurulum doğrulanamadı, yeniden deneyin.")
                self._log("[!] Import başarısız.")
                self.root.after(3000, self._on_close)
                return

            self._log("Kurulum tamamlandı ✓")
            _mark_done()
            ui(self._set_progress, 100)
            ui(self._set_status, "Tamamlandı! Panel başlatılıyor…")
            self.root.after(900, self.root.destroy)

        except Exception as e:
            self._log(f"[!] Beklenmeyen hata: {e}")
            ui(self._set_status, "Kurulum başarısız.")
            self.root.after(3000, self._on_close)


def run_setup_if_needed():
    """Gerekiyorsa kurulum ekranını göster. Kurulum başarılıysa True döner."""
    if not _needs_setup():
        return True
    # PySide6 zaten kuruluysa (kullanıcı daha önce elle kurmuş olabilir)
    if _check_importable():
        _mark_done()
        return True
    win = SetupWindow()
    return win.run()


if __name__ == "__main__":
    if not run_setup_if_needed():
        sys.exit(1)
    main()