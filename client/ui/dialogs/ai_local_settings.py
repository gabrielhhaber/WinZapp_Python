"""The local model servers (Ollama, llama.cpp, ...) on the AI settings page.

A mixin of ``AISettingsPage`` (ai_settings_page.py): the page keeps the order,
the on/off switch and the model of every provider; a local one adds an address
and its key is optional, so its row and its window are these. The key is saved
per server and address (``ai_credentials.local_credential``) and staged like the
online ones: the page writes it on Apply.
"""
import wx

from core.ai_credentials import local_credential
from core.ai_media import config as ai_config
from core.ai_media.config import PROVIDERS
from .ai_local_provider_dialog import AILocalProviderDialog


#: The sentence of each ``ai_config.local_status``.
STATE_KEYS = {"ready": "ai_local_state_ready", "remote": "ai_local_state_remote",
              "cloud": "ai_local_state_cloud", "no_model": "ai_local_state_no_model",
              "bad_url": "ai_local_state_bad_url", "no_url": "ai_local_state_no_url"}


def local_row(t, name, enabled, status):
    """Item text of a local provider: its name, whether it is on, and why it
    would or would not be used (the same three parts as an online row)."""
    return ", ".join((name, t("ai_provider_state_enabled" if enabled else "ai_provider_state_disabled"),
                      t(STATE_KEYS[status])))


def changed_addresses(saved, staged):
    """The local providers whose address differs from the saved one: what was
    consented to for the old address does not carry over to the new."""
    return {p for p, url in staged.items() if saved.get(p, "") != url}


def changed_cloud_models(saved, staged):
    """The local providers whose model moved to or from a cloud one (Ollama's
    ``-cloud`` / ``:cloud`` ids): the consent given before does not cover the
    other side, like a changed address."""
    return {p for p, model in staged.items()
            if ai_config.is_local(p) and ai_config.is_cloud_model(saved.get(p, "")) != ai_config.is_cloud_model(model)}


def stage_key(drafts, deleted, moved, provider, opened, draft):
    """Stage what the window did to the server's key: saved under the address it
    was typed for; removed when it was cleared or the address moved away."""
    old, new = (local_credential(provider, state["url"]) for state in (opened, draft))
    if opened["key"] and (old != new or not draft["key"]):
        drafts.pop(old, None)
        deleted.add(old)
        # only a removal staged by a move of the address may be taken back:
        # a key the user cleared stays removed
        (moved.add if old != new else moved.discard)(old)
    if old != new and not draft["key"] and new in moved:
        # back to that address: its field is never filled, so keep the key
        deleted.discard(new)
        moved.discard(new)
    if draft["key"] and (old != new or draft["key"] != opened["key"]):
        drafts[new] = draft["key"]
        deleted.discard(new)


class AILocalSettingsMixin:
    def _local_config(self):
        """The staged state of the local providers as ``config`` functions read it."""
        return {"models": self._models, "local_urls": self._local_urls}

    def _local_row(self, provider):
        return local_row(self._t, PROVIDERS[provider].name, provider not in self._disabled,
                         ai_config.local_status(self._local_config(), provider))

    def _local_key(self, provider, url):
        from .ai_settings_page import key_for_dialog
        return key_for_dialog(self.store, local_credential(provider, url), self._drafts,
                              self._deleted, self._reset)

    def _configure_local(self, index, provider):
        url = self._local_urls.get(provider, "")
        state = {"url": url, "key": self._local_key(provider, url), "model": self._models.get(provider, ""),
                 "enabled": provider not in self._disabled}
        dialog = AILocalProviderDialog(self.GetTopLevelParent(), self.main_window, provider, state)
        try:
            if dialog.ShowModal() != wx.ID_OK:
                return
            draft = dialog.values()
        finally:
            dialog.Destroy()
        moved = self.__dict__.setdefault("_keys_of_moved_addresses", set())
        stage_key(self._drafts, self._deleted, moved, provider, state, draft)
        self._local_urls[provider] = draft["url"]
        self._models[provider] = draft["model"]
        (self._disabled.discard if draft["enabled"] else self._disabled.add)(provider)
        self._refresh_list(index)
        self._on_change()
