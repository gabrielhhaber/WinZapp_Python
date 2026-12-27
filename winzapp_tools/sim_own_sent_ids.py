"""Simulate the eviction of MessageQueue._own_sent_ids (core/message_queue.py).

    python winzapp_tools/sim_own_sent_ids.py

The set keeps 500 ids; past that it discards ``next(iter(set))``, which is the
first element in hash order, not the oldest. Synthetic ids only. Reports how
often one of the 10 newest ids is already gone after 600 sends: a late
fromMe echo of such a send is then not recognised by the WebSocket handler's
quick check and goes on to on_new_message's own id match instead.
"""
import random
import string


def run(seed, sends=600, newest=10):
    rng = random.Random(seed)
    ids, order = set(), []
    for _ in range(sends):
        mid = "3EB0" + "".join(rng.choice(string.hexdigits.upper()[:16]) for _ in range(20))
        order.append(mid)
        ids.add(mid)
        if len(ids) > 500:
            ids.discard(next(iter(ids)))
    return sum(1 for mid in order[-newest:] if mid not in ids)


if __name__ == "__main__":
    lost = [run(seed) for seed in range(2000)]
    print("runs:", len(lost), " runs with a newest-10 id evicted:", sum(1 for n in lost if n),
          " mean evicted of newest 10: %.3f" % (sum(lost) / len(lost)))
