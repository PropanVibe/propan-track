#!/usr/bin/python3 -IB
"""Extract, check and compile the complete set of GNU gettext catalogs."""

import argparse
import gettext
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = Path("data/dev.propan.Track.desktop")
POT = Path("po/propan-track.pot")
PLURAL = {
    "ru": "nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && "
          "(n%100<10 || n%100>=20) ? 1 : 2);",
    "de": "nplurals=2; plural=(n != 1);",
    "es": "nplurals=2; plural=(n != 1);",
    "fr": "nplurals=2; plural=(n > 1);",
}


def run(*args):
    return subprocess.check_output(args, text=True, encoding="utf-8")


def template():
    extract = ("xgettext", "--from-code=UTF-8", "--add-location=file",
               "--no-wrap", "--output=-", "--keyword")
    python = run(*extract, "-LPython", "-k_", "-kpgettext:1c,2", "-kngettext:1,2",
                 *sorted(Path("propan_track").rglob("*.py"))).split("\n\n", 1)[1]
    desktop = run(*extract, "-LDesktop", "-kComment", "-kKeywords", DESKTOP).split("\n\n", 1)[1]
    return ('# Propan Track\n# SPDX-License-Identifier: MPL-2.0\n'
            'msgid ""\nmsgstr ""\n"Project-Id-Version: propan-track\\n"\n'
            '"Content-Type: text/plain; charset=UTF-8\\n"\n\n' + python + "\n" + desktop)


def compile_all(destination):
    entries = dict(line.split("=", 1) for line in DESKTOP.read_text().splitlines() if "=" in line)
    if set(Path("po").glob("*.po")) != {Path(f"po/{lang}.po") for lang in PLURAL}:
        raise SystemExit("Unexpected or missing PO files")
    for lang, plural in PLURAL.items():
        po = Path(f"po/{lang}.po")
        if run("msgattrib", "--only-obsolete", po) or run("msgattrib", "--only-fuzzy", po):
            raise SystemExit(f"{po}: obsolete or fuzzy translations")
        run("msgcmp", "--no-fuzzy-matching", po, POT)
        run("msgcmp", "--no-fuzzy-matching", "--use-untranslated", POT, po)
        target = destination / lang / "LC_MESSAGES/propan-track.mo"
        target.parent.mkdir(parents=True, exist_ok=True)
        run("msgfmt", "--check", "--statistics", "-o", target, po)
        with target.open("rb") as stream:
            catalog = gettext.GNUTranslations(stream)
        info = catalog.info()
        if (info["language"] != lang or info["plural-forms"] != plural or
                catalog.charset().upper() != "UTF-8"):
            raise SystemExit(f"{po}: incorrect header")
        for key in ("Comment", "Keywords"):
            if catalog.gettext(entries[key]) != entries.get(f"{key}[{lang}]"):
                raise SystemExit(f"{po}: incorrect desktop {key}")


def main():
    os.chdir(ROOT)
    os.environ.update(LC_ALL="C.UTF-8", LANGUAGE="C")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("update", "build"))
    args = parser.parse_args()
    for tool in ("xgettext", "msgmerge", "msgattrib", "msgcmp", "msgfmt"):
        if not shutil.which(tool):
            raise SystemExit(f"HELD missing GNU gettext tool {tool}")
    if args.action == "update":
        POT.write_text(template())
        for po in sorted(Path("po").glob("*.po")):
            run("msgmerge", "--no-wrap", "--backup=none", "--update", po, POT)
        return
    if POT.read_text() != template():
        raise SystemExit("Stale POT. Run ./scripts/catalogs.py update")
    build = Path("build")
    build.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=build) as tmp:
        compile_all(Path(tmp))
        for mo in Path(tmp).rglob("*.mo"):
            target = build / "locale" / mo.relative_to(tmp)
            target.parent.mkdir(parents=True, exist_ok=True)
            mo.replace(target)


if __name__ == "__main__":
    main()
