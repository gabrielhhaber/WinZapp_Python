"""#976: rows of an old-style group left under a 1:1 chat by the old
self-chat merge go back to the group at startup."""

from core.misfiled_group_repair import misfiled_target, refresh_after_return, run_at_startup

ME = "5511999999999@s.whatsapp.net"
GROUP = "5511888888888-1117000000@g.us"


def _msg(mid, remote, participant="", ts=1):
    key = {"remoteJid": remote, "id": mid, "fromMe": False}
    if participant:
        key["participant"] = participant
    return {"key": key, "messageTimestamp": ts, "message": {"conversation": mid}}


class TestMisfiledTarget:
    def test_a_hyphenated_group_record_under_a_one_to_one_chat(self):
        assert misfiled_target(_msg("a", GROUP, "1@lid"), ME) == GROUP

    def test_a_record_of_its_own_chat_is_not_misfiled(self):
        assert misfiled_target(_msg("a", ME), ME) == ""

    def test_the_plain_phone_group_artifact_is_left_alone(self):
        assert misfiled_target(_msg("a", "5511999999999@g.us", "1@lid"), ME) == ""

    def test_a_record_in_the_group_itself_is_not_misfiled(self):
        assert misfiled_target(_msg("a", GROUP, "1@lid"), GROUP) == ""

    def test_junk_is_not_misfiled(self):
        assert misfiled_target(None, ME) == ""
        assert misfiled_target({"key": None}, ME) == ""


async def _seed(db, group_row=True):
    await db.upsert_chat(ME, {"remoteJid": ME})
    if group_row:
        await db.upsert_chat(GROUP, {"remoteJid": GROUP})
    await db.insert_message(ME, _msg("mine", ME))
    await db.insert_message(ME, _msg("stray", GROUP, "2@lid", ts=5))
    await db.insert_message(ME, _msg("artifact", "5511999999999@g.us", "3@lid", ts=6))


class TestReturnToGroups:
    async def test_the_stray_rows_go_back_and_the_rest_stays(self, in_memory_db):
        from core.misfiled_group_repair import return_to_groups
        await _seed(in_memory_db)

        moved = await return_to_groups(in_memory_db)

        assert moved == ({ME: 1}, {GROUP: 1})
        assert {m["key"]["id"] for m in await in_memory_db.get_messages(GROUP)} == {"stray"}
        assert {m["key"]["id"] for m in await in_memory_db.get_messages(ME)} == {"mine", "artifact"}

    async def test_a_copy_the_group_already_holds_is_dropped(self, in_memory_db):
        from core.misfiled_group_repair import return_to_groups
        await _seed(in_memory_db)
        await in_memory_db.insert_message(GROUP, _msg("stray", GROUP, "2@lid", ts=5))

        moved = await return_to_groups(in_memory_db)

        assert moved == ({ME: 1}, {GROUP: 1})
        assert len(await in_memory_db.get_messages(GROUP)) == 1
        assert "stray" not in {m["key"]["id"] for m in await in_memory_db.get_messages(ME)}

    async def test_without_a_chat_row_for_the_group_nothing_moves(self, in_memory_db):
        from core.misfiled_group_repair import return_to_groups
        await _seed(in_memory_db, group_row=False)

        assert await return_to_groups(in_memory_db) == ({}, {})
        assert "stray" in {m["key"]["id"] for m in await in_memory_db.get_messages(ME)}

    async def test_the_group_messages_sent_from_here_come_back_too(self, in_memory_db):
        """No key.participant on them: the scan finds the chat by the others'."""
        from core.misfiled_group_repair import return_to_groups
        await _seed(in_memory_db)
        mine = _msg("sent_here", GROUP, ts=7)
        mine["key"]["fromMe"] = True
        await in_memory_db.insert_message(ME, mine)

        await return_to_groups(in_memory_db)

        assert {m["key"]["id"] for m in await in_memory_db.get_messages(GROUP)} == {
            "stray", "sent_here"}

    async def test_a_measured_video_length_survives_the_drop(self, in_memory_db):
        from core.misfiled_group_repair import return_to_groups
        from core.utils import MEASURED_SECONDS_KEY
        await _seed(in_memory_db)
        measured = _msg("clip", GROUP, "2@lid", ts=8)
        measured["message"] = {"videoMessage": {MEASURED_SECONDS_KEY: 12}}
        bare = _msg("clip", GROUP, "2@lid", ts=8)
        bare["message"] = {"videoMessage": {}}
        await in_memory_db.insert_message(ME, measured)
        await in_memory_db.insert_message(GROUP, bare)

        await return_to_groups(in_memory_db)

        kept = [m for m in await in_memory_db.get_messages(GROUP) if m["key"]["id"] == "clip"]
        assert kept[0]["message"]["videoMessage"][MEASURED_SECONDS_KEY] == 12

    async def test_a_second_run_finds_nothing(self, in_memory_db):
        from core.misfiled_group_repair import return_to_groups
        await _seed(in_memory_db)
        await return_to_groups(in_memory_db)

        assert await return_to_groups(in_memory_db) == ({}, {})


class _Stub:
    def __init__(self, chats):
        self.chats = chats
        self.recomputed = []
        self.saves = 0

    def _recompute_chat_last_message(self, jid):
        self.recomputed.append(jid)

    def _schedule_save(self):
        self.saves += 1


class TestStartupHooks:
    def test_the_preview_of_a_chat_that_gave_rows_back_is_redone(self):
        stub = _Stub({ME: {}})
        refresh_after_return(stub, {ME: 3, "gone@s.whatsapp.net": 1}, {GROUP: 4, ME: 1})
        assert stub.recomputed == [ME, ME]
        assert stub.saves == 1

    def test_nothing_returned_changes_nothing(self):
        stub = _Stub({ME: {}})
        refresh_after_return(stub, {}, {})
        assert stub.recomputed == [] and stub.saves == 0

    def test_a_failing_repair_never_stops_startup(self):
        class _Db:
            def return_misfiled_group_messages(self):
                raise RuntimeError("locked")
        stub = _Stub({})
        stub.db = _Db()
        assert run_at_startup(stub) == ({}, {})
