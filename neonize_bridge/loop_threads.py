"""Running a blocking call from a route without holding the event loop."""
import asyncio


async def in_thread(func, *args):
    """`func(*args)` on the loop's default executor; what it raises reaches the
    route. Anything that waits for whatsmeow or the disk goes through here: the
    loop also carries the events of every other account."""
    return await asyncio.get_running_loop().run_in_executor(None, func, *args)
