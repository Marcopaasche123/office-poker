"""Forgiving inputs for times ("6pm", "6:30", "18:30") and lengths ("4h30", "2:15", "90m")."""

import re
from datetime import time

from django import forms
from django.core.exceptions import ValidationError
from unfold.widgets import UnfoldAdminTextInputWidget

_TIME_RE = re.compile(
    r"^\s*(?P<h>\d{1,2})(?:[:.h ]?(?P<m>\d{2}))?\s*(?P<ap>a\.?m\.?|p\.?m\.?|a|p)?\s*$",
    re.IGNORECASE,
)


def parse_time(text):
    """
    Read a clock time the way people type it.

    6pm, 6 pm, 6:30pm, 6.30pm, 18, 18:30, 1830, 1am, 00:30
    A bare hour with no am/pm is read the way a poker night runs:
    5 to 11 ("6", "7:30") is evening, 1 to 4 ("1", "2:30") is after midnight.
    Typing am/pm, or a leading zero ("06:00"), always wins.
    """
    m = _TIME_RE.match(text or "")
    if not m:
        raise ValidationError("Write the time like 6pm, 6:30pm or 18:30.")
    raw_h = m.group("h")
    h, mins = int(raw_h), int(m.group("m") or 0)
    ap = (m.group("ap") or "").lower().replace(".", "")
    if mins > 59:
        raise ValidationError("Minutes go up to 59.")
    if ap:
        if not 1 <= h <= 12:
            raise ValidationError("With am/pm, the hour goes from 1 to 12.")
        if ap.startswith("p") and h != 12:
            h += 12
        elif ap.startswith("a") and h == 12:
            h = 0
    elif 5 <= h <= 11 and not raw_h.startswith("0"):
        h += 12  # "6" means 6pm at a poker night; "1" stays 1am; "06" or "6am" means morning
    if h > 23:
        raise ValidationError("That hour doesn't exist.")
    return time(h, mins)


def format_time(t):
    """time(18, 0) -> '6pm', time(18, 30) -> '6:30pm', time(0, 15) -> '12:15am'."""
    h12 = t.hour % 12 or 12
    suffix = "am" if t.hour < 12 else "pm"
    return f"{h12}{suffix}" if t.minute == 0 else f"{h12}:{t.minute:02d}{suffix}"


_DURATION_RE = re.compile(
    r"^\s*(?:(?P<h>\d+)\s*(?:h|hr|hrs|hours?|:)\s*)?(?:(?P<m>\d+)\s*(?:m|min|mins|minutes?)?)?\s*$",
    re.IGNORECASE,
)


def parse_minutes(text):
    """4h30, 4h 30m, 4:30, 270m, 90 min -> minutes. A plain number like 4 or 4.5 means hours."""
    text = (text or "").strip()
    if not text:
        return None
    plain = re.fullmatch(r"\d+(?:[.,]\d+)?", text)
    if plain:
        return round(float(text.replace(",", ".")) * 60)
    m = _DURATION_RE.match(text)
    if not m or not (m.group("h") or m.group("m")):
        raise ValidationError("Write the length like 4h30, 4:30 or 270m.")
    return int(m.group("h") or 0) * 60 + int(m.group("m") or 0)


def format_minutes(minutes):
    if minutes is None:
        return ""
    return f"{minutes // 60}h{minutes % 60:02d}" if minutes % 60 else f"{minutes // 60}h"


class EasyTimeWidget(UnfoldAdminTextInputWidget):
    def __init__(self, attrs=None):
        super().__init__(attrs={"placeholder": "e.g. 6pm", "autocomplete": "off", "size": 8, **(attrs or {})})

    def format_value(self, value):
        if isinstance(value, time):
            return format_time(value)
        return super().format_value(value)


class EasyTimeField(forms.Field):
    widget = EasyTimeWidget

    def to_python(self, value):
        if value in (None, "") or isinstance(value, time):
            return value or None
        return parse_time(str(value))


class MinutesWidget(UnfoldAdminTextInputWidget):
    def __init__(self, attrs=None):
        super().__init__(attrs={"placeholder": "e.g. 4h30", "autocomplete": "off", "size": 8, **(attrs or {})})

    def format_value(self, value):
        if isinstance(value, int):
            return format_minutes(value)
        return super().format_value(value)


class MinutesField(forms.Field):
    widget = MinutesWidget

    def to_python(self, value):
        if value in (None, "") or isinstance(value, int):
            return value if value != "" else None
        return parse_minutes(str(value))


# What an empty box shows. For a player, empty means "the session's start/end".
TIME_PLACEHOLDERS = {"start_time": "6pm", "end_time": "1am", "arrived_at": "start", "left_at": "end"}


class EasyTimesMixin:
    """For ModelAdmins and inlines: every time field takes '6pm', every *_minutes field takes '4h30'."""

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        from django.db import models

        if isinstance(db_field, models.TimeField):
            return EasyTimeField(
                required=not db_field.blank,
                label=db_field.verbose_name.capitalize(),
                help_text=db_field.help_text,
                widget=EasyTimeWidget(attrs={"placeholder": TIME_PLACEHOLDERS.get(db_field.name, "6pm")}),
            )
        if db_field.name.endswith("_minutes"):
            return MinutesField(
                required=not db_field.blank, label=db_field.verbose_name.capitalize(), help_text=db_field.help_text
            )
        return super().formfield_for_dbfield(db_field, request, **kwargs)
