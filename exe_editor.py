"""
EXE Editor — смена иконки, названия, компании и разработчика у любого .exe
Только Windows. Зависимость: Pillow (pip install pillow)
"""
import os
import shutil
import struct
import sys
import tempfile
import ctypes
from ctypes import wintypes

# ───────────────────────── ЦВЕТОВЫЕ ТЕМЫ ─────────────────────────
THEMES = {
    "Royal Violet": dict(
        bg="#02060E", panel="#0D0820", entry="#170C2B", fg="#F2E6FA",
        muted="#9C86B3", a="#9303C5", b="#02060E", hover="#B01AE0",
    ),
    "Crimson Midnight": dict(
        bg="#1C0740", panel="#2A0C54", entry="#38106E", fg="#FFEDE6",
        muted="#C9A6C0", a="#D53207", b="#430D79", hover="#F24A1C",
    ),
}

# ───────────────────────── ЛОГИКА (PE-ресурсы) ─────────────────────────
RT_ICON, RT_GROUP_ICON, RT_VERSION = 3, 14, 16
LANG_EN_US = 0x0409

VERSION_FIELDS = [
    ("ProductName", "Название приложения"),
    ("FileDescription", "Описание (видно в диспетчере задач)"),
    ("CompanyName", "Компания"),
    ("LegalCopyright", "Разработчик / копирайт"),
    ("FileVersion", "Версия файла (1.0.0.0)"),
    ("ProductVersion", "Версия продукта (1.0.0.0)"),
    ("OriginalFilename", "Оригинальное имя файла"),
    ("InternalName", "Внутреннее имя"),
]


def _pad4(b: bytes) -> bytes:
    return b + b"\0" * ((-len(b)) % 4)


def _node(key: str, value: bytes = b"", is_text: bool = False,
          children=(), value_len=None) -> bytes:
    """Узел структуры VS_VERSIONINFO."""
    key_b = (key + "\0").encode("utf-16-le")
    body = _pad4(b"\0" * 6 + key_b) + value
    kids = b"".join(_pad4(c) for c in children)
    if kids:
        body = _pad4(body) + kids
    if value_len is None:
        value_len = len(value) // 2 if is_text else len(value)
    header = struct.pack("<HHH", len(body), value_len, 1 if is_text else 0)
    return header + body[6:]


def _ver_tuple(s: str):
    parts = []
    for p in (s or "").replace(",", ".").split("."):
        p = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(p) if p else 0)
    parts = (parts + [0, 0, 0, 0])[:4]
    return parts


def build_version_info(fields: dict) -> bytes:
    fv = _ver_tuple(fields.get("FileVersion", "1.0.0.0"))
    pv = _ver_tuple(fields.get("ProductVersion", "") or fields.get("FileVersion", "1.0.0.0"))
    fixed = struct.pack(
        "<13I", 0xFEEF04BD, 0x00010000,
        (fv[0] << 16) | fv[1], (fv[2] << 16) | fv[3],
        (pv[0] << 16) | pv[1], (pv[2] << 16) | pv[3],
        0x3F, 0, 0x00040004, 1, 0, 0, 0,
    )
    strings = []
    for key, _ in VERSION_FIELDS:
        val = fields.get(key, "")
        if val:
            strings.append(_node(key, (val + "\0").encode("utf-16-le"), is_text=True))
    table = _node("%04X%04X" % (LANG_EN_US, 0x04B0), b"", True, strings, value_len=0)
    sfi = _node("StringFileInfo", b"", True, [table], value_len=0)
    var = _node("Translation", struct.pack("<HH", LANG_EN_US, 0x04B0), False)
    vfi = _node("VarFileInfo", b"", True, [var], value_len=0)
    return _node("VS_VERSION_INFO", fixed, False, [sfi, vfi], value_len=len(fixed))


def read_version_info(path: str) -> dict:
    """Читает текущие строки версии (для предзаполнения полей)."""
    out = {}
    try:
        ver = ctypes.WinDLL("version", use_last_error=True)
        ver.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p]
        ver.GetFileVersionInfoSizeW.restype = wintypes.DWORD
        ver.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
                                            wintypes.DWORD, ctypes.c_void_p]
        ver.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR,
                                       ctypes.POINTER(ctypes.c_void_p),
                                       ctypes.POINTER(ctypes.c_uint)]
        size = ver.GetFileVersionInfoSizeW(path, None)
        if not size:
            return out
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(path, 0, size, buf):
            return out
        lp, ln = ctypes.c_void_p(), ctypes.c_uint()
        if not ver.VerQueryValueW(buf, "\\VarFileInfo\\Translation",
                                  ctypes.byref(lp), ctypes.byref(ln)):
            return out
        lang, cp = struct.unpack("<HH", ctypes.string_at(lp.value, 4))
        for key, _ in VERSION_FIELDS:
            if ver.VerQueryValueW(buf, "\\StringFileInfo\\%04x%04x\\%s" % (lang, cp, key),
                                  ctypes.byref(lp), ctypes.byref(ln)):
                out[key] = ctypes.wstring_at(lp.value)
    except Exception:
        pass
    return out


def image_to_ico_bytes(image_path: str) -> bytes:
    """Любую картинку (png/jpg/bmp/ico...) -> многоразмерный .ico"""
    from PIL import Image
    import io
    img = Image.open(image_path).convert("RGBA")
    side = max(img.size)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(img, ((side - img.width) // 2, (side - img.height) // 2))
    buf = io.BytesIO()
    canvas.save(buf, format="ICO",
                sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return buf.getvalue()


def _parse_ico(data: bytes):
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    if kind != 1:
        raise ValueError("Это не .ico файл")
    entries = []
    for i in range(count):
        w, h, cc, res, planes, bpp, size, off = struct.unpack_from("<BBBBHHII", data, 6 + 16 * i)
        entries.append((w, h, cc, res, planes, bpp, data[off:off + size]))
    return entries


# --- PE helpers (сохранение overlay, нужен для PyInstaller/NSIS/SFX и т.п.) ---
def _pe_layout(data: bytes):
    if data[:2] != b"MZ":
        raise ValueError("Файл не является PE (.exe)")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("Повреждённый PE-заголовок")
    nsec = struct.unpack_from("<H", data, pe + 6)[0]
    opt_size = struct.unpack_from("<H", data, pe + 20)[0]
    opt = pe + 24
    magic = struct.unpack_from("<H", data, opt)[0]
    dirs = opt + (96 if magic == 0x10B else 112)
    sec = opt + opt_size
    end = 0
    for i in range(nsec):
        raw_size, raw_ptr = struct.unpack_from("<II", data, sec + 40 * i + 16)
        end = max(end, raw_ptr + raw_size)
    cert_off, cert_size = struct.unpack_from("<II", data, dirs + 4 * 8)
    return dict(pe=pe, opt=opt, dirs=dirs, end=end, cert_off=cert_off, cert_size=cert_size)


def _get_overlay(path: str) -> bytes:
    data = open(path, "rb").read()
    lay = _pe_layout(data)
    stop = lay["cert_off"] if lay["cert_off"] >= lay["end"] and lay["cert_off"] else len(data)
    return data[lay["end"]:stop]


def _finalize(path: str, overlay: bytes):
    data = bytearray(open(path, "rb").read())
    lay = _pe_layout(bytes(data))
    # убираем (теперь недействительную) цифровую подпись и контрольную сумму
    struct.pack_into("<II", data, lay["dirs"] + 4 * 8, 0, 0)
    struct.pack_into("<I", data, lay["opt"] + 64, 0)
    data = data[:lay["end"]] + overlay
    open(path, "wb").write(bytes(data))


# --- Windows resource API ---
class _Res:
    def __init__(self):
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k = k
        k.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
        k.LoadLibraryExW.restype = ctypes.c_void_p
        k.FreeLibrary.argtypes = [ctypes.c_void_p]
        k.BeginUpdateResourceW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL]
        k.BeginUpdateResourceW.restype = ctypes.c_void_p
        k.UpdateResourceW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                      wintypes.WORD, ctypes.c_void_p, wintypes.DWORD]
        k.UpdateResourceW.restype = wintypes.BOOL
        k.EndUpdateResourceW.argtypes = [ctypes.c_void_p, wintypes.BOOL]
        k.EndUpdateResourceW.restype = wintypes.BOOL
        self.ENUMNAME = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.c_void_p, ctypes.c_void_p,
                                           ctypes.c_void_p, ctypes.c_void_p)
        self.ENUMLANG = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.c_void_p, ctypes.c_void_p,
                                           ctypes.c_void_p, wintypes.WORD, ctypes.c_void_p)
        k.EnumResourceNamesW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, self.ENUMNAME, ctypes.c_void_p]
        k.EnumResourceLanguagesW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                             self.ENUMLANG, ctypes.c_void_p]
        self.h = None
        self._keep = []

    def enum(self, path, rtype):
        """-> список (name, lang). name: int или str"""
        hmod = self.k.LoadLibraryExW(path, None, 0x2)  # LOAD_LIBRARY_AS_DATAFILE
        res = []
        if not hmod:
            return res
        names = []

        def on_name(h, t, n, l):
            names.append(n if (n or 0) <= 0xFFFF else ctypes.wstring_at(n))
            return True

        def make_lang_cb(nm):
            def on_lang(h, t, n, lang, l):
                res.append((nm, lang))
                return True
            return self.ENUMLANG(on_lang)

        cb = self.ENUMNAME(on_name)
        self.k.EnumResourceNamesW(hmod, rtype, cb, None)
        for nm in names:
            ptr = self.ptr(nm)
            lcb = make_lang_cb(nm)
            self.k.EnumResourceLanguagesW(hmod, rtype, ptr, lcb, None)
        self.k.FreeLibrary(hmod)
        return res

    def ptr(self, x):
        if isinstance(x, int):
            return ctypes.c_void_p(x)
        s = ctypes.create_unicode_buffer(x)
        self._keep.append(s)
        return ctypes.cast(s, ctypes.c_void_p)

    def begin(self, path):
        self.h = self.k.BeginUpdateResourceW(path, False)
        if not self.h:
            raise OSError("Не удалось открыть файл для записи ресурсов (занят или защищён).")

    def put(self, rtype, name, lang, data):
        if data is None:
            ok = self.k.UpdateResourceW(self.h, ctypes.c_void_p(rtype), self.ptr(name), lang, None, 0)
        else:
            buf = ctypes.create_string_buffer(data, len(data))
            self._keep.append(buf)
            ok = self.k.UpdateResourceW(self.h, ctypes.c_void_p(rtype), self.ptr(name),
                                        lang, ctypes.cast(buf, ctypes.c_void_p), len(data))
        if not ok:
            raise OSError("UpdateResource error %d" % ctypes.get_last_error())

    def end(self, discard=False):
        if not self.k.EndUpdateResourceW(self.h, discard) and not discard:
            raise OSError("EndUpdateResource error %d" % ctypes.get_last_error())


def apply_changes(src: str, dst: str, icon_path: str = "", fields: dict = None):
    """Главная функция: копирует src в dst и меняет иконку/версию."""
    if os.name != "nt":
        raise OSError("Работает только в Windows.")
    fields = {k: v for k, v in (fields or {}).items() if v is not None}
    src, dst = os.path.abspath(src), os.path.abspath(dst)
    if src.lower() == dst.lower():
        raise ValueError("Выходной файл должен отличаться от исходного.")

    overlay = _get_overlay(src)
    shutil.copy2(src, dst)
    os.chmod(dst, 0o666)

    ico_entries = None
    if icon_path:
        if icon_path.lower().endswith(".ico"):
            ico = open(icon_path, "rb").read()
        else:
            ico = image_to_ico_bytes(icon_path)
        ico_entries = _parse_ico(ico)

    r = _Res()
    old_icons = r.enum(dst, RT_ICON) if ico_entries else []
    old_groups = r.enum(dst, RT_GROUP_ICON) if ico_entries else []
    old_ver = r.enum(dst, RT_VERSION) if fields else []

    r.begin(dst)
    try:
        if ico_entries:
            for n, l in old_icons:
                r.put(RT_ICON, n, l, None)
            for n, l in old_groups:
                r.put(RT_GROUP_ICON, n, l, None)
            grp = struct.pack("<HHH", 0, 1, len(ico_entries))
            for i, (w, h, cc, res_, planes, bpp, blob) in enumerate(ico_entries, start=1):
                r.put(RT_ICON, i, LANG_EN_US, blob)
                grp += struct.pack("<BBBBHHIH", w, h, cc, res_, planes, bpp, len(blob), i)
            r.put(RT_GROUP_ICON, 1, LANG_EN_US, grp)
        if fields:
            for n, l in old_ver:
                r.put(RT_VERSION, n, l, None)
            r.put(RT_VERSION, 1, LANG_EN_US, build_version_info(fields))
    except Exception:
        r.end(discard=True)
        os.remove(dst)
        raise
    r.end()
    _finalize(dst, overlay)
    return dst


# ───────────────────────── ИНТЕРФЕЙС ─────────────────────────
try:
    import tkinter as tk
    from tkinter import filedialog, messagebox
except Exception:  # tkinter нет — только логика
    tk = None

W, H = 640, 770          # размер окна
HEAD_H, STAGE_H = 100, 478


def resource(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def _hex(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _mix(c1, c2, t):
    a, b = _hex(c1), _hex(c2)
    return "#%02x%02x%02x" % tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


# ---------- рисование скруглённых форм (Pillow, со сглаживанием) ----------
_IMG_CACHE = {}


def rr_image(w, h, r, fill, outline=None, ow=0):
    from PIL import Image, ImageDraw, ImageTk
    w, h = max(int(w), 2), max(int(h), 2)
    key = (w, h, r, fill, outline, ow)
    if key in _IMG_CACHE:
        return _IMG_CACHE[key]
    S = 4
    im = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if outline:
        d.rounded_rectangle((0, 0, w * S - 1, h * S - 1), r * S, fill=outline)
        d.rounded_rectangle((ow * S, ow * S, w * S - 1 - ow * S, h * S - 1 - ow * S),
                            max(r - ow, 1) * S, fill=fill)
    else:
        d.rounded_rectangle((0, 0, w * S - 1, h * S - 1), r * S, fill=fill)
    ph = ImageTk.PhotoImage(im.resize((w, h), Image.LANCZOS))
    _IMG_CACHE[key] = ph
    return ph


def theme_tile(size, c1, c2, selected):
    from PIL import Image, ImageDraw, ImageTk, ImageChops
    key = ("tile", size, c1, c2, selected)
    if key in _IMG_CACHE:
        return _IMG_CACHE[key]
    S = 4
    n = size * S
    v = Image.linear_gradient("L").resize((n, n))
    mask = ImageChops.add(v, v.rotate(90), scale=2)
    grad = Image.composite(Image.new("RGB", (n, n), c2), Image.new("RGB", (n, n), c1), mask)
    out = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    inset = 5 * S
    tm = Image.new("L", (n - 2 * inset, n - 2 * inset), 0)
    ImageDraw.Draw(tm).rounded_rectangle((0, 0, tm.width - 1, tm.height - 1), 9 * S, fill=255)
    out.paste(grad.crop((inset, inset, n - inset, n - inset)), (inset, inset), tm)
    if selected:
        ImageDraw.Draw(out).rounded_rectangle((0, 0, n - 1, n - 1), 14 * S,
                                              outline=(255, 255, 255, 255), width=2 * S)
    ph = ImageTk.PhotoImage(out.resize((size, size), Image.LANCZOS))
    _IMG_CACHE[key] = ph
    return ph


def header_bg(w, h, top, bottom):
    from PIL import Image, ImageTk
    key = ("head", w, h, top, bottom)
    if key not in _IMG_CACHE:
        v = Image.linear_gradient("L").resize((w, h))
        im = Image.composite(Image.new("RGB", (w, h), bottom), Image.new("RGB", (w, h), top), v)
        _IMG_CACHE[key] = ImageTk.PhotoImage(im)
    return _IMG_CACHE[key]


def app_icon_image(size, radius):
    from PIL import Image, ImageDraw, ImageTk
    key = ("appicon", size)
    if key in _IMG_CACHE:
        return _IMG_CACHE[key]
    p = resource("app_icon.png")
    if not os.path.isfile(p):
        return None
    S = 4
    im = Image.open(p).convert("RGBA").resize((size * S, size * S), Image.LANCZOS)
    m = Image.new("L", im.size, 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, im.width - 1, im.height - 1), radius * S, fill=255)
    im.putalpha(m)
    ph = ImageTk.PhotoImage(im.resize((size, size), Image.LANCZOS))
    _IMG_CACHE[key] = ph
    return ph


# ---------- виджеты «полукруг-полуквадрат» ----------
class RField(tk.Canvas if tk else object):
    def __init__(self, master, t, var, bg, h=38, r=13):
        super().__init__(master, height=h, bg=bg, highlightthickness=0, bd=0)
        self.t, self.h, self.r, self.focused = t, h, r, False
        self.entry = tk.Entry(self, textvariable=var, bg=t["entry"], fg=t["fg"],
                              insertbackground=t["fg"], relief="flat", bd=0,
                              highlightthickness=0, font=("Segoe UI", 10),
                              selectbackground=t["a"], selectforeground="#FFFFFF")
        self._bg = self.create_image(0, 0, anchor="nw")
        self._win = self.create_window(14, h // 2, window=self.entry, anchor="w")
        self.entry.bind("<FocusIn>", lambda e: self._focus(True))
        self.entry.bind("<FocusOut>", lambda e: self._focus(False))
        self.bind("<Configure>", self._draw)
        self.bind("<Button-1>", lambda e: self.entry.focus_set())

    def _focus(self, v):
        self.focused = v
        self._draw()

    def _draw(self, e=None):
        w = self.winfo_width()
        if w < 20:
            return
        t = self.t
        self._img = rr_image(w, self.h, self.r, t["entry"],
                             t["a"] if self.focused else t["entry"], 2)
        self.itemconfigure(self._bg, image=self._img)
        self.itemconfigure(self._win, width=w - 28)


class RButton(tk.Canvas if tk else object):
    def __init__(self, master, t, text, command, bg, primary=True, h=40, r=13, w=None,
                 font=("Segoe UI Semibold", 10)):
        kw = dict(height=h, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        if w:
            kw["width"] = w
        super().__init__(master, **kw)
        self.t, self.text, self.command = t, text, command
        self.h, self.r, self.primary, self.font = h, r, primary, font
        self.hover = self.down = False
        self.bind("<Configure>", self._draw)
        self.bind("<Enter>", lambda e: self._set(hover=True))
        self.bind("<Leave>", lambda e: self._set(hover=False, down=False))
        self.bind("<ButtonPress-1>", lambda e: self._set(down=True))
        self.bind("<ButtonRelease-1>", self._release)

    def _set(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)
        self._draw()

    def _release(self, e):
        was = self.down
        self._set(down=False)
        if was and 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.h:
            self.command()

    def _draw(self, e=None):
        w = self.winfo_width()
        if w < 20:
            return
        t = self.t
        if self.primary:
            col = t["hover"] if self.hover else t["a"]
        else:
            col = _mix(t["entry"], t["a"], 0.35) if self.hover else t["entry"]
        self.delete("all")
        self._img = rr_image(w, self.h, self.r, col)
        self.create_image(0, 0, anchor="nw", image=self._img)
        self.create_text(w / 2, self.h / 2 + (1 if self.down else 0), text=self.text,
                         fill="#FFFFFF", font=self.font)


class Segmented(tk.Canvas if tk else object):
    def __init__(self, master, t, options, selected, command, bg, h=44):
        super().__init__(master, height=h, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self.t, self.options, self.sel, self.command, self.h = t, options, selected, command, h
        self.bind("<Configure>", self._draw)
        self.bind("<Button-1>", self._click)

    def _draw(self, e=None):
        w = self.winfo_width()
        if w < 20:
            return
        t, n = self.t, len(self.options)
        self.delete("all")
        self._imgs = [rr_image(w, self.h, 15, t["entry"])]
        self.create_image(0, 0, anchor="nw", image=self._imgs[0])
        sw = (w - 8) / n
        for i, o in enumerate(self.options):
            x0 = 4 + i * sw
            if i == self.sel:
                im = rr_image(int(sw), self.h - 8, 11, t["a"])
                self._imgs.append(im)
                self.create_image(x0, 4, anchor="nw", image=im)
            self.create_text(x0 + sw / 2, self.h / 2, text=o,
                             fill="#FFFFFF" if i == self.sel else t["muted"],
                             font=("Segoe UI Semibold" if i == self.sel else "Segoe UI", 10))

    def _click(self, e):
        n = len(self.options)
        i = min(max(int((e.x - 4) // ((self.winfo_width() - 8) / n)), 0), n - 1)
        if i != self.sel:
            self.sel = i
            self._draw()
            self.command(i)


class InfoBox(tk.Canvas if tk else object):
    def __init__(self, master, t, text, bg, h=64):
        super().__init__(master, height=h, bg=bg, highlightthickness=0, bd=0)
        self.t, self.text, self.h = t, text, h
        self.bind("<Configure>", self._draw)

    def _draw(self, e=None):
        w = self.winfo_width()
        if w < 20:
            return
        t = self.t
        self.delete("all")
        self._img = rr_image(w, self.h, 16, t["panel"])
        self.create_image(0, 0, anchor="nw", image=self._img)
        self.create_text(18, self.h / 2, anchor="w", text=self.text, fill=t["muted"],
                         font=("Segoe UI", 9), width=w - 36)


FIELD_TEXT = {
    "ProductName": ("Название приложения", "Главное имя программы — показывается в свойствах файла."),
    "FileDescription": ("Описание", "Именно оно видно в диспетчере задач и списке процессов."),
    "CompanyName": ("Компания", "Название компании на вкладке «Подробно» в свойствах файла."),
    "LegalCopyright": ("Разработчик / копирайт", "Автор программы или строка вида © 2026 Имя."),
    "FileVersion": ("Версия файла", "Формат: 1.0.0.0"),
    "ProductVersion": ("Версия продукта", "Формат: 1.0.0.0"),
    "OriginalFilename": ("Оригинальное имя файла", "Имя .exe, под которым создавалась программа."),
    "InternalName": ("Внутреннее имя", "Служебное имя внутри файла, без пробелов."),
}


def run_gui():
    root = tk.Tk()
    root.title("EXE Editor")
    root.attributes("-alpha", 0.0)
    root.resizable(False, False)
    try:
        root.iconbitmap(resource("app_icon.ico"))
    except Exception:
        pass

    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    SX, SY = (sw - W) // 2, max((sh - H) // 2 - 20, 0)
    root.geometry("%dx%d+%d+%d" % (W, H, SX, SY))

    state = {"theme": "Royal Violet", "tab": 0}
    vars_ = {"src": tk.StringVar(), "icon": tk.StringVar(), "out": tk.StringVar(),
             **{k: tk.StringVar() for k, _ in VERSION_FIELDS}}
    refs = {}

    # ----- заголовок окна в цвет темы (Windows 10/11) -----
    def style_titlebar(t):
        try:
            root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
            dwm = ctypes.windll.dwmapi

            def put(attr, val):
                v = ctypes.c_int(val)
                dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), 4)
            put(20, 1)
            r, g, b = _hex(t["bg"]); put(35, r | (g << 8) | (b << 16))
            r, g, b = _hex(t["fg"]); put(36, r | (g << 8) | (b << 16))
        except Exception:
            pass

    # ----- действия -----
    def pick_src():
        p = filedialog.askopenfilename(title="Выберите .exe", filetypes=[("Executable", "*.exe")])
        if not p:
            return
        vars_["src"].set(p)
        base, ext = os.path.splitext(p)
        vars_["out"].set(base + "_edited" + ext)
        for k, v in read_version_info(p).items():
            vars_[k].set(v)

    def pick_icon():
        p = filedialog.askopenfilename(
            title="Выберите иконку",
            filetypes=[("Изображения", "*.ico *.png *.jpg *.jpeg *.bmp *.webp"), ("Все", "*.*")])
        if p:
            vars_["icon"].set(p)
            update_preview()

    def pick_out():
        p = filedialog.asksaveasfilename(defaultextension=".exe", filetypes=[("Executable", "*.exe")])
        if p:
            vars_["out"].set(p)

    def update_preview():
        c = refs.get("preview")
        if not c:
            return
        t = THEMES[state["theme"]]
        c.delete("all")
        c.create_image(0, 0, anchor="nw", image=rr_image(68, 68, 18, t["entry"], t["a"], 2))
        p = vars_["icon"].get().strip()
        try:
            from PIL import Image, ImageTk
            im = Image.open(p).convert("RGBA")
            im.thumbnail((46, 46), Image.LANCZOS)
            refs["thumb"] = ImageTk.PhotoImage(im)
            c.create_image(34, 34, image=refs["thumb"])
        except Exception:
            c.create_text(34, 34, text="нет", fill=t["muted"], font=("Segoe UI", 9))

    def apply():
        src, out = vars_["src"].get().strip(), vars_["out"].get().strip()
        if not src or not os.path.isfile(src):
            return messagebox.showerror("Ошибка", "Выберите исходный .exe файл.")
        if not out:
            return messagebox.showerror("Ошибка", "Укажите, куда сохранить результат.")
        fields = {k: vars_[k].get().strip() for k, _ in VERSION_FIELDS}
        if fields["ProductName"] and not fields["FileDescription"]:
            fields["FileDescription"] = fields["ProductName"]
        try:
            apply_changes(src, out, vars_["icon"].get().strip(), fields)
        except Exception as e:
            return messagebox.showerror("Ошибка", str(e))
        messagebox.showinfo("Готово", "Файл сохранён:\n" + out +
                            "\n\nЕсли иконка не обновилась — перезапустите Проводник "
                            "или очистите кэш иконок.")

    def set_theme(name):
        if name != state["theme"]:
            state["theme"] = name
            build()

    def switch_tab(i):
        old, new = refs["pages"][state["tab"]], refs["pages"][i]
        d = 1 if i > state["tab"] else -1
        state["tab"] = i
        old.place_forget()
        steps = 9

        def f(k):
            e = 1 - (1 - k / steps) ** 3
            new.place(x=int(d * 80 * (1 - e)), y=0, relwidth=1, relheight=1)
            if k < steps:
                root.after(12, f, k + 1)
        new.lift()
        f(0)

    # ----- построение интерфейса -----
    def build():
        t = THEMES[state["theme"]]
        bg = t["bg"]
        for w in root.winfo_children():
            w.destroy()
        root.configure(bg=bg)
        style_titlebar(t)

        main = tk.Frame(root, bg=bg, width=W, height=H)
        main.pack_propagate(False)
        main.place(relx=0.5, rely=0.5, anchor="center")
        refs["main"] = main

        # шапка
        head = tk.Canvas(main, width=W, height=HEAD_H, bg=bg, highlightthickness=0, bd=0)
        head.pack()
        head.create_image(0, 0, anchor="nw", image=header_bg(W, HEAD_H, _mix(t["a"], bg, 0.45), bg))
        ic = app_icon_image(64, 16)
        if ic:
            head.create_image(26, 18, anchor="nw", image=ic)
        head.create_text(106, 38, anchor="w", text="EXE Editor", fill="#FFFFFF",
                         font=("Segoe UI Semibold", 20))
        head.create_text(107, 68, anchor="w", fill=_mix(t["fg"], bg, 0.3), font=("Segoe UI", 9),
                         text="Иконка, название, компания и разработчик любого .exe")
        names = list(THEMES)
        for i, name in enumerate(names):
            tag = "tile%d" % i
            x = W - 24 - 90 + i * 50
            head.create_image(x, 20, anchor="nw", image=theme_tile(
                44, THEMES[name]["a"], THEMES[name]["b"], name == state["theme"]), tags=tag)
            head.tag_bind(tag, "<Button-1>", lambda e, n=name: set_theme(n))
            head.tag_bind(tag, "<Enter>", lambda e: head.config(cursor="hand2"))
            head.tag_bind(tag, "<Leave>", lambda e: head.config(cursor=""))
        head.create_text(W - 24, 78, anchor="e", text="Тема: " + state["theme"],
                         fill=_mix(t["fg"], bg, 0.3), font=("Segoe UI", 8))

        # вкладки
        Segmented(main, t, ["Файл и иконка", "Свойства программы"], state["tab"], switch_tab,
                  bg).pack(fill="x", padx=24, pady=(14, 12))

        stage = tk.Frame(main, bg=bg, height=STAGE_H)
        stage.pack(fill="x", padx=24)
        stage.pack_propagate(False)
        pages = [tk.Frame(stage, bg=bg), tk.Frame(stage, bg=bg)]
        refs["pages"] = pages
        pages[state["tab"]].place(x=0, y=0, relwidth=1, relheight=1)

        def block(parent, title, desc, pad=12):
            f = tk.Frame(parent, bg=bg)
            f.pack(fill="x", pady=(0, pad))
            tk.Label(f, text=title, bg=bg, fg=t["fg"], font=("Segoe UI Semibold", 10)
                     ).pack(anchor="w")
            tk.Label(f, text=desc, bg=bg, fg=t["muted"], font=("Segoe UI", 8),
                     wraplength=570, justify="left").pack(anchor="w", pady=(0, 5))
            return f

        def browse_row(parent, var, cmd):
            row = tk.Frame(parent, bg=bg)
            row.pack(fill="x")
            RButton(row, t, "Обзор", cmd, bg, primary=False, w=96, h=38).pack(side="right", padx=(10, 0))
            RField(row, t, var, bg).pack(side="left", fill="x", expand=True)
            return row

        # --- страница 1: файл и иконка ---
        p = pages[0]
        b = block(p, "Исходный .exe",
                  "Программа, которую нужно изменить. Оригинал не затрагивается — "
                  "все правки попадут в новую копию.")
        browse_row(b, vars_["src"], pick_src)

        b = block(p, "Новая иконка",
                  "Это изображение пользователь увидит у файла в Проводнике, на панели задач "
                  "и на ярлыке. Подойдёт PNG, JPG или ICO.", pad=14)
        row = tk.Frame(b, bg=bg)
        row.pack(fill="x")
        pv = tk.Canvas(row, width=68, height=68, bg=bg, highlightthickness=0, bd=0)
        pv.pack(side="left", padx=(0, 14))
        refs["preview"] = pv
        right = tk.Frame(row, bg=bg)
        right.pack(side="left", fill="x", expand=True)
        tk.Frame(right, bg=bg, height=14).pack()
        browse_row(right, vars_["icon"], pick_icon)
        update_preview()

        b = block(p, "Сохранить как", "Куда будет записан готовый файл с новой иконкой и данными.")
        browse_row(b, vars_["out"], pick_out)

        InfoBox(p, t, "Оригинальный файл не изменяется. После правки цифровая подпись .exe "
                      "сбрасывается — это нормально для любых редакторов ресурсов.", bg
                ).pack(fill="x", pady=(4, 0))

        # --- страница 2: свойства ---
        p = pages[1]

        def single(key):
            title, desc = FIELD_TEXT[key]
            b = block(p, title, desc, pad=8)
            RField(b, t, vars_[key], bg).pack(fill="x")

        def pair(k1, k2):
            row = tk.Frame(p, bg=bg)
            row.pack(fill="x", pady=(0, 8))
            row.columnconfigure((0, 1), weight=1, uniform="c")
            for c, k in enumerate((k1, k2)):
                title, desc = FIELD_TEXT[k]
                cell = tk.Frame(row, bg=bg)
                cell.grid(row=0, column=c, sticky="ew", padx=(0, 8) if c == 0 else (8, 0))
                tk.Label(cell, text=title, bg=bg, fg=t["fg"], font=("Segoe UI Semibold", 10)
                         ).pack(anchor="w")
                tk.Label(cell, text=desc, bg=bg, fg=t["muted"], font=("Segoe UI", 8),
                         wraplength=270, justify="left").pack(anchor="w", pady=(0, 5))
                RField(cell, t, vars_[k], bg).pack(fill="x")

        single("ProductName")
        single("FileDescription")
        single("CompanyName")
        single("LegalCopyright")
        pair("FileVersion", "ProductVersion")
        pair("OriginalFilename", "InternalName")

        RButton(main, t, "Применить", apply, bg, h=50, r=16,
                font=("Segoe UI Semibold", 12)).pack(fill="x", padx=24, pady=(14, 0))

    build()

    # ----- анимация появления (как открытие приложения на iPhone) -----
    def intro():
        steps = 26

        def f(k):
            e = 1 - (1 - k / steps) ** 3          # ease-out
            s = 0.88 + 0.12 * e
            w, h = int(W * s), int(H * s)
            root.geometry("%dx%d+%d+%d" % (w, h, SX + (W - w) // 2, SY + (H - h) // 2))
            root.attributes("-alpha", e)
            main = refs.get("main")
            if main is not None and main.winfo_exists():
                main.place_configure(y=int((1 - e) * 40))
            if k < steps:
                root.after(14, f, k + 1)
        f(0)

    def outro():
        steps = 10

        def f(k):
            e = k / steps
            s = 1 - 0.06 * e
            w, h = int(W * s), int(H * s)
            root.geometry("%dx%d+%d+%d" % (w, h, SX + (W - w) // 2, SY + (H - h) // 2))
            root.attributes("-alpha", 1 - e)
            if k < steps:
                root.after(12, f, k + 1)
            else:
                root.destroy()
        f(0)

    root.protocol("WM_DELETE_WINDOW", outro)
    root.after(60, intro)
    root.mainloop()


if __name__ == "__main__":
    if os.name != "nt":
        print("EXE Editor работает только в Windows.")
        sys.exit(1)
    run_gui()
