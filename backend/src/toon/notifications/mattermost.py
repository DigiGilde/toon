"""The Mattermost post about new feedback.

A line that counts the items and names the site, then a line per item with its
kind, its page, where it was given and a link into the admin interface. Never
the comment or who sent it: a post stays in the channel after Toon deletes the
item. The link asks for a session that may read the feedback.

The page comes from the visitor's browser and the title from whoever may name
the site, so neither may format the post, draw a link or call people in the
channel. Mattermost reads Markdown, and in a webhook also Slack's `<!channel>`.
"""

from __future__ import annotations

from urllib.parse import quote

from toon.notifications import texts
from toon.notifications.content import Batch, Item, page_shown

# Mattermost reads no mention, link or formatting in inline code, so only what
# ends the code or starts a Slack announcement is left to encode.
_NOT_IN_CODE = frozenset("`<>@")
_WORD_JOINER = "\u2060"
# What a character of a title becomes where Markdown would read it. A mention,
# an emoji, a link to a channel, a hashtag and a formula do not listen to a
# backslash, so a joiner separates their sign from the word. Slack's
# `<address|text>` and `<!channel>` are replaced before the Markdown is read,
# whatever stands between the brackets, so there the bracket itself goes.
_IN_TEXT = {
    **{c: "\\" + c for c in "\\`*_[]."},
    **{c: c + _WORD_JOINER for c in "@:#$"},
    "~": "\\~" + _WORD_JOINER,
    "<": "&lt;",
    "&": "&amp;",
}


def _as_code(page: str) -> str:
    """The page as inline code, percent-encoded where it could leave it."""
    return "`" + "".join(c if c.isprintable() and c not in _NOT_IN_CODE else quote(c) for c in page) + "`"


def _as_text(title: str) -> str:
    """The title as plain text in Markdown, looking the way it was typed."""
    return "".join(_IN_TEXT.get(c, c) for c in title if c.isprintable())


def _item_line(lang: str, batch: Batch, item: Item) -> str:
    where = "where.live" if item.preview_ref is None else "where.preview"
    line = texts.t(
        lang,
        "post.item",
        kind=texts.t(lang, f"kind.{item.kind}"),
        page=_as_code(page_shown(item)) if item.page_path else texts.t(lang, "page.home"),
        where=texts.t(lang, where, ref=item.preview_ref),
    )
    return f"- {line}. [{texts.t(lang, 'open')}]({batch.item_url(item)})"


def build_test_post(lang: str, *, site: str | None = None, group: str = "") -> str:
    """The text of a test message: for the channel of `site`, by its title, or
    without one for the channel of `group`, by its name."""
    if site is not None:
        return texts.t(lang, "test.site", site=_as_text(site))
    return texts.t(lang, "test.group", group=_as_text(group))


def build_post(batch: Batch, lang: str) -> str:
    """The text of one post about `batch`."""
    lang = texts.language(lang)
    count = len(batch.items)
    key = "subject.one" if count == 1 else "subject.many"
    lines = [texts.t(lang, key, count=count, site=_as_text(batch.title_shown)), ""]
    lines += [_item_line(lang, batch, item) for item in batch.listed]
    if batch.unlisted:
        more = texts.t(lang, "more", count=batch.unlisted)
        lines += ["", f"{more} [{texts.t(lang, 'open')}]({batch.tab_url})"]
    return "\n".join(lines)
