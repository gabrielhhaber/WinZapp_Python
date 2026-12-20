# Optional controls and keyboard shortcuts

Settings > Interface > Visible buttons is per account. Use the native
`ui.optional_button.OptionalButton` for a new optional action. The screen
and label are stable keys. Reuse a screen ID from `core.button_visibility`
or use an existing translated title key as the ID of a new screen.

```python
button = OptionalButton(panel, main_window, "chat", "voice_call_button",
                        label=i18n.t("voice_call_button"))
button.Bind(wx.EVT_BUTTON, self._on_voice_call)
```

- Use literal screen and action IDs for fixed buttons. The normal translation
  compile and release builds collect them in `languages/optional_buttons.json`
  before any window opens. The file is generated. No extra catalogue edit is
  needed. Keep the key stable when the visible text changes.
- Loops and helper functions can pass the action key as a variable. Construction
  registers it on first use. The initial groups in `core.button_visibility`
  also cover existing dynamic choices before first use. Never pass input text,
  chat names, account IDs or translated strings as keys.
- Use a plain `wx.Button` for essential actions, including confirmations,
  cancellation, ending a call and opening the visibility editor. A raw
  `wx.Button` is outside this system. For a dual-purpose action pass a
  `required` predicate for its active stop state.
- Use `Show(available)` and `Hide()` for changes in eligibility. Use
  `action_available(button)` when checking that state. Only `IsShown()`
  tells whether a button actually takes up space or accepts focus.
- Bind an independent accelerator to the action and keep its normal eligibility
  checks. The control's own Alt mnemonic disappears with the control.
- Navigation rows are declared once in the navigation group. Keep Chats and
  Settings reachable and keep the vault check independent of visibility.

## Checks

Run `python -m winzapp_tools.translations compile` and the targeted
`test_button_visibility`, `test_optional_dialog_buttons`,
`test_navigation_communities`, `test_whatsapp_chat_lists_ui` and
`test_gettext_catalogs` tests serially. Local tests must never open a dialog.

For a live acceptance session, verify that Tab skips unchecked controls,
the chosen row stays selected on restore, and an independent shortcut still
opens its command. Hide WhatsApp list while a list is selected and confirm
the filter clears. Reopen settings, change language and restart the account
to verify persistence. Verify the currently active stop actions remain usable.
