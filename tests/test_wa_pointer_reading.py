"""The screen reader's mouse reading over the drawn bubbles
(client/ui/wa_views/pointer_reading.py), against a stub view: no window."""
from types import SimpleNamespace

import pytest

wx = pytest.importorskip("wx")

from ui.wa_views.pointer_reading import BubblesAccessible  # noqa: E402

#: (row, top, height) on screen: the list is scrolled past row 0.
ON_SCREEN = [(1, -10, 60), (2, 50, 40)]


class View:
    def __init__(self, texts):
        self.lst = SimpleNamespace(GetItemCount=lambda: len(texts), GetItemText=lambda i: texts[i])

    def GetClientSize(self):
        return wx.Size(400, 300)

    def ScreenToClient(self, point):
        return wx.Point(point.x - 100, point.y - 200)

    def ClientToScreen(self, point):
        return wx.Point(point.x + 100, point.y + 200)

    def hit(self, y):
        return next((index for index, top, tall in ON_SCREEN if top <= y < top + tall), -1)

    def list_name(self):
        return "Messages"

    @property
    def scroller(self):
        return SimpleNamespace(rows=lambda: ON_SCREEN)


@pytest.fixture
def texts():
    return ["Ana: zero", "Bia: one", "Caio: two"]


@pytest.fixture
def reader(texts):
    stub = SimpleNamespace(view=View(texts))
    stub._row = lambda child_id: BubblesAccessible._row(stub, child_id)
    return stub


def hit(reader, x, y):
    return BubblesAccessible.HitTest(reader, wx.Point(x, y))


def name(reader, child):
    return BubblesAccessible.GetName(reader, child)


def test_each_row_is_an_object_of_its_own_with_the_native_text(reader):
    first, second = hit(reader, 150, 210), hit(reader, 150, 260)
    assert (first, second) == ((wx.ACC_OK, 2, None), (wx.ACC_OK, 3, None))
    assert name(reader, first[1]) == (wx.ACC_OK, "Bia: one")
    assert name(reader, second[1]) == (wx.ACC_OK, "Caio: two")


def test_below_the_last_row_is_the_list(reader):
    assert hit(reader, 150, 400) == (wx.ACC_OK, 0, reader)
    assert name(reader, 0) == (wx.ACC_OK, "Messages")


def test_outside_the_view_is_nothing(reader):
    assert hit(reader, 50, 210)[0] == wx.ACC_FALSE


def test_text_that_is_gone_is_never_given(reader, texts):
    texts.clear()                           # a locked chat was closed
    assert hit(reader, 150, 210) == (wx.ACC_OK, 0, reader)
    assert name(reader, 2) == (wx.ACC_OK, "")


def test_the_location_is_the_bubbles_row_on_screen(reader):
    assert BubblesAccessible.GetLocation(reader, 3) == (wx.ACC_OK, wx.Rect(100, 250, 400, 40))
    assert BubblesAccessible.GetLocation(reader, 0) == (wx.ACC_OK, wx.Rect(100, 200, 400, 300))
