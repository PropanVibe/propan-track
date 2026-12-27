#!/usr/bin/python3 -IB
"""Manage the single user desktop override and one reversible change."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile

from gi.repository import Gio, GLib

ROOT = Path(__file__).resolve().parents[1]
APP = "dev.propan.Track"
NAME = APP + ".desktop"
TARGET = Path(GLib.get_user_data_dir(), "applications", NAME)
BACKUP = Path(GLib.get_user_state_dir(), APP, "launcher.json")
TEMPLATE = (ROOT / "data" / NAME).read_text()
# Freeze historical templates independently of future desktop fields.
RELEASE_2 = """[Desktop Entry]
Type=Application
Name=Propan Track
Name[ru]=Propan Track
Comment=Copy track details and save music cards as PNG
Comment[ru]=Копируйте сведения о треке и сохраняйте музыкальные карточки в PNG
Comment[de]=Titelinformationen kopieren und Musikkarten als PNG speichern
Comment[es]=Copia los datos de la pista y guarda tarjetas musicales en PNG
Comment[fr]=Copiez les informations du morceau et enregistrez des fiches musicales en PNG
Exec=propan-track
Icon=dev.propan.Track
Terminal=false
Categories=AudioVideo;Audio;GTK;
StartupNotify=true
X-GNOME-UsesNotifications=false
"""
RELEASE_1 = RELEASE_2[:RELEASE_2.index("Comment=")] + """Comment=Copy track details or a music card and save it as PNG
Comment[ru]=Копируйте сведения о треке или музыкальную карточку и сохраняйте её в PNG
Comment[de]=Titelinfos oder eine Musikkarte kopieren und die Karte als PNG speichern
Comment[es]=Copie los datos de la pista o una tarjeta musical y guárdela como PNG
Comment[fr]=Copiez les informations du morceau ou une fiche musicale et enregistrez-la au format PNG
""" + RELEASE_2[RELEASE_2.index("Exec="):]
# Exact pre-translation template for existing managed entries and rollback.
PREVIOUS = "".join(line for line in RELEASE_1.splitlines(keepends=True)
                   if not line.startswith("Comment[") or line.startswith("Comment[ru]="))
TEMPLATES = (TEMPLATE, RELEASE_2, RELEASE_1, PREVIOUS)
MARK = "X-Propan-Track-Managed=true\n"


def entry(root, managed=True, template=TEMPLATE):
    # Exec has two escape layers and field codes. Icon is a key-file string.
    command = str(root / "scripts/run.sh")
    if any(ord(c) < 32 for c in command):
        raise ValueError("Недопустимый символ в пути")
    for char in ('\\', '"', '$', chr(96)):
        command = command.replace(char, '\\' + char)
    command = command.replace('\\', '\\\\').replace('%', '%%')
    icon = str(root / "data" / (APP + ".svg")).replace('\\', '\\\\')
    # Gio checks the first executable before expanding %% field codes.
    prefix = "/usr/bin/env " if managed and "%" in command else ""
    return template.replace("Exec=propan-track", f'Exec={prefix}"{command}"').replace(
        "Icon=" + APP, "Icon=" + icon) + (MARK if managed else "")


def current():
    try:
        info = TARGET.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > 65536:
        raise ValueError("Чужой файл, ссылка или неожиданный размер ярлыка")
    return [TARGET.read_bytes().decode(), stat.S_IMODE(info.st_mode)]


def check_source(root):
    root = root.resolve()
    if (not (root / ".git").is_dir() or
            (root / ".git/HEAD").read_text().strip() != "ref: refs/heads/main" or
            root.is_relative_to(Path.home()/".codex/worktrees") or
            (root.is_relative_to("/tmp") and not root.is_relative_to(Path.home()))):
        raise ValueError(f"Нужен постоянный репозиторий на main: {root}")
    for name in ("scripts/run.sh", "propan_track/__main__.py", "data/" + APP + ".svg"):
        path = root / name
        if not path.is_file() or not os.access(path, os.X_OK if name.endswith(".sh") else os.R_OK):
            raise ValueError(f"Недоступен {path}")


def recognized(data, *, restoring=False):
    key = GLib.KeyFile()
    key.load_from_data(data, len(data.encode()), GLib.KeyFileFlags.NONE)
    icon = Path(key.get_string("Desktop Entry", "Icon"))
    if icon.is_absolute():
        for managed in (True, False):
            if any(data == entry(icon.parent.parent, managed, t) for t in TEMPLATES):
                if restoring:
                    check_source(icon.parent.parent)
                return "source" if managed else "legacy"
    raise ValueError("Неизвестный ярлык, замена отменена")


def write(path, data, mode, validate=False):
    f = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".", suffix=".desktop", delete=False)
    tmp = Path(f.name)
    try:
        with f:
            f.write(data.encode())
            f.flush()
            os.fchmod(f.fileno(), mode)
            os.fsync(f.fileno())
        if validate:
            subprocess.run(["desktop-file-validate", tmp], check=True)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def install(value, *, validate=True):
    if value is None:
        TARGET.unlink()
    else:
        write(TARGET, *value, validate=validate)


def effective(expected=...):
    # Even loading the temporary file with Gio can cache the pre-replace choice.
    # Compare Gio's lookup by ID with the installed file after replacement.
    try:
        app = Gio.DesktopAppInfo.new(NAME)
    except TypeError:
        app = None
    path = Path(app.get_filename()) if app else None
    # Status accepts any choice. A rollback without a package expects no entry.
    if expected is not ...:
        if path != expected or (app and not app.should_show()):
            raise ValueError("Gio не выбрал ожидаемый ярлык")
        if app:
            try:
                direct = Gio.DesktopAppInfo.new_from_filename(str(path))
            except TypeError:
                raise ValueError("Gio не принимает ярлык")
            if any(app.get_string(k) != direct.get_string(k) for k in ("Exec", "Icon")):
                raise ValueError("Команда или значок Gio не совпадают с ярлыком")
    if not app:
        return "Ярлык не найден"
    mode = recognized(current()[0]) if path == TARGET else (
        "package" if app.get_commandline() == "propan-track" else "unknown")
    return f"{mode} {path} {app.get_commandline()} {app.get_string('Icon')} visible= {app.should_show()}"


def owner():
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        def query(method):
            return bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus",
                                 "org.freedesktop.DBus", method, GLib.Variant("(s)", (APP,)),
                                 None, Gio.DBusCallFlags.NONE, 1500, None).unpack()[0]
        print("owner PID:", query("GetConnectionUnixProcessID") if query("NameHasOwner") else "none")
    except GLib.Error:
        print("owner PID: unknown")


def change(action):
    previous = current()
    kind = recognized(previous[0]) if previous else None
    if action == "activate":
        check_source(ROOT)
        new = [entry(ROOT), 0o644]
    elif action == "package":
        if previous and kind != "source":
            raise ValueError("Можно убрать только управляемый ярлык")
        new = None
    else:
        saved = json.loads(BACKUP.read_text())
        if saved["target"] != str(TARGET) or saved["after"] != previous:
            raise ValueError("Ярлык изменился после активации")
        new = saved["before"]
        if new is not None:
            recognized(new[0], restoring=True)

    expected = TARGET
    if new is None:
        expected = next((p for d in GLib.get_system_data_dirs()
                         if (p := Path(d, "applications", NAME)).is_file()), None)
        if not expected and action == "package":
            raise ValueError("Не найден пакетный ярлык Propan Track")
        if expected and (expected.read_text() not in TEMPLATES or not shutil.which("propan-track")):
            raise ValueError("Не найден доступный пакетный ярлык Propan Track")
    if not shutil.which("desktop-file-validate"):
        raise ValueError("Нужен desktop-file-validate из desktop-file-utils")
    if previous == new:
        if new:
            subprocess.run(["desktop-file-validate", TARGET], check=True)
        print(effective(expected))
        return
    record = None
    if action != "rollback":
        record = json.dumps(dict(target=str(TARGET), before=previous, after=new))
    try:
        install(new)
        result = effective(expected)
        if current() != new:
            raise ValueError("Ярлык изменён извне")
        # Commit the record last. Until this replace succeeds the old one is intact.
        if record:
            write(BACKUP, record, 0o600)
    except Exception as failure:
        try:
            actual = current()
            if actual == new:
                install(previous, validate=False)
            elif actual != previous:
                raise ValueError("Ярлык изменён извне")
        except Exception as recovery:
            raise ValueError(f"{failure}. Не удалось восстановить {TARGET}: {recovery}") from recovery
        raise
    print(result)
    print("Изменён", TARGET)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["status", "activate", "rollback", "package"],
                        nargs="?", default="status")
    action = parser.parse_args().action
    if action == "status":
        print(effective())
        owner()
    else:
        TARGET.parent.mkdir(parents=True, exist_ok=True)
        BACKUP.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (BACKUP.parent / "launcher.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            change(action)


if __name__ == "__main__":
    try:
        main()
    except (OSError, GLib.Error, ValueError, KeyError, TypeError, IndexError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Ошибка управления ярлыком: {error}")
