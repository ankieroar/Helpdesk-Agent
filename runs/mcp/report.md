# Bằng chứng tính năng #9 — MCP Server (`stdio`) & Audit `transport: "mcp"`

- Câu hỏi: `Đơn TM1001 của mình đến đâu rồi?` (`SAL_USE_MCP=1`)
- Kết quả: `answered` — Đơn TM1001 đang giao. Dự kiến giao ngày 2026-12-16.
- Trace `tool_result`: `[{"step": 2, "event": "tool_result", "tool": "track_order", "arguments": {"order_id": "TM1001"}, "result": {"ok": true, "data": {"order_id": "TM1001", "status": "in_transit", "estimated_delivery": "2026-12-16"}}, "transport": "mcp"}]`
- Audit JSONL: `[{"run_id": "007eec424240", "ts": "2026-12-19T15:48:13.122+00:00", "call_id": "call-bacd37a6", "tool": "track_order", "args": {"order_id": "TM1001"}, "ok": true, "result_summary": "{\"order_id\": \"TM1001\", \"status\": \"in_transit\", \"estimated_delivery\": \"2026-12-16\"}", "decision": "allowed", "approved_by": null, "reason": null, "level": 0, "transport": "mcp", "role": "customer", "customer_id": "KH001", "session_id": "mcp-s1", "intent": "order_status", "ticket_id": null, "error": null}]`
- Khi ngắt server MCP: `ok=False`, `error=MCP_UNAVAILABLE` (không âm thầm fallback sang hàm local).
