# Per-hop measurements (20 runs, 20 fully successful)

Request: "Move my advising meeting and fix my Wi-Fi" sent to the public Coordinator; Advising and IT help run in parallel.

## Latency per hop (ms)

| Hop | Protocol | Average | Slowest | Runs |
|---|---|---:|---:|---:|
| Browser → Coordinator → browser (end to end) | HTTPS + SSE | 8,544 | 34,053 | 20 |
| Coordinator → Advising agent (round trip) | A2A JSON-RPC | 6,201 | 33,983 | 20 |
|   Advising: Gemini + agent logic | Vertex AI | 6,091 | 33,884 | 20 |
|   Advising → MCP tool `list_slots` | MCP JSON-RPC | 33 | 39 | 20 |
|   Advising → MCP tool `book_slot` | MCP JSON-RPC | 36 | 46 | 20 |
|   Advising: network, auth and Cloud Run overhead |  | 41 | 63 | 20 |
| Coordinator → IT help agent (round trip) | A2A JSON-RPC | 6,581 | 29,757 | 20 |
|   IT help: Gemini + agent logic | Vertex AI | 6,450 | 29,567 | 20 |
|   IT help → MCP tool `create_ticket` | MCP JSON-RPC | 90 | 150 | 20 |
|   IT help: network, auth and Cloud Run overhead |  | 42 | 66 | 20 |

Overhead = Coordinator's A2A round trip minus the helper's own measured time (network, ID-token checks, Cloud Run routing, JSON encoding).

## Message size and count per request (average)

| Hop | Messages | Request bytes | Response bytes |
|---|---:|---:|---:|
| Coordinator → browser (SSE events) | 11 | n/a | 3,351 |
| Coordinator ↔ Advising (A2A message/stream) | 1 request, 7 streamed replies | 279 | 4,728 |
| Coordinator ↔ IT help (A2A message/stream) | 1 request, 6 streamed replies | 279 | 4,392 |
| MCP `tools/call` book_slot (arguments / result payload) | 1 + 1 | 49 | 268 |
| MCP `tools/call` create_ticket (arguments / result payload) | 1 + 1 | 90 | 752 |
| MCP `tools/call` list_slots (arguments / result payload) | 1 + 1 | 2 | 680 |

MCP sizes are the tool arguments and result as the agent sees them, without the JSON-RPC envelope (about 100 extra bytes each way; see docs/message-samples).
