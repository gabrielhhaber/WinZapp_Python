"""The words of the delete dialog, chosen from the plan.

One place picks the title, the question, the note and the button labels for
every way of deleting messages, so a single message, a selection and an unsent
message read the same wherever the delete was started. The count goes into
the sentence as a number; no sentence depends on the grammatical number of the
word for "messages", so the catalogs need no plural forms. Pure logic, no wx.
"""

from dataclasses import dataclass

from core.message_delete_policy import DeleteKind, DeletePlan, DialogKind


@dataclass(frozen=True)
class DeleteTexts:
    title: str
    question: str
    note: str            # "" when the dialog has none
    delete_label: str
    cancel_label: str


def delete_texts(plan: DeletePlan, translate) -> DeleteTexts:
    """The texts of the dialog for *plan*; *translate* is ``i18n.t``."""
    single = plan.count == 1
    title = translate("delete_message" if single else "delete_messages_bulk_title")
    if plan.dialog is DialogKind.CANCEL_SENDING:
        question = (translate("delete_cancel_sending_confirm") if single else
                    translate("delete_cancel_sending_confirm_bulk").format(count=plan.count))
    elif plan.sending_count and not plan.can_choose_scope:
        question = translate("delete_mixed_sending_confirm").format(count=plan.count)
    else:
        question = (translate("delete_msg_confirm") if single else
                    translate("delete_msg_confirm_bulk").format(count=plan.count))
    notes = []
    if plan.can_choose_scope:
        if {DeleteKind.LOCAL, DeleteKind.DISCARD_UNSENT} & set(plan.kinds):
            notes.append(translate("delete_not_everyone_note"))
        if plan.sending_count:
            notes.append(translate("delete_unsent_note"))
    note = " ".join(notes)
    return DeleteTexts(
        title=title, question=question, note=note,
        delete_label=translate("delete_msg_confirm_yes"),
        cancel_label=translate("cancel"),
    )
