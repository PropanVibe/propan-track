"""Run each language in a fresh system interpreter, away from the checkout."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = """
import os
import sys
before = os.environ.copy()
sys.path.insert(0, sys.argv[1])
from propan_track.localization import _, filename
from propan_track.core.models import TrackSnapshot
from propan_track.core.search import copy_formats
t = TrackSnapshot(title='🎧 {n} <x>', source_uri='https://example.org/a_%20b')
assert list(copy_formats(t).items()) == [
    ('text_with_link', t.title + '\\n' + t.source_uri), ('copy_link', t.source_uri)]
assert filename(t, artwork=True).endswith(' — 🎧 {n} _x_.png')
assert _('Absent {name}').format(name=t.title) == 'Absent ' + t.title
assert os.environ == before
print(_('Copy text'), _('Could not write the PNG'), filename(TrackSnapshot()),
      filename(TrackSnapshot(), artwork=True), sep='|')
"""


class Catalogs(unittest.TestCase):
    def sample(self, root=ROOT, **env):
        with tempfile.TemporaryDirectory() as cwd:
            return subprocess.check_output([sys.executable, '-ISB', '-c', SCRIPT, root],
                                           cwd=cwd, env=env, encoding='utf-8').strip()

    def test_environment(self):
        en = 'Copy text|Could not write the PNG|Card.png|Cover.png'
        ru = 'Копировать текст|Не удалось записать PNG|Карточка.png|Обложка.png'
        de = 'Text kopieren|PNG konnte nicht geschrieben werden|Karte.png|Cover.png'
        es = 'Copiar texto|No se pudo escribir el PNG|Tarjeta.png|Portada.png'
        fr = 'Copier le texte|Impossible d’écrire le PNG|Fiche.png|Pochette.png'
        for locale, expected in (('en_GB', en), ('ru_RU', ru), ('de_DE', de), ('es_MX', es),
                                 ('fr_CA', fr), ('it_IT', en), ('C', en), ('POSIX', en)):
            with self.subTest(locale=locale):
                self.assertEqual(self.sample(LANG=locale if locale in ('C', 'POSIX') else locale+'.UTF-8'), expected)
        self.assertEqual(self.sample(LANG='ru', LC_MESSAGES='de'), de)
        self.assertEqual(self.sample(LANG='ru', LC_MESSAGES='de', LC_ALL='fr'), fr)
        for language, expected in (
                ('en_US:ru', en), ('en:de', en), ('en_GB:fr', en), ('en_US.UTF-8:ru', en),
                ('ru:en', ru), ('de:en', de), ('it:en:ru', en), ('it:es_MX:fr', es),
                ('fr_CA', fr), ('zz', en)):
            with self.subTest(language=language):
                self.assertEqual(self.sample(LANGUAGE=language, LC_ALL='ru_RU.UTF-8'), expected)

    def test_missing_source_catalog(self):
        with tempfile.TemporaryDirectory() as root:
            shutil.copytree(ROOT/'propan_track', Path(root)/'propan_track')
            self.assertEqual(self.sample(root, LANG='ru_RU.UTF-8'),
                             'Copy text|Could not write the PNG|Card.png|Cover.png')
            shutil.copytree(ROOT/'build/locale/de', Path(root)/'build/locale/de')
            self.assertEqual(self.sample(root, LANGUAGE='ru:de'),
                             'Text kopieren|PNG konnte nicht geschrieben werden|Karte.png|Cover.png')
            self.assertEqual(self.sample(root, LANGUAGE='ru:en:de'),
                             'Copy text|Could not write the PNG|Card.png|Cover.png')
