"""The window that sets up one local model server (Ollama, llama.cpp, ...).

Unlike the provider window of an online service there is no billing or privacy
page and no recommended model, and the key is optional (few servers ask for
one): the person gives the server's address and picks a model they installed.
"Get models" lists what the server reports
(``GET /models``) and "Test connection" asks for that list too; neither sends
a picture or a message. Edits a draft: nothing is saved until the Settings
dialog is applied.
"""
import wx
from wx.lib.scrolledpanel import ScrolledPanel

from core.ai_media import config as ai_config
from core.ai_media import local_llm
from core.ai_media.config import PROVIDERS, valid_local_model
from core.ai_media.errors import DescriptionError
from core.ai_media.local_url import is_loopback_url, typed_url
from core.ai_media.service import RequestToken, probe_connection, submit
from ui.optional_button import OptionalButton
from .ai_provider_models import ModelSelectionMixin
from core.type_ahead_controls import TypeAheadChoice


def describe(t, config, provider, typed=""):
    """What the window says about the draft: why the provider would not be
    used yet, and the warning that a server that is not this computer is sent
    the data. "" when there is nothing to warn about. ``typed`` is the address
    field: the draft holds none while what it has cannot be used."""
    lines = []
    status = ai_config.local_status(config, provider)
    if status == "no_url" and typed:
        status = "bad_url"
    if status == "bad_url":
        lines.append(t("ai_error_local_url"))
    elif status == "no_url":
        lines.append(t("ai_error_local_no_url"))
    elif status == "no_model":
        lines.append(t("ai_local_no_model"))
    lines.extend(out_warnings(t, config, provider, status))
    return "\n".join(lines)


def _remote_address(config, provider):
    url = (config.get("local_urls") or {}).get(provider, "")
    return url if url and not is_loopback_url(url) else ""


def out_warnings(t, config, provider, status=None):
    """The warnings that what is sent leaves this computer: the address is not
    this computer's, and/or the model runs in Ollama's cloud."""
    status = status or ai_config.local_status(config, provider)
    lines = []
    if status not in ("bad_url", "no_url") and _remote_address(config, provider):
        lines.append(t("ai_local_remote_warning"))
    if ai_config.cloud_model(config, provider):
        lines.append(t("ai_local_cloud_model_warning"))
    return lines


def key_after_address_change(key, saved_key, back):
    """The key field once the address is edited: a key that was saved belongs
    to the old address, so it leaves with it and returns when the address is
    ``back`` to what it was (else undoing a typo and pressing OK would remove
    it unsaid). One typed in this window stays."""
    if back:
        return key or saved_key
    return "" if key == saved_key else key


def key_removed_with_address(opened, url, key):
    """Whether OK would remove the saved key only because the address is
    another one now (``key_after_address_change``)."""
    return bool(opened.get("key")) and not key and url != opened["url"]


def spoken_warning(t, initial, draft, provider):
    """What pressing OK must say aloud: the warning of a draft that sends out,
    when it does so in a way the setup the window opened with did not (a new
    server, another address, a model that became a cloud one). The window only
    wrote it in a read-only field, which a screen reader user may never have
    visited. "" when there is nothing new to say."""
    if not ai_config.sends_out(draft, provider):
        return ""

    def route(config):
        return (_remote_address(config, provider), ai_config.cloud_model(config, provider))

    if ai_config.sends_out(initial, provider) and route(initial) == route(draft):
        return ""
    return "\n".join(out_warnings(t, draft, provider))


class AILocalProviderDialog(ModelSelectionMixin, wx.Dialog):
    #: The mixin's "no model" sentence for a server that lists none installed.
    _models_empty_key = "ai_local_models_empty"

    def __init__(self, parent, main_window, provider, state):
        self.main_window = main_window
        self._provider = provider
        # What the window opened with: pressing OK speaks only what is new.
        self._initial = {"models": {provider: state["model"]},
                         "local_urls": {provider: state["url"]}}
        self._opened = {"url": state["url"], "key": state.get("key", "")}
        self._alive = True
        self._probe = None
        self._probe_generation = 0
        self._result = None
        self._init_model_catalog()
        spec = PROVIDERS[provider]
        super().__init__(parent, title=self._t("ai_provider_button").format(provider=spec.name),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        body = ScrolledPanel(self)
        self.sizer = wx.BoxSizer(wx.VERTICAL)
        self.enabled = wx.CheckBox(body, label=self._t("ai_provider_enabled_checkbox"))
        self.enabled.SetValue(state["enabled"])
        self.sizer.Add(self.enabled, 0, wx.ALL, 8)
        # Read-only field, not a StaticText: Tab skips a StaticText, so a screen
        # reader user moving on to the address would never hear it.
        note = wx.TextCtrl(body, value=self._t("ai_local_provider_note"),
                           style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 90))
        self.sizer.Add(note, 0, wx.EXPAND | wx.ALL, 8)
        self.url = self._text(body, "ai_local_url")
        self.url.SetMaxLength(200)
        self.url.ChangeValue(state["url"])
        self._saved_key = state.get("key", "")
        self.key = self._text(body, "ai_local_key", style=wx.TE_PASSWORD)
        self.key.SetMaxLength(4096)
        self.key.ChangeValue(self._saved_key)
        self._revealed_caption = self._caption(body, "ai_key_readable")
        self.revealed = wx.TextCtrl(body, style=wx.TE_READONLY, name=self._plain("ai_key_readable"))
        self.sizer.Add(self.revealed, 0, wx.EXPAND | wx.ALL, 8)
        self._hide_key()
        self._button(body, "ai_show_key", self._show_key)
        self.get_models = self._button(body, "ai_get_models", self._fetch_models)
        self.model_choice = self._choice(body, "ai_model_choice", [])
        self.model_choice.Enable(False)
        self.model = self._text(body, "ai_model")
        self.model.SetMaxLength(ai_config.MAX_LOCAL_MODEL_CHARS)
        self.model.ChangeValue(state["model"])
        self._button(body, "ai_test_connection", self._test)
        self._caption(body, "ai_status_label")
        self.status = wx.TextCtrl(body, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 80),
                                  name=self._plain("ai_status_label"))
        self.sizer.Add(self.status, 0, wx.EXPAND | wx.ALL, 8)
        body.SetSizer(self.sizer)
        body.SetupScrolling(scroll_x=False, rate_y=15, scrollIntoView=True)
        self._body = body
        self.url.Bind(wx.EVT_TEXT, self._url_changed)
        self.key.Bind(wx.EVT_TEXT, self._key_changed)
        self.model_choice.Bind(wx.EVT_CHOICE, self._select_model)
        self.model.Bind(wx.EVT_TEXT, self._manual_model_changed)
        self.Bind(wx.EVT_BUTTON, self._ok, id=wx.ID_OK)
        self.Bind(wx.EVT_WINDOW_DESTROY, self._destroyed)
        buttons = wx.StdDialogButtonSizer()
        ok = wx.Button(self, wx.ID_OK, label=self._t("ok"))
        cancel = wx.Button(self, wx.ID_CANCEL, label=self._t("cancel"))
        buttons.AddButton(ok)
        buttons.AddButton(cancel)
        buttons.Realize()
        ok.SetDefault()
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(body, 1, wx.EXPAND)
        outer.Add(buttons, 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizer(outer)
        self.SetSize((560, 600))
        self.SetMinSize((420, 360))
        self._describe()
        self.enabled.SetFocus()

    def _t(self, key):
        return self.main_window.i18n.t(key)

    def _plain(self, key):
        """A label without its mnemonic marker, for a control's name."""
        return self._t(key).replace("&", "")

    def _caption(self, body, key):
        label = wx.StaticText(body, label=self._t(key))
        self.sizer.Add(label, 0, wx.LEFT | wx.TOP, 8)
        return label

    def _text(self, body, key, style=0):
        self._caption(body, key)
        control = wx.TextCtrl(body, style=style, name=self._plain(key))
        self.sizer.Add(control, 0, wx.EXPAND | wx.ALL, 8)
        return control

    def _choice(self, body, key, choices):
        self._caption(body, key)
        control = TypeAheadChoice(body, choices=choices, name=self._plain(key))
        self.sizer.Add(control, 0, wx.EXPAND | wx.ALL, 8)
        return control

    def _button(self, body, key, handler):
        label = self._t(key)
        if key == "ai_show_key":  # never hidden, as in the online window
            button = wx.Button(body, label=label)
        else:
            button = OptionalButton(body, self.main_window, "ai_provider", key, label=label)
        button.Bind(wx.EVT_BUTTON, handler)
        self.sizer.Add(button, 0, wx.ALL, 8)
        return button

    def _draft_config(self):
        """The draft as the settings read it, to say what would happen."""
        return {"models": {self._provider: self.model.GetValue().strip()},
                "local_urls": {self._provider: self._address()}}

    def _checked_address(self):
        """The normalized address typed; DescriptionError, saying which, when
        there is none or it is not usable. Blank is the server's usual one."""
        return typed_url(self.url.GetValue(), PROVIDERS[self._provider].default_url)

    def _address(self):
        """``_checked_address``, "" when it cannot be used."""
        try:
            return self._checked_address()
        except DescriptionError:
            return ""

    def _reveal(self, shown):
        self.revealed.Show(shown)
        self._revealed_caption.Show(shown)

    def _hide_key(self):
        self.revealed.ChangeValue("")
        self._reveal(False)

    def _show_key(self, event):
        if self.revealed.IsShown():
            self._hide_key()
        else:
            self.revealed.ChangeValue(self.key.GetValue())
            self._reveal(True)
            self.revealed.SetFocus()
        self._body.Layout()
        self._body.FitInside()

    def _key_changed(self, event):
        self._cancel_model_list(clear=True)
        self._cancel_probe()
        self._hide_key()
        self._describe()
        event.Skip()

    def _current_key(self):
        """The key as typed. DescriptionError for one that cannot be sent."""
        key = self.key.GetValue().strip()
        if any(c.isspace() or not c.isprintable() or ord(c) > 126 for c in key):
            raise DescriptionError("credentials")
        return key

    def _describe(self):
        lines = [describe(self._t, self._draft_config(), self._provider, self.url.GetValue().strip()),
                 self._key_warning()]
        self.status.ChangeValue("\n".join(filter(None, lines)))

    def _key_warning(self):
        """That the saved key goes away with the old address, or ""."""
        removed = key_removed_with_address(self._opened, self._address(), self.key.GetValue().strip())
        return self._t("ai_local_key_removed") if removed else ""

    def _url_changed(self, event):
        self._cancel_model_list(clear=True)
        self._cancel_probe()
        kept = self.key.GetValue()
        if self._opened["url"]:  # else the key was typed before any address
            kept = key_after_address_change(kept, self._saved_key, self._address() == self._opened["url"])
        if kept != self.key.GetValue():
            self.key.ChangeValue(kept)
            self._hide_key()
        self._describe()
        event.Skip()

    def _manual_model_changed(self, event):
        super()._manual_model_changed(event)
        self._describe()

    def _select_model(self, event):
        super()._select_model(event)
        self._describe()

    def _model_source(self):
        address, key = self._checked_address(), self._current_key()
        return lambda token: local_llm.fetch_models(address, token, key=key)

    def _test(self, event):
        self._cancel_model_list()
        try:
            address, key = self._checked_address(), self._current_key()
            if self._probe:
                self._probe.cancel()
            provider = self._provider
            self._probe = token = RequestToken()
            self._probe_generation += 1
            generation = self._probe_generation
            self.status.ChangeValue(self._t("ai_connection_loading"))
            submit(lambda: probe_connection(provider, "", key, token, base_url=address),
                   lambda result, error: wx.CallAfter(self._tested, generation, error))
        except DescriptionError as exc:
            self._tell(self._t(str(exc)))

    def _tested(self, generation, error):
        if self._alive and generation == self._probe_generation:
            self._tell(self._t(error or "ai_local_connection_ok"))

    def _cancel_probe(self):
        self._probe_generation += 1
        if self._probe:
            self._probe.cancel()
        self._probe = None

    def _ok(self, event):
        """Keep the window open, saying why, while the address or the model
        cannot be used. A blank model is allowed: the provider is then simply
        not used, which the status says."""
        model = self.model.GetValue().strip()
        address = self._address()
        problem, field = None, None
        # A server with no usual address may be left without one: not used yet.
        unset = not self.url.GetValue().strip() and not PROVIDERS[self._provider].default_url
        try:
            key = self._current_key()
        except DescriptionError as exc:
            key, problem, field = "", str(exc), self.key
        if not address and not unset:
            problem, field = "ai_error_local_url", self.url
        elif model and not valid_local_model(model):
            problem, field = "ai_error_request", self.model
        if problem:
            self._tell(self._t(problem))
            field.SetFocus()
            return
        warning = "\n".join(filter(None, (
            spoken_warning(self._t, self._initial, self._draft_config(), self._provider),
            self._key_warning())))
        if warning:
            self.main_window.output(warning)
        self._result = {"url": address, "model": model, "enabled": self.enabled.GetValue(),
                        "key": key}
        event.Skip()

    def values(self):
        """The draft: the normalized address, the model ("" when none was
        chosen), the key ("" for none) and the on/off switch."""
        return self._result

    def _destroyed(self, event):
        if event.GetEventObject() is self:
            self._alive = False
            self._cancel_model_list()
            self._cancel_probe()
        event.Skip()
