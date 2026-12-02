"""core/bind_census.py: counting Bind calls per call site."""

from core import bind_census


class _Evt:
    typeId = 77


class _Handler:
    def Bind(self, event, handler, *args, **kwargs):
        return "bound"


class _Wx:
    EvtHandler = _Handler
    EVT_X = _Evt()


def _reset():
    bind_census._counts.clear()
    bind_census._installed = False


def test_each_call_site_is_counted_and_the_busiest_comes_first():
    _reset()
    wx = _Wx()
    bind_census.install(wx)
    handler = wx.EvtHandler()
    for _ in range(3):
        handler.Bind(_Evt(), print)
    handler.Bind(_Evt(), print)
    top = bind_census.top_sites()
    assert len(top) == 2
    assert top[0].endswith("EVT_X=3") and top[1].endswith("EVT_X=1")
    assert top[0].startswith("test_bind_census.py:")


def test_bind_still_returns_what_wx_returns():
    _reset()
    wx = _Wx()
    bind_census.install(wx)
    assert wx.EvtHandler().Bind(_Evt(), print) == "bound"


def test_install_twice_wraps_once():
    _reset()
    wx = _Wx()
    bind_census.install(wx)
    first = wx.EvtHandler.Bind
    bind_census.install(wx)
    assert wx.EvtHandler.Bind is first


def test_top_sites_respects_the_limit():
    _reset()
    for line in range(20):
        bind_census.record("a.py", line, "EVT_X")
    assert len(bind_census.top_sites(5)) == 5
