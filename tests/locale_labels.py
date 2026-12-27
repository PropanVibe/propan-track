"""Independent UI expectations. No imports from the product or its catalogs."""

from os import environ

LOCALES = ("en_GB", "ru_RU", "de_DE", "es_MX", "fr_CA")


def expected(en, ru, de, es, fr):
    locale = environ.get("LC_ALL", environ["LANG"]).split(".")[0]
    return (en, ru, de, es, fr)[LOCALES.index(locale)]


COPY = expected("Copy text", "Копировать текст", "Text kopieren", "Copiar texto", "Copier le texte")
CARD = expected("Copy card", "Копировать карточку", "Karte kopieren", "Copiar tarjeta", "Copier la fiche")
EDIT = expected("Edit details", "Исправить сведения", "Angaben bearbeiten", "Editar datos", "Modifier les informations")
TITLE = expected("Title", "Название", "Titel", "Título", "Titre")
ARTIST = expected("Artist", "Исполнитель", "Interpret", "Artista", "Artiste")
ALBUM = expected("Album", "Альбом", "Album", "Álbum", "Album")
TRACK = expected("Track title", "Название трека", "Titelname", "Título de la pista", "Titre du morceau")
PLAY = expected("Playing", "Играет", "Spielt", "Suena", "Lecture")
BACK = expected("Back to current track", "К текущему треку", "Zum aktuellen Titel",
                "Volver a la pista actual", "Retour au morceau en cours")
TEXT_DESCRIPTION = expected('Copy text to the clipboard', 'Текст в буфер обмена',
                            'Text in die Zwischenablage kopieren', 'Copiar texto al portapapeles',
                            'Copier le texte dans le presse-papiers')
IMAGE_DESCRIPTION = expected('Copy PNG image to the clipboard', 'Изображение PNG в буфер обмена',
                             'PNG-Bild in die Zwischenablage kopieren',
                             'Copiar imagen PNG al portapapeles',
                             'Copier l’image PNG dans le presse-papiers')
IMAGE_MENU = expected('Card and cover art', 'Карточка и обложка', 'Karte und Cover', 'Tarjeta y portada',
                      'Fiche et pochette')
TEXT_MENU = expected('Text formats, search and source', 'Форматы текста, поиск и источник',
                     'Textformate, Suche und Quelle', 'Formatos de texto, búsqueda y fuente',
                     'Formats de texte, recherche et source')
EMPTY = expected('No sources', 'Нет источников', 'Keine Quellen', 'Sin fuentes', 'Aucune source')
SOURCE = expected('Source', 'Источник', 'Quelle', 'Fuente', 'Source')
SOURCE_STATUS = expected('Source status', 'Состояние источника', 'Quellenstatus', 'Estado de la fuente',
                         'État de la source')
TRACK_CARD = expected('Track card', 'Карточка трека', 'Titelkarte', 'Tarjeta de la pista',
                      'Fiche du morceau')
NO_COVER = expected('No cover art', 'Без обложки', 'Kein Cover', 'Sin portada', 'Sans pochette')
DURATION = expected('Duration', 'Длительность', 'Dauer', 'Duración', 'Durée')
SELECTED = expected('Selected', 'Выделено', 'Markiert', 'Selección', 'Sélection')
SLOGAN = expected("Music worth sharing", "Музыка, которой хочется поделиться", "Musik, die man teilen möchte",
                  "Música que quieres compartir", "De la musique à partager")
DEVELOPER = expected("Developer", "Разработчик", "Entwickler", "Desarrollador", "Développeur")
VERSION_COPY = expected("Copy version", "Копировать версию", "Version kopieren", "Copiar versión", "Copier la version")
VERSION_DONE = expected("Version copied", "Версия скопирована", "Version kopiert", "Versión copiada", "Version copiée")
SOURCE_CODE = expected("Source code", "Исходный код", "Quellcode", "Código fuente", "Code source")
SUPPORT = expected("Support the project", "Поддержать проект", "Projekt unterstützen",
                   "Apoyar el proyecto", "Soutenir le projet")
