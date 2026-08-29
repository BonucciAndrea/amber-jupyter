"""End-to-end kernel tests: a real kernel process, real Jupyter messages.

These drive the kernel the way JupyterLab does -- over ZMQ, with execute_request
and the reply stream -- rather than calling ``do_execute`` in-process. That is
deliberate: most of what can go wrong with a kernel (the kernelspec pointing at
the wrong interpreter, the engine failing to boot in a fresh process, output
going to the wrong stream, a magic swallowing a message) is invisible to a
test that never starts a process.
"""
from __future__ import annotations

import queue

import pytest

jupyter_client = pytest.importorskip("jupyter_client")
from jupyter_client.manager import start_new_kernel  # noqa: E402


@pytest.fixture(scope="module")
def kernel():
    manager, client = start_new_kernel(kernel_name="amber", startup_timeout=120)
    yield client
    client.stop_channels()
    manager.shutdown_kernel(now=True)


def shell_reply(client, msg_id, timeout=120):
    """The shell reply to `msg_id`, skipping any that belong to another request.

    A slow-booting kernel -- and this one boots the whole engine in __init__ --
    answers several of the kernel_info probes that ``wait_for_ready`` sends while
    it is still coming up, so start-up leaves a handful of stale kernel_info
    replies queued on the shell channel. Correlating on the parent msg_id is the
    only way to read *this* request's reply rather than one of those.
    """
    while True:
        reply = client.get_shell_msg(timeout=timeout)
        if reply["parent_header"].get("msg_id") == msg_id:
            return reply


def run(client, code, timeout=120):
    """Execute `code`; return (reply, [iopub messages])."""
    msg_id = client.execute(code)
    messages = []
    while True:
        try:
            msg = client.get_iopub_msg(timeout=timeout)
        except queue.Empty:
            break
        if msg["parent_header"].get("msg_id") != msg_id:
            continue
        messages.append(msg)
        if msg["msg_type"] == "status" and msg["content"]["execution_state"] == "idle":
            break
    reply = shell_reply(client, msg_id, timeout)
    return reply, messages


def results(messages):
    return [m["content"]["data"] for m in messages
            if m["msg_type"] in ("execute_result", "display_data")]


def streams(messages):
    return "".join(m["content"]["text"] for m in messages if m["msg_type"] == "stream")


def test_kernel_starts_and_reports_the_engine(kernel):
    reply, messages = run(kernel, "2+3")
    assert reply["content"]["status"] == "ok"
    data = results(messages)
    assert data and "5" in data[0]["text/plain"]


def test_amber_is_the_default_language(kernel):
    reply, messages = run(kernel, "sum 1 2 3 4 5")
    assert reply["content"]["status"] == "ok"
    assert "15" in results(messages)[0]["text/plain"]


def test_bare_qsql_works_in_a_cell(kernel):
    run(kernel, "gentq 20000")
    reply, messages = run(kernel, "select vwap:wavg[sz;px], n:#px by sym from trades")
    assert reply["content"]["status"] == "ok"
    data = results(messages)[0]
    assert "text/html" in data
    assert "amber-grid" in data["text/html"]
    assert "vwap" in data["text/html"]


def test_table_html_carries_type_tags_and_a_row_count(kernel):
    reply, messages = run(kernel, "select from trades")
    html = results(messages)[0]["text/html"]
    assert "class='t'" in html          # per-column type tag
    assert "rows &times;" in html       # footer with the true row count


def test_html_output_always_has_a_plain_alternative(kernel):
    """A notebook gets exported, diffed and read over terminal clients. Every
    rich output must degrade to something readable."""
    reply, messages = run(kernel, "3#trades")
    data = results(messages)[0]
    assert "text/plain" in data and data["text/plain"].strip()


def test_engine_errors_are_reported_not_swallowed(kernel):
    reply, messages = run(kernel, "noSuchGlobalAtAll+1")
    assert reply["content"]["status"] == "error"
    assert "value" in reply["content"]["evalue"] or \
           any("value" in line for line in reply["content"]["traceback"])


def test_kernel_survives_an_error(kernel):
    run(kernel, "noSuchGlobalAtAll+1")
    reply, messages = run(kernel, "40+2")
    assert reply["content"]["status"] == "ok"
    assert "42" in results(messages)[0]["text/plain"]


def test_python_magic_shares_the_process(kernel):
    reply, messages = run(kernel, "%%python\nimport sys\nprint(sys.executable)")
    assert reply["content"]["status"] == "ok"
    assert streams(messages).strip()


def test_python_cells_see_amber_globals_zero_copy(kernel):
    """The headline claim of the whole kernel: a NumPy array in a %%python cell
    is the engine's own buffer, not a copy of it."""
    code = (
        "%%python\n"
        "import numpy as np\n"
        "px = A.trades['px']\n"
        "raw = A.raw('trades').column(2)\n"
        "print(type(px).__name__, px.dtype, px.ctypes.data == raw.handle())\n"
    )
    reply, messages = run(kernel, code)
    assert reply["content"]["status"] == "ok"
    assert streams(messages).strip() == "ndarray float64 True"


def test_python_cell_state_persists(kernel):
    run(kernel, "%%python\nsaved_value = 4321")
    reply, messages = run(kernel, "%%python\nprint(saved_value)")
    assert streams(messages).strip() == "4321"


def test_python_can_write_back_into_the_engine(kernel):
    run(kernel, "%%python\nimport numpy as np\nA['fromPython'] = np.arange(10, dtype=np.int64)")
    reply, messages = run(kernel, "sum fromPython")
    assert "45" in results(messages)[0]["text/plain"]


def test_time_magic(kernel):
    reply, messages = run(kernel, "%%time\nsum til 100000")
    assert reply["content"]["status"] == "ok"
    assert "ms" in streams(messages)


def test_ast_magic_captures_c_level_output(kernel):
    """\\ast prints from C straight to fd 1. Capturing it needs the file
    descriptor redirected, not sys.stdout rebound -- this is the regression
    test for that."""
    reply, messages = run(kernel, "%ast 1+2*3")
    assert reply["content"]["status"] == "ok"
    assert streams(messages).strip()


def test_unknown_magic_says_so(kernel):
    reply, _ = run(kernel, "%%nosuchmagic\n1")
    assert reply["content"]["status"] == "error"
    assert "UnknownMagic" in reply["content"]["ename"]


def test_completion_uses_the_live_namespace(kernel):
    run(kernel, "myVeryOwnGlobal:42")
    msg_id = kernel.complete("myVeryOwn", 9)
    reply = shell_reply(kernel, msg_id, 60)
    assert "myVeryOwnGlobal" in reply["content"]["matches"]


def test_completion_offers_table_columns(kernel):
    msg_id = kernel.complete("select from trades where s", 26)
    reply = shell_reply(kernel, msg_id, 60)
    assert any(m.startswith("s") for m in reply["content"]["matches"])


def test_inspect_shows_what_a_name_holds(kernel):
    msg_id = kernel.inspect("trades", 3)
    reply = shell_reply(kernel, msg_id, 60)
    assert reply["content"]["found"]
    assert "table" in reply["content"]["data"]["text/plain"]


def test_is_complete_tracks_brackets(kernel):
    msg_id = kernel.is_complete("(1;2")
    assert shell_reply(kernel, msg_id, 60)["content"]["status"] == "incomplete"
    msg_id = kernel.is_complete("(1;2)")
    assert shell_reply(kernel, msg_id, 60)["content"]["status"] == "complete"
