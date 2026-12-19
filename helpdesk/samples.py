"""Run the three lab questions and write evidence from the actual agent results."""

import json
import logging
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from typing import Any, Literal

from .agent import AgentResult, run_agent
from .demo import DEMO_QUESTIONS
from .model import Chat

Mode = Literal["offline", "real"]
RUN_PATH = Path(__file__).resolve().parents[1] / "runs" / "buoi1.txt"
_output_lock = Lock()
_logger = logging.getLogger(__name__)


class SampleSaveError(OSError):
    def __init__(self, runs: list[dict[str, Any]], text: str):
        super().__init__("Could not save the sample output")
        self.runs = runs
        self.text = text


def describe_run(question: str, result: AgentResult, mode: Mode, model: str) -> dict[str, Any]:
    return {
        "question": question,
        "answer": result.answer,
        "intent": result.intent.model_dump() if result.intent else None,
        "mode": mode,
        "model": model,
        "model_calls": result.steps,
        "api_calls": result.steps if mode == "real" else 0,
        "tool_calls": sum(event["event"] == "tool_result" for event in result.trace),
        "stop_reason": result.stop_reason,
        "pending_lookup": result.pending_lookup,
        "trace": result.trace,
    }


def _format_runs(runs: list[dict[str, Any]]) -> str:
    lines = ["SAL · Lab Buổi 1", f"Chế độ = {runs[0]['mode']}", f"Model = {runs[0]['model']}"]
    for index, run in enumerate(runs, 1):
        lines.extend([
            "",
            f"Câu {index}. {run['question']}",
            "Phân loại = " + json.dumps(run["intent"], ensure_ascii=False),
            f"Câu trả lời = {run['answer']}",
            f"Lượt model = {run['model_calls']} | Gọi API = {run['api_calls']} | Gọi tool = {run['tool_calls']}",
            f"Lý do dừng = {run['stop_reason']}",
            "Trace",
        ])
        lines.extend(json.dumps(event, ensure_ascii=False) for event in run["trace"])
    return "\n".join(lines) + "\n"


def _overwrite_existing(output: Path, content: bytes) -> None:
    with output.open("r+b") as file:
        previous = file.read()
        file.seek(0)
        try:
            file.write(content)
            file.truncate()
            file.flush()
        except OSError:
            try:
                file.seek(0)
                file.write(previous)
                file.truncate()
                file.flush()
            except OSError:
                _logger.exception("Could not restore the previous sample output")
            raise


def _save_output(output: Path, content: bytes) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with NamedTemporaryFile(dir=output.parent, delete=False) as file:
            temp_path = Path(file.name)
            file.write(content)
        temp_path.replace(output)
    except PermissionError:
        if not output.is_file():
            raise
        # An open Windows file can allow writing while refusing replacement.
        _overwrite_existing(output, content)
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                _logger.warning("Could not remove the temporary sample output", exc_info=True)


def read_output(output: Path) -> bytes:
    with _output_lock:
        return output.read_bytes()


def run_samples(chat: Chat, *, mode: Mode, model: str, output: Path) -> list[dict[str, Any]]:
    runs = [describe_run(question, run_agent(question, chat), mode, model) for question in DEMO_QUESTIONS.values()]
    text = _format_runs(runs)
    try:
        with _output_lock:
            _save_output(output, text.encode("utf-8"))
    except OSError as error:
        raise SampleSaveError(runs, text) from error
    return runs
