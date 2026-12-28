"""Chats and messages of the bridge: ties together the three modules of the area,
one per topic (reading in chat_listing, sending in chat_sending, actions on
chats in chat_actions). server.py calls only `register_routes`.
"""
import time


import chat_actions
import chat_sending
import chat_listing
from loop_threads import in_thread
from responses import error


def register_routes(r, *, session, ok, wpp_id, destination_of, store_sent, send_media,
                    quoted_context):
    """Wire the chat and message routes to the aiohttp router `r`."""

    chat_listing.register_routes(r, session=session, ok=ok, error=error, wpp_id=wpp_id,
                                 now=time.time)
    chat_sending.register_routes(r, session=session, ok=ok, error=error,
                                 destination_of=destination_of, store_sent=store_sent,
                                 send_media=send_media, quoted_context=quoted_context,
                                 in_thread=in_thread)
    chat_actions.register_routes(r, session=session, ok=ok, error=error, in_thread=in_thread)
