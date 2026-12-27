"""What is announced after several text messages were copied.

One message keeps its own announcement. Several say how many, in the form
the language needs: the catalogs carry one sentence per CLDR plural category
(`messages_copied_count_one`, `_few`, `_many` ...), picked by the same
`plural_category` as the spoken durations, because the translation API has no
gettext plural entries. Pure logic, no wx.
"""

from core.spoken_duration import plural_category

SINGLE_KEY = "messages_copied_bulk"


def copied_messages_text(count: int, translate, language: str) -> str:
    """The announcement for *count* messages copied to the clipboard.

    *translate* is ``i18n.t``; *language* picks the plural category.
    """
    if count <= 1:
        return translate(SINGLE_KEY)
    key = f"messages_copied_count_{plural_category(language, count)}"
    return translate(key).format(count=count)
