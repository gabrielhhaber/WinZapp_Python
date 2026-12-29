"""Asking the other accounts to quit, within one budget for all of them.

"Quit WinZapp" asks every other running account to close its WhatsApp session
cleanly before this one goes. The accounts are asked one after another, and
that is on purpose, not an oversight: each one's teardown decides, from the
leases of the others, whether it is the last client of the shared Node or
Neonize bridge and so has to stop it, and two accounts closing at the same time
can both see the other still there (the bridge is left running) or both see
nobody (the second kills it while the first is closing its session). The
virtual-buffer keys are handed from one closing account to the next in the same
way. So the requests stay sequential and the time is what is bounded.

The budget is shared and measured on the monotonic clock, and shared fairly:
an account that never answers may use its share, not what the healthy ones
after it need (true up to three accounts: from four on, the 30 s minimum share
lets three frozen accounts use the whole budget, and the rest are handed their
request only). The share is what is left divided by the accounts still to ask
(never below MIN_SLICE_SECONDS, never above one request's own 85 s), and what a
quick account does not use goes to the later ones. When the budget is used up,
the accounts not yet asked still get their request delivered (a short
DELIVERY_SECONDS each), if they are listening: the peer starts its own teardown
when the request arrives, so it quits even though this account does not wait for
its answer. One that is still starting has no pipe yet; it is reached if the pipe
appears within its share, and missed only if it does not. An
account that does not confirm is not asked again and not killed; it is reported
as unconfirmed and keeps running by itself (the caller still goes on to its own
exit). Total: the budget, plus at most DELIVERY_SECONDS per account left over.

Accepted trade-off: a healthy peer whose teardown takes longer than its share
(the worst case is about 72 s, counted in ipc.py) is reported unconfirmed while it is still closing,
and the next peer is asked; two accounts can then close at the same time, which is
the overlap the sequential order avoids. It only happens when the shared budget
is short (several accounts, or an unresponsive one among them), and the
alternative was waiting 85 s for each unresponsive account.
"""

import logging
import time

#: All the peers together. A peer's own worst-case teardown is about 72 s and
#: ipc.request_quit waits up to 85 s for it; with one account that is what it
#: gets (the budget is a little above it, for the connect).
PEERS_BUDGET_SECONDS = 90.0
#: One request never waits longer than ipc.request_quit's own default.
MAX_ONE_SECONDS = 85.0
#: The smallest share while budget remains: enough for a healthy account to
#: close its session and confirm in the usual case (a slower one is cut at its
#: share, still quits on its own, and is reported as unconfirmed).
MIN_SLICE_SECONDS = 30.0
#: Once the budget is used up: only enough to deliver the request.
DELIVERY_SECONDS = 1.0

RELEASED = "released"
UNCONFIRMED = "unconfirmed"


def ask_peers_to_quit(peers, ask, *, budget=PEERS_BUDGET_SECONDS, clock=time.monotonic):
    """ask(account_id, timeout) -> bool (True only once the peer confirmed it
    released). Returns {account_id: RELEASED | UNCONFIRMED}. Never raises."""
    deadline = clock() + budget
    outcome = {}
    peers = list(peers)
    for index, peer in enumerate(peers):
        left = deadline - clock()
        if left <= DELIVERY_SECONDS:
            timeout = DELIVERY_SECONDS
        else:
            fair = left / (len(peers) - index)
            timeout = min(MAX_ONE_SECONDS, left, max(fair, MIN_SLICE_SECONDS))
        try:
            confirmed = bool(ask(peer, timeout))
        except Exception:
            logging.exception("[quit-all] asking a peer to quit failed")
            confirmed = False
        outcome[peer] = RELEASED if confirmed else UNCONFIRMED
    unconfirmed = sum(1 for v in outcome.values() if v != RELEASED)
    if unconfirmed:
        logging.warning("[quit-all] %d of %d other account(s) did not confirm; left running",
                        unconfirmed, len(outcome))
    return outcome
