import asyncio
import sys

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

URL = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8080/mcp"


def show(label, result):
    texts = [b.text for b in result.content if b.type == "text"]
    print(f"{label}:", texts or result.structured_content)


async def main():
    async with streamable_http_client(URL) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print("Tools:", [t.name for t in tools.tools])
            show("list_slots(Tuesday)", await session.call_tool("list_slots", {"day": "Tuesday"}))
            show("book_slot(A3)", await session.call_tool("book_slot", {"slot_id": "A3", "student_name": "Test Student"}))
            show("book_slot(A3) again", await session.call_tool("book_slot", {"slot_id": "A3", "student_name": "Someone Else"}))


asyncio.run(main())
