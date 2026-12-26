"""The Mattermost post about new feedback.

One line that says there is new feedback on a site, and a link into the
admin interface. Nothing a visitor wrote goes in, neither the comment nor the
page path: a post stays in the channel after Toon deletes the item, and
Mattermost would render visitor text as Markdown and mentions. The link asks
for a session that may read the feedback.
"""

from __future__ import annotations

from toon.notifications import texts
from toon.notifications.content import Batch


def build_post(batch: Batch, lang: str) -> str:
    """The text of one post about `batch`: to the item when it is the only
    one, else to the site's Feedback tab."""
    lang = texts.language(lang)
    count = len(batch.items)
    notice = texts.t(
        lang, "subject.one" if count == 1 else "subject.many", count=count, site=batch.site_label
    )
    url = batch.item_url(batch.items[0]) if count == 1 else batch.tab_url
    return f"{notice}. [{texts.t(lang, 'open')}]({url})"
