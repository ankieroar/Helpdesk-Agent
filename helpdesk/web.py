"""Local two-role web entry point for SAL (Customer chat + Staff queue, A2.5 & A3.3)."""

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
from typing import Annotated, Any, Literal
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, ConfigDict, Field

from .agent import chat as run_chat
from .config import get_staff_token
from .contracts import ChatRequest, ChatResult
from .demo import offline_chat
from .model import Chat, school_chat
from .runtime.services import Services, fake_services, real_services
from .samples import RUN_PATH, Mode, SampleSaveError, read_output, run_samples

STATIC_DIR = Path(__file__).with_name("static")
STATIC_ROUTES = {
    "/": (STATIC_DIR / "index.html", "text/html; charset=utf-8"),
    "/assets/sal.css": (STATIC_DIR / "sal.css", "text/css; charset=utf-8"),
    "/assets/sal.js": (STATIC_DIR / "sal.js", "text/javascript; charset=utf-8"),
}

_TICKET_GET_RE = re.compile(r"^/api/tickets/([A-Za-z0-9_-]+)$")
_STAFF_DECISION_RE = re.compile(r"^/api/staff/tickets/([A-Za-z0-9_-]+)/decision$")
_STAFF_REPLY_RE = re.compile(r"^/api/staff/tickets/([A-Za-z0-9_-]+)/reply$")

DEFAULT_SERVICES: Services = fake_services()


class SamplesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    mode: Mode = "offline"


class StaffDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    decision: Literal["approve", "reject"]
    staff_name: Annotated[str, Field(min_length=1, max_length=64)] = "NV01"
    note: Annotated[str, Field(max_length=500)] = ""


class StaffReplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    text: Annotated[str, Field(min_length=1, max_length=2000)]
    staff_name: Annotated[str, Field(min_length=1, max_length=64)] = "NV01"


@contextmanager
def _chat_for_mode(mode: Mode) -> Iterator[tuple[Chat, str]]:
    if mode == "offline":
        yield offline_chat, "Quy tắc offline"
    else:
        with school_chat() as model_chat:
            yield model_chat, model_chat.model


def describe_chat_result(
    request: ChatRequest,
    result: ChatResult,
    model: str,
) -> dict[str, Any]:
    return {
        "run_id": result.run_id,
        "customer_id": request.customer_id,
        "session_id": request.session_id,
        "question": request.question.strip(),
        "status": result.status,
        "answer": result.answer,
        "citations": [citation.model_dump() for citation in result.citations],
        "ticket_id": result.ticket_id,
        "intent": result.intent.model_dump() if result.intent else None,
        "mode": request.mode,
        "model": model,
        "model_calls": result.steps,
        "api_calls": result.steps if request.mode == "real" else 0,
        "tool_calls": sum(event.get("event") == "tool_result" for event in result.trace),
        "stop_reason": result.stop_reason,
        "pending_lookup": result.pending_lookup,
        "trace": result.trace,
    }


class SALHandler(BaseHTTPRequestHandler):
    def _services(self) -> Services:
        return getattr(self.server, "services", None) or DEFAULT_SERVICES

    def _is_staff_authorized(self) -> bool:
        expected = get_staff_token()
        provided = self.headers.get("X-Staff-Token", "").strip()
        return bool(expected) and bool(provided) and hmac.compare_digest(provided, expected)

    def _read_json_body(self) -> bytes:
        size = int(self.headers.get("Content-Length", "0"))
        if self.headers.get_content_type() != "application/json" or not 0 < size <= 32768:
            raise ValueError("Invalid content type or payload size.")
        return self.rfile.read(size)

    def _send(self, status: HTTPStatus, body: bytes, content_type: str, *, download: bool = False) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; object-src 'none'")
        if download:
            self.send_header("Content-Disposition", 'attachment; filename="buoi1.txt"')
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self) -> None:
        parsed = urlsplit(self.path)
        route = parsed.path

        if route == "/api/staff/queue":
            if not self._is_staff_authorized():
                self._json(HTTPStatus.FORBIDDEN, {"error": "Yêu cầu quyền nhân viên hợp lệ (STAFF_TOKEN)."})
                return
            items = self._services().list_pending()
            approvals = [t.model_dump(mode="json") for t in items if t.status == "pending_approval"]
            support = [t.model_dump(mode="json") for t in items if t.kind == "support"]
            self._json(
                HTTPStatus.OK,
                {
                    "approvals": approvals,
                    "support": support,
                    "all": [t.model_dump(mode="json") for t in items],
                },
            )
            return

        ticket_match = _TICKET_GET_RE.match(route)
        if ticket_match:
            ticket_id = ticket_match.group(1)
            is_staff = self._is_staff_authorized()
            params = parse_qs(parsed.query)
            customer_id = (params.get("customer_id") or [""])[0].strip()
            if not is_staff and not customer_id:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "Thiếu customer_id để xem trạng thái phiếu."})
                return
            try:
                ticket = self._services().get_ticket(
                    ticket_id,
                    "staff" if is_staff else customer_id,
                    "staff" if is_staff else "customer",
                )
            except PermissionError as error:
                self._json(HTTPStatus.FORBIDDEN, {"error": str(error)})
                return
            if ticket is None:
                self._json(HTTPStatus.NOT_FOUND, {"error": f"Không tìm thấy phiếu {ticket_id}."})
                return
            self._json(HTTPStatus.OK, {"ticket": ticket.model_dump(mode="json")})
            return

        download = route == "/runs/buoi1.txt"
        if download:
            path, content_type = RUN_PATH, "text/plain; charset=utf-8"
        elif route in STATIC_ROUTES:
            path, content_type = STATIC_ROUTES[route]
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Trang không tồn tại."})
            return
        try:
            body = read_output(path) if download else path.read_bytes()
        except OSError:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Không đọc được tệp."})
            return
        self._send(HTTPStatus.OK, body, content_type, download=download)

    def do_POST(self) -> None:
        route = urlsplit(self.path).path

        decision_match = _STAFF_DECISION_RE.match(route)
        if decision_match:
            if not self._is_staff_authorized():
                self._json(HTTPStatus.FORBIDDEN, {"error": "Chỉ nhân viên có STAFF_TOKEN hợp lệ mới được duyệt phiếu."})
                return
            try:
                req = StaffDecisionRequest.model_validate_json(self._read_json_body())
            except ValueError:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "Dữ liệu quyết định duyệt không hợp lệ."})
                return
            ticket_id = decision_match.group(1)
            try:
                ticket = self._services().decide(ticket_id, req.decision, req.staff_name, req.note)
            except KeyError as error:
                self._json(HTTPStatus.NOT_FOUND, {"error": str(error)})
                return
            except ValueError as error:
                self._json(HTTPStatus.CONFLICT, {"error": str(error)})
                return
            self._json(HTTPStatus.OK, {"ticket": ticket.model_dump(mode="json")})
            return

        reply_match = _STAFF_REPLY_RE.match(route)
        if reply_match:
            if not self._is_staff_authorized():
                self._json(HTTPStatus.FORBIDDEN, {"error": "Chỉ nhân viên có STAFF_TOKEN hợp lệ mới được trả lời phiếu."})
                return
            try:
                req = StaffReplyRequest.model_validate_json(self._read_json_body())
            except ValueError:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "Nội dung phản hồi không hợp lệ."})
                return
            ticket_id = reply_match.group(1)
            try:
                ticket = self._services().reply_ticket(ticket_id, req.text, req.staff_name)
            except KeyError as error:
                self._json(HTTPStatus.NOT_FOUND, {"error": str(error)})
                return
            except ValueError as error:
                self._json(HTTPStatus.CONFLICT, {"error": str(error)})
                return
            self._json(HTTPStatus.OK, {"ticket": ticket.model_dump(mode="json")})
            return

        if route not in {"/api/chat", "/api/samples"}:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Đường dẫn không tồn tại."})
            return

        try:
            raw_body = self._read_json_body()
            schema = ChatRequest if route == "/api/chat" else SamplesRequest
            request = schema.model_validate_json(raw_body)
        except ValueError:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "Yêu cầu không hợp lệ. Hãy kiểm tra câu hỏi và chế độ."})
            return

        try:
            with _chat_for_mode(request.mode) as (model_chat, model):
                if isinstance(request, ChatRequest):
                    result = run_chat(request, self._services(), chat_fn=model_chat)
                    payload: dict[str, Any] = {"run": describe_chat_result(request, result, model)}
                else:
                    runs = run_samples(model_chat, mode=request.mode, model=model, output=RUN_PATH)
                    payload = {"runs": runs, "output": "runs/buoi1.txt"}
        except ValueError:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "Hãy kiểm tra cấu hình API trường trong .env."})
            return
        except SampleSaveError as error:
            self.log_error("Could not save sample output: %s", error.__cause__)
            payload = {
                "runs": error.runs,
                "output": None,
                "download_text": error.text,
                "warning": "Không ghi được runs/buoi1.txt. Bạn vẫn có thể tải kết quả vừa chạy.",
            }
        self._json(HTTPStatus.OK, payload)


def main() -> None:
    parser = argparse.ArgumentParser(description="Mở giao diện SAL trên máy này")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), SALHandler) as server:
        server.services = real_services()  # type: ignore[attr-defined]
        print(
            f"Mở http://127.0.0.1:{server.server_port} để dùng SAL "
            "(đã bật Memory SQLite, PermissionGate, Audit JSONL & Guard).",
            flush=True,
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
