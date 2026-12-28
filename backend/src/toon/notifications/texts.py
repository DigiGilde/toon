"""The words of a feedback notification, in Dutch and in English.

An email goes out in the language its member chose on their profile
(`members.language`) and in Dutch when they chose none: there is no
browser to ask, and most members are Dutch civil servants. A Mattermost post
goes out in the language chosen with the webhook. The labels are the admin
interface's own ("Punt", "Gebied"). The heading says "feedbackpunten": among
the other mail or posts of a channel "opmerkingen" could be about anything.

`EN` is typed against `NL`, and test_notifications.py holds the two to the
same keys and placeholders.
"""

from __future__ import annotations

from datetime import datetime
from typing import Final

from toon.slug_window import AMSTERDAM

LANGUAGES: Final[tuple[str, ...]] = ("nl", "en")
FALLBACK: Final[str] = "nl"

NL: Final[dict[str, str]] = {
    "subject.one": "Nieuwe feedback op {site}",
    "subject.many": "{count} nieuwe feedbackpunten op {site}",
    "intro.one": "Er is nieuwe feedback op {title} ({site}):",
    "intro.many": "Er zijn {count} nieuwe feedbackpunten op {title} ({site}):",
    "kind.page": "Hele pagina",
    "kind.point": "Punt",
    "kind.area": "Gebied",
    "kind.text": "Tekst",
    "page.home": "de startpagina",
    "where.live": "de live site",
    "where.preview": "preview {ref}",
    "item": "{kind} op {page}, {where}, {time}",
    "post.item": "{kind} op {page}, {where}",
    "screenshot": "met schermafbeelding",
    "time": "{date} om {clock} (Nederlandse tijd)",
    "more": "En nog {count} op het tabblad Feedback:",
    "why": (
        "Je krijgt deze e-mail omdat je e-mail over nieuwe feedback hebt aangezet, voor deze site, "
        "voor de groep of op je profiel. Zet het uit bij Feedbackinstellingen, "
        "op het tabblad Feedback van de site:"
    ),
    "why.profile": "of op je profiel:",
    "open": "Openen in Toon",
    "test.site": "Dit is een testbericht van Toon. Hier komen meldingen over nieuwe feedback op {site}.",
    "test.group": (
        "Dit is een testbericht van Toon. Hier komen meldingen over nieuwe feedback op de sites van {group}."
    ),
}

EN: Final[dict[str, str]] = {
    "subject.one": "New feedback on {site}",
    "subject.many": "{count} new feedback items on {site}",
    "intro.one": "There is new feedback on {title} ({site}):",
    "intro.many": "There are {count} new feedback items on {title} ({site}):",
    "kind.page": "Whole page",
    "kind.point": "Point",
    "kind.area": "Area",
    "kind.text": "Text",
    "page.home": "the home page",
    "where.live": "the live site",
    "where.preview": "preview {ref}",
    "item": "{kind} on {page}, {where}, {time}",
    "post.item": "{kind} on {page}, {where}",
    "screenshot": "with screenshot",
    "time": "{date} at {clock} (Amsterdam time)",
    "more": "And {count} more on the Feedback tab:",
    "why": (
        "You get this email because you turned on email about new feedback, for this site, for its group "
        "or on your profile. Turn it off under Feedback settings, on the Feedback tab of the site:"
    ),
    "why.profile": "or on your profile:",
    "open": "Open in Toon",
    "test.site": "This is a test message from Toon. Notifications of new feedback on {site} will appear here.",
    "test.group": (
        "This is a test message from Toon. Notifications of new feedback on the sites of {group} will appear here."
    ),
}

_CATALOGUES: Final[dict[str, dict[str, str]]] = {"nl": NL, "en": EN}


def language(choice: str | None) -> str:
    return choice if choice in _CATALOGUES else FALLBACK


def t(lang: str, key: str, **values: object) -> str:
    return _CATALOGUES[language(lang)][key].format(**values)


def when(lang: str, moment: datetime) -> str:
    """The moment in Amsterdam time, written the way each language writes a date."""
    local = moment.astimezone(AMSTERDAM)
    day = local.strftime("%d-%m-%Y") if language(lang) == "nl" else local.strftime("%Y-%m-%d")
    return t(lang, "time", date=day, clock=local.strftime("%H:%M"))
