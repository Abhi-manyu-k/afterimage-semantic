"""Asking the local model for one finished thing (a question, three what-ifs, a line read both ways) without leaving the
page guessing. The reply is a stream of small steps: what is being waited for, once a second, and then the result.

If the page stops listening, the model stops too."""

from __future__ import annotations

import json
import queue
import threading
from typing import Any, Callable, Iterator

from fastapi.responses import StreamingResponse

from .llm import LocalLLMClient


def steps(llm: LocalLLMClient | None, work: Callable[[LocalLLMClient], dict[str, Any]]) -> Iterator[dict[str, Any]]:
    if llm is None:
        yield {"error": "not_connected"}
        return
    for step in llm.before() if llm.before else ():
        yield step
        if "error" in step:
            return
    mail: "queue.SimpleQueue[Any]" = queue.SimpleQueue()
    trouble: list[str] = []
    asks = _Listening(llm, trouble)

    def run() -> None:
        try:
            mail.put(work(asks))  # type: ignore[arg-type]
        except Exception as exc:  # the page has to hear of it, whatever it was
            trouble.append("failed")
            mail.put(exc)

    threading.Thread(target=run, daemon=True).start()
    waited = 0
    try:
        while True:
            try:
                got = mail.get(timeout=1.0)
                break
            except queue.Empty:
                waited += 1
                yield {"waiting": "reading", "seconds": waited}
    except GeneratorExit:
        asks.over = True
        llm.hang_up()
        raise
    if isinstance(got, Exception) or not any(got.values()):
        yield {"error": trouble[-1] if trouble else "empty"}
    else:
        yield {**got, "done": True}


class _Listening:
    """The model, with a note kept of what went wrong, and an ear for the page having gone."""

    def __init__(self, llm: LocalLLMClient, trouble: list[str]):
        self.llm, self.trouble, self.over = llm, trouble, False
        self._used = False

    def generate(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        if self.over:
            return {"text": None}
        if not self._used:
            kwargs.setdefault("_skip_before", True)
            self._used = True
        got = self.llm.generate(*args, **kwargs)
        if got.get("trouble"):
            self.trouble.append(got["trouble"])
            self.over = got["trouble"] != "empty"  # asking again straight away would only fail again
        return got


def told(llm: LocalLLMClient | None, work: Callable[[LocalLLMClient], dict[str, Any]]) -> StreamingResponse:
    return StreamingResponse((json.dumps(s, ensure_ascii=False) + "\n" for s in steps(llm, work)), media_type="application/x-ndjson")


__all__ = ["steps", "told"]
