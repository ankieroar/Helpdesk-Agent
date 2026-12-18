"""Local web entry point for the SAL lab."""

import argparse
import json
from collections.abc import Iterator
from contextlib import contextmanager
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from .agent import run_agent
from .demo import offline_chat
from .model import Chat, school_chat
from .samples import RUN_PATH, Mode, SampleSaveError, describe_run, read_output, run_samples
from .utterance import LookupIntent

STATIC_DIR = Path(__file__).with_name("static")
STATIC_ROUTES = {
    "/": (STATIC_DIR / "index.html", "text/html; charset=utf-8"),
    "/assets/sal.css": (STATIC_DIR / "sal.css", "text/css; charset=utf-8"),
    "/assets/sal.js": (STATIC_DIR / "sal.js", "text/javascript; charset=utf-8"),
}


class SamplesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    mode: Mode = "offline"


class ChatRequest(SamplesRequest):
    question: Annotated[str, Field(min_length=1, max_length=2000)]
    use_tools: bool = True
    pending_lookup: LookupIntent | None = None


@contextmanager
def _chat_for_mode(mode: Mode) -> Iterator[tuple[Chat, str]]:
    if mode == "offline":
        yield offline_chat, "Quy tắc offline"
    else:
        with school_chat() as chat:
            yield chat, chat.model


class SALHandler(BaseHTTPRequestHandler):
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
        route = urlsplit(self.path).path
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
        if route not in {"/api/chat", "/api/samples"}:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Đường dẫn không tồn tại."})
            return

        try:
            size = int(self.headers.get("Content-Length", "0"))
            if self.headers.get_content_type() != "application/json" or not 0 < size <= 32768:
                raise ValueError
            schema = ChatRequest if route == "/api/chat" else SamplesRequest
            request = schema.model_validate_json(self.rfile.read(size))
        except ValueError:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "Yêu cầu không hợp lệ. Hãy kiểm tra câu hỏi và chế độ."})
            return

        try:
            with _chat_for_mode(request.mode) as (chat, model):
                if isinstance(request, ChatRequest):
                    question = request.question.strip()
                    result = run_agent(
                        question, chat, use_tools=request.use_tools, pending_lookup=request.pending_lookup
                    )
                    payload = {"run": describe_run(question, result, request.mode, model)}
                else:
                    runs = run_samples(chat, mode=request.mode, model=model, output=RUN_PATH)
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
        print(f"Mở http://127.0.0.1:{server.server_port} để dùng SAL.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
