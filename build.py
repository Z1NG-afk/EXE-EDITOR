"""
Билдер: собирает EXE Editor в один .exe (PyInstaller).
Запуск:  python build.py
Опции:   python build.py --name MyEditor --company "My Studio" --icon my.ico
"""
import argparse
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)


def run(cmd):
    print(">", " ".join(cmd))
    subprocess.check_call(cmd)


def make_default_icon(path):
    """Рисует иконку в цветах Royal Violet (#9303C5 -> #02060E)."""
    from PIL import Image, ImageDraw
    size = 256
    grad = Image.new("RGBA", (size, size))
    px = grad.load()
    c1, c2 = (0x93, 0x03, 0xC5), (0x02, 0x06, 0x0E)
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * size)
            px[x, y] = tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3)) + (255,)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((8, 8, size - 8, size - 8), 56, fill=255)
    icon = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    icon.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(icon)
    d.rounded_rectangle((70, 70, 186, 186), 18, outline=(255, 255, 255, 235), width=10)
    d.line((92, 128, 164, 128), fill=(213, 50, 7, 255), width=12)
    icon.save(path, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="ExeEditor", help="имя итогового exe")
    ap.add_argument("--icon", default="", help="свой .ico для программы")
    ap.add_argument("--company", default="", help="компания в свойствах exe")
    ap.add_argument("--version", default="1.0.0.0")
    ap.add_argument("--console", action="store_true", help="показывать консоль")
    args = ap.parse_args()

    if os.name != "nt":
        sys.exit("Сборку нужно запускать в Windows.")

    run([sys.executable, "-m", "pip", "install", "--upgrade", "pyinstaller", "pillow"])

    icon = args.icon or os.path.join(HERE, "app_icon.ico")
    if not os.path.isfile(icon):
        make_default_icon(icon)

    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile",
           "--name", args.name, "--icon", icon,
           "--add-data", os.path.join(HERE, "app_icon.ico") + os.pathsep + ".",
           "--add-data", os.path.join(HERE, "app_icon.png") + os.pathsep + ".",
           "exe_editor.py"]
    if not args.console:
        cmd.insert(-1, "--windowed")
    run(cmd)

    exe = os.path.join(HERE, "dist", args.name + ".exe")

    # Прописываем компанию/версию в сам билд при помощи нашего же редактора
    if args.company and os.path.isfile(exe):
        from exe_editor import apply_changes
        tmp = exe + ".tmp.exe"
        apply_changes(exe, tmp, "", {
            "ProductName": args.name, "FileDescription": args.name,
            "CompanyName": args.company, "LegalCopyright": "© " + args.company,
            "FileVersion": args.version, "ProductVersion": args.version,
            "OriginalFilename": args.name + ".exe", "InternalName": args.name,
        })
        os.replace(tmp, exe)

    for d in ("build",):
        shutil.rmtree(os.path.join(HERE, d), ignore_errors=True)
    spec = os.path.join(HERE, args.name + ".spec")
    if os.path.isfile(spec):
        os.remove(spec)
    print("\nГотово ->", exe)


if __name__ == "__main__":
    main()
