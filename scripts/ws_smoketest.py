import asyncio
import json
import os

import websockets


async def run() -> None:
    token = os.environ["MEETINGBRO_BACKEND_TOKEN"]
    port = int(os.environ.get("MEETINGBRO_PORT", "8765"))
    async with websockets.connect(
        f"ws://127.0.0.1:{port}/ws/session",
        origin="http://localhost:5173", subprotocols=["meetingbro.v1", f"meetingbro.auth.{token}"],
    ) as ws:
        events: list[dict] = []
        try:
            for _ in range(25):
                msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=25))
                events.append(msg)
        except asyncio.TimeoutError:
            pass

    counts: dict[str, int] = {}
    for e in events:
        counts[e["type"]] = counts.get(e["type"], 0) + 1
    print("event counts:", counts)

    summary_types = sorted(
        {e["payload"].get("summary_type") for e in events if e["type"] == "summary_snapshot"}
    )
    print("summary types observed:", summary_types)


if __name__ == "__main__":
    asyncio.run(run())
