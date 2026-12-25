"""What happens when Runware is slow, busy or out of reach: nothing paid for is lost, and nothing is paid for twice."""

import base64

import httpx
import pytest
from conftest import jpeg

from app import runware

SEND = runware._send  # before conftest.py fakes it
IMAGE = {"imageBase64Data": base64.b64encode(jpeg()).decode(), "cost": 0.05}
TASK = {"taskType": "imageInference", "taskUUID": "t1"}


def ok(**result) -> httpx.Response:
    return httpx.Response(200, json={"data": [result]})


def refused(code: str, status: int = 400, **more) -> httpx.Response:
    return httpx.Response(status, json={"errors": [{"code": code, "message": "No.", "taskUUID": "t1", **more}]})


@pytest.fixture
def runware_says(monkeypatch):
    """Script Runware's answers. Returns the types of the tasks it was sent, and how long each wait was."""
    def script(*answers):
        left, sent, waits = list(answers), [], []

        def post(url, json, **_):
            sent.append(json[0]["taskType"])
            answer = left.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setenv("RUNWARE_API_KEY", "key")
        monkeypatch.setattr(runware, "_send", SEND)
        monkeypatch.setattr(runware.httpx, "post", post)
        monkeypatch.setattr(runware.time, "sleep", waits.append)
        return sent, waits
    return script


@pytest.mark.parametrize("answer", [ok(status="processing"), httpx.ReadTimeout("slow"), httpx.Response(504),
                                    httpx.RemoteProtocolError("dropped")])
def test_a_task_that_may_have_run_is_asked_for_and_never_sent_again(runware_says, answer):
    sent, _ = runware_says(answer, httpx.ReadTimeout("again"), httpx.ConnectError("offline"), httpx.Response(502),
                           refused("inferenceRateLimitExceeded", 429), ok(status="processing"), ok(**IMAGE))
    assert runware._render(TASK, 60, "imageBase64Data") == IMAGE
    assert sent == ["imageInference"] + ["getResponse"] * 6


@pytest.mark.parametrize("answer, wait", [
    (refused("serviceOverloaded", 503, retryAfter=7), 7), (refused("providerRateLimitExceeded"), 3),
    (httpx.Response(429), 3), (httpx.ConnectError("offline"), 3)])
def test_a_task_refused_before_it_ran_is_sent_again(runware_says, answer, wait):
    sent, waits = runware_says(answer, ok(**IMAGE))
    assert runware._render(TASK, 60, "imageBase64Data") == IMAGE
    assert sent == ["imageInference"] * 2 and waits == [wait]


def test_any_other_failure_ends_the_render_and_says_what_to_look_up(runware_says):
    sent, _ = runware_says(refused("timeoutProvider"))
    with pytest.raises(RuntimeError, match=r"No\. \(timeoutProvider, task t1\)"):
        runware._render(TASK, 60, "imageBase64Data")
    assert len(sent) == 1


def test_it_gives_up_when_runware_stays_busy(runware_says):
    sent, waits = runware_says(*[refused("serviceOverloaded")] * 4)
    with pytest.raises(RuntimeError, match="serviceOverloaded"):
        runware._render(TASK, 60, "imageBase64Data")
    assert waits == list(runware.RETRY_WAITS)


def test_it_does_not_wait_for_ever(runware_says):
    runware_says(ok(status="processing"))
    with pytest.raises(RuntimeError, match="Not ready"):
        runware._render(TASK, -1, "imageBase64Data")
