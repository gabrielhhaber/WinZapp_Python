"""What WhatsApp Web's contact information shows and `/contact/` does not carry,
as lines for the information window (#258): the username, the verified badge,
the business profile, and who manages the chat.

The data is the ``response`` of ``/contact-details/<jid>``, one shape for the
two engines (contactDetailsController.ts, neonize_bridge/contact_details.py).
Every field is optional: a missing or oddly typed one gives no line, never a
"no" or an "off". Nothing here touches the network or wx; the request is
main_window/contact_details.py.
"""

import re
from datetime import date, time

from core.locale_format import get_time_format

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_MONTHS = ("january", "february", "march", "april", "may", "june", "july",
           "august", "september", "october", "november", "december")
# WhatsApp writes it in the session's language, English on both engines:
# "Joined in March, 2019". Another wording gives no line.
_MEMBER_SINCE = re.compile(r"\b(" + "|".join(_MONTHS) + r")\b\W+(\d{4})\b", re.IGNORECASE)


def _text(value) -> str:
    """The text without control characters, line breaks kept as "\\n"."""
    if not isinstance(value, str):
        return ""
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(c for c in value if c == "\n" or c.isprintable()).strip()


def _texts(values) -> list:
    return [text for text in map(_text, values) if text] if isinstance(values, list) else []


def member_since(text):
    """The first day of the month WhatsApp names, or None."""
    match = _MEMBER_SINCE.search(text) if isinstance(text, str) else None
    if match is None or int(match.group(2)) < 1:
        return None
    return date(int(match.group(2)), _MONTHS.index(match.group(1).lower()) + 1, 1)


def _clock(minutes, fmt):
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not 0 <= minutes <= 1440:
        return ""
    return time(minutes // 60 % 24, minutes % 60).strftime(fmt)


def _day_value(entry, fmt, i18n) -> str:
    mode = entry.get("mode")
    if mode == "open_24h":
        return i18n.t("business_hours_open_24h")
    if mode == "appointment_only":
        return i18n.t("business_hours_appointment")
    shown = []
    for limits in entry.get("ranges") or ():
        times = [_clock(m, fmt) for m in limits] if isinstance(limits, list) else []
        if len(times) == 2 and all(times):
            text = i18n.t("business_hours_range").format(open=times[0], close=times[1])
            if text not in shown:       # WhatsApp repeats a range at times
                shown.append(text)
    return ", ".join(shown)


def hours_lines(hours, i18n) -> list:
    """One line per day of the week, Monday first. A day the business left out
    is closed, as WhatsApp Web shows it; no lines when it gave no hours."""
    given = {entry.get("day"): entry for entry in hours if isinstance(entry, dict)} \
        if isinstance(hours, list) else {}
    if not any(day in given for day in WEEKDAYS):
        return []
    fmt = get_time_format(i18n.t("time_fmt"))
    names = {"mon": i18n.t("weekday_mon"), "tue": i18n.t("weekday_tue"),
             "wed": i18n.t("weekday_wed"), "thu": i18n.t("weekday_thu"),
             "fri": i18n.t("weekday_fri"), "sat": i18n.t("weekday_sat"),
             "sun": i18n.t("weekday_sun")}
    lines = [f"{i18n.t('business_hours_label')}:"]
    for day in WEEKDAYS:
        if day not in given:
            lines.append(f"{names[day]}: {i18n.t('business_hours_closed')}")
            continue
        value = _day_value(given[day], fmt, i18n)
        if value:                       # an entry that cannot be read says nothing
            lines.append(f"{names[day]}: {value}")
    return lines


def business_lines(business, i18n) -> list:
    """The business profile, in the order WhatsApp Web shows it."""
    if not isinstance(business, dict):
        return []
    lines = []
    categories = _texts(business.get("categories"))
    if categories:
        lines.append(f"{i18n.t('business_category_label')}: {', '.join(categories)}")
    description = _text(business.get("description"))
    if description:
        lines.append(f"{i18n.t('business_description_label')}: {description}")
    lines.extend(hours_lines(business.get("hours"), i18n))
    address = _text(business.get("address"))
    if address:
        lines.append(f"{i18n.t('business_address_label')}: {address}")
    email = _text(business.get("email"))
    if email:
        lines.append(f"{i18n.t('business_email_label')}: {email}")
    for site in _texts(business.get("websites")):
        lines.append(f"{i18n.t('business_website_label')}: {site}")
    since = member_since(business.get("memberSince"))
    if since:
        lines.append(i18n.t("business_member_since").format(date=since.strftime("%m/%Y")))
    return lines


def contact_details_lines(details, i18n) -> list:
    """The lines that follow the name, number and account type."""
    if not isinstance(details, dict):
        return []
    lines = []
    username = _text(details.get("username")).lstrip("@")
    if username:
        lines.append(f"{i18n.t('contact_username_label')}: @{username}")
    if details.get("verified") is True:
        lines.append(i18n.t("contact_verified_badge"))
    lines.extend(business_lines(details.get("business"), i18n))
    return lines


def advanced_privacy_lines(details, i18n) -> list:
    """Said only when on: an engine that cannot tell answers None."""
    on = isinstance(details, dict) and details.get("advancedPrivacy") is True
    return [i18n.t("contact_advanced_privacy_on")] if on else []
