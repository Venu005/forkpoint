from forkpoint.errors import ProviderError
from forkpoint.models import ToolCall
from forkpoint.providers.fake import text_response, tool_response
from forkpoint.replay.diff import diff_runs

from .conftest import Recorder, standard_script


async def test_identical_runs_never_diverge(recorder: Recorder) -> None:
    a = await recorder.record(standard_script())
    b = await recorder.record(standard_script())
    diff = diff_runs(a, b)
    assert diff.first_divergence is None
    assert all(s.same for s in diff.steps)
    assert diff.a.stop == diff.b.stop == "completed"
    assert diff.a.steps == 3
    assert diff.related is None
    assert diff.steps[0].a is not None
    assert diff.steps[0].a.describe() == 'double({"x": 2}), forbidden({}), [1 error result(s)]'
    assert diff.steps[2].a is not None
    assert diff.steps[2].a.describe() == "reply: 2 doubled is 4, then 8"


async def test_divergence_by_arguments_and_length(recorder: Recorder) -> None:
    a = await recorder.record(standard_script())
    b = await recorder.record(
        [
            standard_script()[0],
            tool_response(ToolCall(id="c", name="double", arguments={"x": 99})),
            tool_response(ToolCall(id="d", name="double", arguments={"x": 1})),
            text_response("different ending"),
        ]
    )
    diff = diff_runs(a, b)
    assert diff.first_divergence == 2
    assert [s.same for s in diff.steps] == [True, False, False, False]
    assert diff.steps[3].a is None
    assert diff.b.steps == 4


async def test_failed_step_is_described(recorder: Recorder) -> None:
    a = await recorder.record(standard_script())
    b = await recorder.record(
        [standard_script()[0], ProviderError("down", provider="x", retryable=True)]
    )
    diff = diff_runs(a, b)
    assert diff.first_divergence == 2
    assert diff.steps[1].b is not None
    assert diff.steps[1].b.describe() == "model call failed"
    assert diff.b.stop == "error"
