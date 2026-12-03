"""``solidseas mcp``: the REST service's reads for any MCP app (``docs/MCP.md``, "Reading your
CAD files from any MCP app").

Every tool runs in process against the fixtures, through the service's own ``Server``
built without a port, and its ``data`` is compared with what the REST route answers for
the same request on the same root. Then the refusals (a path outside the root, a link,
the machine policy), the tool definitions, the protocol (ping and cancellation while a
call works, unknown methods and tools, bad arguments) and one run over a real pipe to
``python -m solidseas mcp`` that ends when standard input closes.
"""

import base64
import io
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from serve_support import PNG, Running
from solidseas import Root, Roots, cli, mcpwire, open_document, policy
from solidseas.serve import ROUTES, ServeConfig, Server, mcp
from support import ASSEMBLY, NATIVE, PARTS, fixture_path, within

pytestmark = pytest.mark.usefixtures("outbound_guard")
SRC = Path(__file__).resolve().parents[1] / "src"
WINDOWS = sys.platform == "win32"
CORE_TOOLS = {
    "roots",
    "list_folder",
    "document_info",
    "properties",
    "configurations",
    "components",
    "references",
    "bill_of_materials",
    "path_report",
    "preview",
}
CATALOG_TOOLS = {"search", "where_used", "duplicates", "missing_references", "recent_changes"}


@pytest.fixture(scope="module")
def root(tmp_path_factory) -> Path:
    base = tmp_path_factory.mktemp("mcp") / "jobs"
    base.mkdir()
    for name in NATIVE:
        shutil.copy2(fixture_path(name), base / name)
    (base / "sub").mkdir()
    shutil.copy2(fixture_path(PARTS[3]), base / "sub" / PARTS[3])
    outside = base.parent / "outside"
    outside.mkdir()
    shutil.copy2(fixture_path(PARTS[1]), outside / PARTS[1])
    try:
        os.symlink(outside, base / "linked", target_is_directory=True)
    except OSError:  # Windows without the right to make links: the link test skips
        pass
    return base


class Connector:
    """The tools over a Server that listens on no port, and a counter for request ids."""

    def __init__(self, root: Path, **config) -> None:
        cfg = ServeConfig(roots=Roots([Root("jobs", str(root))]), tokens={}, workers=2, **config)
        self.server = Server(cfg, listen=False)
        self.server.start()
        assert self.server.wait_ready(120)
        self.connector = mcp.FileConnector(self.server)
        self.endpoint = self.connector.endpoint()
        self.ids = iter(range(1, 1_000_000))
        self.texts: list[str] = []

    def rpc(self, method: str, params: dict | None = None) -> dict:
        message = {"jsonrpc": "2.0", "id": next(self.ids), "method": method}
        if params is not None:
            message["params"] = params
        reply = self.endpoint.handle(message)
        self.texts.append(json.dumps(reply))
        return reply

    def call(self, name: str, **args) -> dict:
        return self.rpc("tools/call", {"name": name, "arguments": args})["result"]

    def close(self) -> None:
        self.server.shutdown(close_pool=True)


@pytest.fixture(scope="module")
def conn(root):
    c = Connector(root)
    yield c
    c.close()


@pytest.fixture(scope="module")
def rest(root):
    running = Running({"jobs": root})
    yield running
    running.close()


def _ok(result: dict) -> dict:
    assert result["isError"] is False, result["content"][0]["text"]
    env = result["structuredContent"]
    assert json.loads(result["content"][0]["text"]) == env  # the same envelope, as compact text
    return env


def _error(result: dict) -> dict:
    assert result["isError"] is True
    env = result["structuredContent"]
    assert env["ok"] is False and env["error"]["reader_message"] is None
    return env["error"]


# --------------------------------------------------------------------------- tools and data
def test_tools_list_their_routes_bounds_and_hints(conn):
    tools = {t["name"]: t for t in conn.rpc("tools/list")["result"]["tools"]}
    assert set(tools) == CORE_TOOLS
    for tool in mcp.TOOLS:
        route = ROUTES[tool.route]
        assert set(tool.arguments) <= set(route.params), tool.name
        if tool.name not in tools:
            continue
        t = tools[tool.name]
        assert t["annotations"]["readOnlyHint"] is True and t["annotations"]["openWorldHint"] is False
        schema = t["inputSchema"]
        assert schema["additionalProperties"] is False and set(schema["properties"]) == set(tool.arguments)
        assert set(schema.get("required", ())) == {n for n in tool.arguments if route.params[n].required}
        assert t["description"] and all(p["description"] for p in schema["properties"].values())
    comp = tools["components"]["inputSchema"]["properties"]
    assert comp["max_depth"] == {**comp["max_depth"], "type": "integer", "minimum": 1, "maximum": 32}
    assert comp["max_nodes"]["maximum"] == 10_000 and comp["flat"]["type"] == "boolean"
    listing = tools["list_folder"]["inputSchema"]["properties"]
    assert listing["include"]["items"]["enum"] == ["properties", "configurations", "preview", "preview_data"]
    assert listing["limit"]["minimum"] == 1 and listing["limit"]["maximum"] == 500
    assert tools["bill_of_materials"]["inputSchema"]["properties"]["type"]["enum"] == [
        "top",
        "parts",
        "indented",
    ]
    assert "jobs" in tools["document_info"]["inputSchema"]["properties"]["root"]["description"]


def test_initialize_names_the_roots_by_id_and_never_their_paths(conn, root):
    result = conn.rpc("initialize", {"protocolVersion": "2099-01-01"})["result"]
    assert result["protocolVersion"] == mcpwire.LEGACY_VERSIONS[0]  # initialize never agrees a modern one
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert "jobs (project)" in result["instructions"] and str(root) not in result["instructions"]
    assert (
        conn.rpc("initialize", {"protocolVersion": "2024-11-05"})["result"]["protocolVersion"] == "2024-11-05"
    )


MODERN = {
    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    "io.modelcontextprotocol/clientCapabilities": {},
    "io.modelcontextprotocol/clientInfo": {"name": "t", "version": "1"},
}


def test_a_2026_07_28_client_needs_no_handshake(conn, root):
    """The 2026-07-28 specification has no initialize: each request names its version and
    the client's capabilities in _meta, and server/discover says what the server speaks."""
    found = conn.rpc("server/discover", {"_meta": MODERN})["result"]
    assert found["resultType"] == "complete" and found["supportedVersions"] == list(mcpwire.PROTOCOL_VERSIONS)
    assert found["supportedVersions"][0] == "2026-07-28"
    assert found["capabilities"] == {"tools": {"listChanged": False}}
    assert found["_meta"] == {"io.modelcontextprotocol/serverInfo": conn.endpoint.info}
    assert "jobs (project)" in found["instructions"] and str(root) not in found["instructions"]
    assert (found["ttlMs"], found["cacheScope"]) == (0, "private")
    listed = conn.rpc("tools/list", {"_meta": MODERN})["result"]
    assert listed["resultType"] == "complete" and (listed["ttlMs"], listed["cacheScope"]) == (0, "private")
    assert listed["tools"] == conn.rpc("tools/list")["result"]["tools"]
    answer = conn.rpc("tools/call", {"name": "roots", "arguments": {}, "_meta": MODERN})["result"]
    assert answer["resultType"] == "complete" and _ok(answer)["kind"] == "roots"
    assert answer["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == mcp.SERVER_NAME
    refused = conn.rpc("tools/call", {"name": "nope", "arguments": {}, "_meta": MODERN})["error"]
    assert refused["code"] == mcpwire.INVALID_PARAMS
    assert conn.rpc("ping", {"_meta": MODERN})["error"]["code"] == mcpwire.METHOD_NOT_FOUND  # no ping now


def test_a_version_the_server_does_not_speak_is_refused_with_the_ones_it_does(conn):
    asked = {**MODERN, "io.modelcontextprotocol/protocolVersion": "2099-01-01"}
    error = conn.rpc("tools/call", {"name": "roots", "_meta": asked})["error"]
    assert error["code"] == mcpwire.UNSUPPORTED_PROTOCOL_VERSION == -32022
    assert error["message"] == "Unsupported protocol version"
    assert error["data"] == {"supported": list(mcpwire.PROTOCOL_VERSIONS), "requested": "2099-01-01"}
    for meta in (
        {"io.modelcontextprotocol/protocolVersion": "2026-07-28"},  # no client capabilities
        {**MODERN, "io.modelcontextprotocol/protocolVersion": 2026},
    ):
        assert conn.rpc("tools/list", {"_meta": meta})["error"]["code"] == mcpwire.INVALID_PARAMS
    assert conn.rpc("server/discover")["error"]["code"] == mcpwire.INVALID_PARAMS  # it names no version
    # an older client, which names no version or a legacy one, is answered as before
    assert "resultType" not in conn.rpc("tools/list")["result"]
    legacy = {**MODERN, "io.modelcontextprotocol/protocolVersion": "2025-06-18"}
    assert "resultType" not in conn.rpc("tools/list", {"_meta": legacy})["result"]
    old = conn.rpc("initialize", {"protocolVersion": "2025-06-18"})["result"]
    assert old["protocolVersion"] == "2025-06-18"


@pytest.mark.parametrize(
    ("tool", "route", "extra"),
    [
        ("document_info", "document", {}),
        ("properties", "properties", {}),
        ("properties", "properties", {"view": "file"}),
        ("configurations", "configurations", {}),
        ("components", "components", {}),
        ("components", "components", {"flat": True, "max_depth": 2}),
        ("references", "references", {}),
        ("references", "references", {"resolve": True}),
        ("path_report", "path-report", {}),
    ],
)
def test_each_document_answers_what_the_rest_route_answers(conn, rest, tool, route, extra):
    for name in NATIVE:
        env = _ok(conn.call(tool, root="jobs", path=name, **extra))
        query = {k: ("1" if v is True else str(v)) for k, v in extra.items()}
        r = rest.get(route, root="jobs", path=name, **query)
        assert r.status == 200 and env == r.json(), (tool, name)


def test_a_bom_and_a_listing_are_the_rest_routes(conn, rest):
    for bom_type in ("top", "parts", "indented"):
        env = _ok(conn.call("bill_of_materials", root="jobs", path=ASSEMBLY, type=bom_type, columns="A,B"))
        want = rest.get("bom", root="jobs", path=ASSEMBLY, type=bom_type, columns="A,B").json()
        assert env == want
    env = _ok(conn.call("list_folder", root="jobs", recursive=True, include=["properties", "configurations"]))
    want = rest.get("list", root="jobs", recursive="1", include="properties,configurations").json()
    assert env == want and len(env["data"]["entries"]) >= len(NATIVE) + 1


def test_a_page_says_it_was_cut_and_the_cursor_gets_the_rest(conn):
    first = conn.call("list_folder", root="jobs", limit=2)
    data = _ok(first)["data"]
    assert data["truncated"] is True and data["next_cursor"]
    note = first["content"][1]["text"]
    assert "stopped at the limit of entries" in note and data["next_cursor"] in note
    seen = [e["path"] for e in data["entries"]]
    while data["next_cursor"]:
        data = _ok(conn.call("list_folder", root="jobs", limit=2, cursor=data["next_cursor"]))["data"]
        seen += [e["path"] for e in data["entries"]]
    whole = conn.call("list_folder", root="jobs", limit=500)
    assert seen == [e["path"] for e in _ok(whole)["data"]["entries"]] and len(whole["content"]) == 1


def test_roots_and_preview(conn, rest):
    env = _ok(conn.call("roots"))
    assert env == rest.get("roots").json() and env["data"]["roots"][0]["id"] == "jobs"
    pictures = 0
    for name in NATIVE:
        with open_document(fixture_path(name)) as doc:
            stored = doc.preview()
        result = conn.call("preview", root="jobs", path=name)
        if stored is None:
            assert _error(result)["code"] == "no_preview"
            continue
        assert result["isError"] is False
        image = result["content"][1]
        assert image["type"] == "image" and image["mimeType"] == "image/png"
        png = base64.b64decode(image["data"])
        assert png.startswith(PNG)
        if stored.mime == "image/png":
            assert png == rest.get("preview", root="jobs", path=name).body
            pictures += 1
        meta = result["structuredContent"]
        assert meta["source"] == {"root": "jobs", "path": name} and meta["width"] > 0
    assert pictures >= 1


# --------------------------------------------------------------------------- refusals
@pytest.mark.parametrize(
    ("path", "rule"),
    [
        ("../outside/" + PARTS[1], "dot_component"),
        ("/etc/" + PARTS[1], "absolute"),
        ("sub\\" + PARTS[3], "backslash"),
        ("C:" + PARTS[1], "colon"),
    ],
)
def test_a_path_outside_the_root_is_refused(conn, path, rule):
    err = _error(conn.call("document_info", root="jobs", path=path))
    assert err["code"] == "path_refused" and err["detail"]["rule"] == rule


def test_a_link_out_of_the_root_is_refused(conn, root):
    if not (root / "linked").is_symlink():
        pytest.skip("this account cannot make symbolic links")
    err = _error(conn.call("document_info", root="jobs", path="linked/" + PARTS[1]))
    assert err["code"] == "link_refused" and err["detail"]["rule"] == "link_in_path"
    err = _error(conn.call("list_folder", root="jobs", path="linked"))
    assert err["code"] == "link_refused"


def test_no_answer_holds_a_path_of_this_machine(conn, root):
    every = "\n".join(conn.texts)
    assert conn.texts and str(root) not in every and str(root.parent) not in every
    assert str(root).replace("\\", "\\\\") not in every


def test_the_machine_policy_refuses_every_tool_when_only_a_local_model_may_read(conn, policy_reader):
    calls = [
        (name, {"root": "jobs", "path": ASSEMBLY}) for name in sorted(CORE_TOOLS - {"roots", "list_folder"})
    ]
    calls += [("roots", {}), ("list_folder", {"root": "jobs"})]
    for reader in (policy.Policy(local_only=True), lambda: 1 / 0, lambda: "not a policy"):
        policy_reader(reader)
        for name, args in calls:
            result = conn.call(name, **args)
            assert result["isError"] is True and result["content"][0]["text"] == mcp.LOCAL_ONLY, name
    policy_reader(policy.NO_POLICY)
    assert conn.call("roots")["isError"] is False


def test_the_machine_policy_keeps_pictures_back(conn, policy_reader):
    policy_reader(policy.Policy(images_disabled=True))
    result = conn.call("preview", root="jobs", path=PARTS[1])
    assert result["isError"] is True and result["content"][0]["text"] == mcp.NO_IMAGES
    result = conn.call("list_folder", root="jobs", include=["preview_data"])
    assert result["isError"] is True and result["content"][0]["text"] == mcp.NO_IMAGES
    _ok(conn.call("list_folder", root="jobs", include=["preview"]))
    _ok(conn.call("document_info", root="jobs", path=PARTS[1]))


# --------------------------------------------------------------------------- arguments and protocol
@pytest.mark.parametrize(
    ("tool", "args", "code", "parameter"),
    [
        ("document_info", {"root": "jobs"}, "invalid_argument", "path"),
        ("document_info", {"root": "jobs", "path": PARTS[1], "bogus": 1}, "unknown_parameter", "bogus"),
        ("components", {"root": "jobs", "path": ASSEMBLY, "max_depth": 0}, "invalid_argument", "max_depth"),
        ("components", {"root": "jobs", "path": ASSEMBLY, "max_depth": 2.0}, "invalid_argument", "max_depth"),
        ("components", {"root": "jobs", "path": ASSEMBLY, "flat": "yes"}, "invalid_argument", "flat"),
        ("properties", {"root": "jobs", "path": PARTS[1], "view": "Effective"}, "invalid_argument", "view"),
        ("list_folder", {"root": "jobs", "include": "properties"}, "invalid_argument", "include"),
        ("list_folder", {"root": "jobs", "include": ["thumbnails"]}, "invalid_argument", "include"),
        ("list_folder", {"root": "jobs", "limit": 501}, "invalid_argument", "limit"),
        ("document_info", {"root": "Jobs!", "path": PARTS[1]}, "invalid_argument", "root"),
        ("document_info", {"root": "jobs", "path": ""}, "invalid_argument", "path"),
        ("document_info", {"root": "jobs", "path": "\ud800.SLDPRT"}, "invalid_argument", "path"),
    ],
)
def test_bad_arguments_get_the_routes_own_refusal(conn, tool, args, code, parameter):
    err = _error(conn.call(tool, **args))
    assert err["code"] == code and err["detail"]["parameter"] == parameter


def test_an_unknown_root_or_file(conn):
    err = _error(conn.call("document_info", root="nope", path=PARTS[1]))
    assert err["code"] == "root_not_found"
    result = conn.call("document_info", root="jobs", path="missing.SLDPRT")
    assert _error(result)["code"] == "not_found"
    assert result["structuredContent"]["source"] == {"root": "jobs", "path": "missing.SLDPRT"}


def test_unknown_tools_methods_and_messages_are_protocol_errors(conn):
    for params, code in (
        ({"name": "write_file", "arguments": {}}, mcpwire.INVALID_PARAMS),
        ({"name": "search", "arguments": {"q": "box"}}, mcpwire.INVALID_PARAMS),  # no --catalog
        ({"name": "roots", "arguments": [1]}, mcpwire.INVALID_PARAMS),
        ({"arguments": {}}, mcpwire.INVALID_PARAMS),
    ):
        assert conn.rpc("tools/call", params)["error"]["code"] == code
    assert conn.rpc("resources/list")["error"]["code"] == mcpwire.METHOD_NOT_FOUND
    assert conn.rpc("ping")["result"] == {}
    assert conn.endpoint.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert conn.endpoint.handle([1, 2])["error"]["code"] == mcpwire.INVALID_REQUEST
    assert conn.endpoint.handle({"jsonrpc": "2.0", "id": 1.5, "method": "ping"})["error"]["code"] == (
        mcpwire.INVALID_REQUEST
    )


def test_ping_and_cancel_are_read_while_a_call_works():
    release = threading.Event()
    started = threading.Event()

    def call(name, args, rid):
        started.set()
        release.wait(30)
        return mcpwire.tool_result(["done"])

    endpoint = mcpwire.StdioEndpoint(
        name="t", title="t", version="0", instructions=lambda: "", tools=lambda: [], call=call
    )
    lines = [
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "slow"}},
        {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "slow"}},
        {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 7}},
        {"jsonrpc": "2.0", "id": 9, "method": "ping"},
    ]
    reader = io.BytesIO(b"".join(json.dumps(m).encode() + b"\n" for m in lines) + b"not json\n")
    out = io.BytesIO()
    endpoint.serve(reader, out)  # returns at the end of input, with the calls still waiting
    assert started.wait(10)
    replies = [json.loads(line) for line in out.getvalue().splitlines()]
    assert {"jsonrpc": "2.0", "id": 9, "result": {}} in replies  # answered while both calls wait
    assert any(r.get("error", {}).get("code") == mcpwire.PARSE_ERROR for r in replies)
    release.set()
    assert endpoint.wait_calls(within(10))
    replies = [json.loads(line) for line in out.getvalue().splitlines()]
    ids = [r.get("id") for r in replies]
    assert 8 in ids and 7 not in ids  # a cancelled call's reply is never sent


def _quick_endpoint(call, **limits) -> mcpwire.StdioEndpoint:
    return mcpwire.StdioEndpoint(
        name="t", title="t", version="0", instructions=lambda: "", tools=lambda: [], call=call, **limits
    )


def test_an_id_that_is_a_list_or_an_object_never_ends_the_server():
    # Before, a tools/call or a cancellation whose id was a list or an object raised
    # TypeError out of the reading loop, and the server ended.
    lines = [
        {"jsonrpc": "2.0", "id": [1], "method": "tools/call", "params": {"name": "x"}},
        {"jsonrpc": "2.0", "id": {"a": 1}, "method": "tools/call", "params": {"name": "x"}},
        {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": {"a": 1}}},
        {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": [2]}},
        {"jsonrpc": "2.0", "id": 9, "method": "ping"},
    ]
    endpoint = _quick_endpoint(lambda name, args, rid: mcpwire.tool_result(["done"]))
    out = io.BytesIO()
    endpoint.serve(io.BytesIO(b"".join(json.dumps(m).encode() + b"\n" for m in lines)), out)
    replies = [json.loads(line) for line in out.getvalue().splitlines()]
    assert [r["error"]["code"] for r in replies[:2]] == [mcpwire.INVALID_REQUEST] * 2
    assert replies[2:] == [{"jsonrpc": "2.0", "id": 9, "result": {}}]


def test_calls_past_the_limit_are_refused_at_once_and_cost_no_thread():
    # Before, every call waiting for a turn held a thread and its whole message, without
    # limit: 1,000 calls of 1 MB took the server process to about 1 GB, and past the
    # system's thread limit the reading loop ended.
    release = threading.Event()

    def call(name, args, rid):
        release.wait(30)
        return mcpwire.tool_result(["done"])

    endpoint = _quick_endpoint(call, max_calls=1, max_waiting=2)
    lines = [
        {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": "slow"}} for i in range(10)
    ]
    lines.append({"jsonrpc": "2.0", "id": 99, "method": "ping"})
    out = io.BytesIO()
    before = threading.active_count()
    endpoint.serve(io.BytesIO(b"".join(json.dumps(m).encode() + b"\n" for m in lines)), out)
    try:
        assert threading.active_count() - before <= 3
        replies = [json.loads(line) for line in out.getvalue().splitlines()]
        busy = [r["id"] for r in replies if r.get("error", {}).get("code") == mcpwire.SERVER_BUSY]
        assert busy == list(range(3, 10))
        assert {"jsonrpc": "2.0", "id": 99, "result": {}} in replies
    finally:
        release.set()
    assert endpoint.wait_calls(within(10))
    replies = [json.loads(line) for line in out.getvalue().splitlines()]
    assert sorted(r["id"] for r in replies if "result" in r and r["id"] != 99) == [0, 1, 2]


# --------------------------------------------------------------------------- the catalog and the command
def test_the_catalog_tools_answer_with_catalog(root, rest):
    c = Connector(root, catalog=True)
    try:
        names = {t["name"] for t in c.rpc("tools/list")["result"]["tools"]}
        assert names == CORE_TOOLS | CATALOG_TOOLS
        assert "catalog" in c.rpc("initialize", {})["result"]["instructions"]
        from serve_support import wait_for

        assert wait_for(lambda: c.server._catalog_path is not None, 120)
        hits = _ok(c.call("search", q="boxA"))
        assert hits["kind"] == "catalog_search" and hits["data"]["results"]
        used = _ok(c.call("where_used", root="jobs", path=PARTS[1]))
        assert used["kind"] == "where_used" and used["source"] == {"root": "jobs", "path": PARTS[1]}
        assert _ok(c.call("duplicates", names=True))["kind"] == "duplicates"
        assert _ok(c.call("missing_references", limit=5))["kind"] == "missing_references"
        assert _ok(c.call("recent_changes", since="1d"))["kind"] == "catalog_changes"
        assert _error(c.call("where_used", root="jobs", path="nope.SLDPRT"))["code"] == "not_in_catalog"
    finally:
        c.close()


def test_with_formats_the_model_files_are_listed_read_and_shown(tmp_path):
    """--formats, as for serve: a mesh and a STEP file the test writes, beside a SOLIDWORKS
    part. Without it they are no documents; with it list_folder lists every format the
    server reads unless told which, and document_info and preview read them."""
    import p21_writers as W
    from model_writers import box, stl_binary

    base = tmp_path / "models"
    base.mkdir()
    (base / "block.stl").write_bytes(stl_binary(box(10, 20, 30)))
    f, _ids = W.part_file(lambda f: [W.box_brep(f)])
    (base / "block.step").write_bytes(f.bytes())
    shutil.copy2(fixture_path(PARTS[1]), base / PARTS[1])

    def names(c, **args):
        return sorted(e["path"] for e in _ok(c.call("list_folder", root="jobs", **args))["data"]["entries"])

    plain = Connector(base)
    try:
        tools = {t["name"]: t for t in plain.rpc("tools/list")["result"]["tools"]}
        assert "formats" not in tools["list_folder"]["inputSchema"]["properties"]
        assert names(plain) == [PARTS[1]]
        assert _error(plain.call("document_info", root="jobs", path="block.stl"))["code"] == "path_refused"
        assert "STEP" not in plain.rpc("initialize", {})["result"]["instructions"]
    finally:
        plain.close()

    c = Connector(base, formats="solidworks,stl,step")
    try:
        tools = {t["name"]: t for t in c.rpc("tools/list")["result"]["tools"]}
        assert set(tools) == CORE_TOOLS
        asked = tools["list_folder"]["inputSchema"]["properties"]["formats"]
        assert asked["type"] == "string" and "step" in asked["description"]
        assert "step, stl" in c.rpc("initialize", {})["result"]["instructions"]

        assert names(c) == sorted([PARTS[1], "block.step", "block.stl"])
        assert names(c, formats="stl") == ["block.stl"] and names(c, formats="solidworks") == [PARTS[1]]
        assert _error(c.call("list_folder", root="jobs", formats="iges"))["detail"]["parameter"] == "formats"

        mesh = _ok(c.call("document_info", root="jobs", path="block.stl"))
        assert mesh["kind"] == "model_summary" and mesh["data"]["format"] == "stl"
        assert mesh["data"]["measures"]["volume_mm3"] == pytest.approx(6000.0, rel=1e-6)
        step = _ok(c.call("document_info", root="jobs", path="block.step"))
        assert step["kind"] == "model_summary" and step["data"]["format"] == "step"
        assert _error(c.call("components", root="jobs", path="block.step"))["code"] == "not_implemented"

        shown = c.call("preview", root="jobs", path="block.stl")  # rendered: an STL stores no picture
        assert shown["isError"] is False and base64.b64decode(shown["content"][1]["data"]).startswith(PNG)
    finally:
        c.close()


def test_the_command_passes_formats_on_and_refuses_an_unknown_one(capsys, tmp_path, monkeypatch):
    got = {}

    def serve(roots, **kwargs):
        got.update(kwargs)
        return 0

    monkeypatch.setattr(mcp, "serve_stdio", serve)
    assert cli.main(["mcp", "--root", f"jobs={tmp_path}", "--formats", "stl,step"]) == 0
    assert got["formats"] == "stl,step"
    got.clear()
    assert cli.main(["mcp", "--root", f"jobs={tmp_path}"]) == 0
    assert got["formats"] == "solidworks"
    got.clear()
    assert cli.main(["mcp", "--root", f"jobs={tmp_path}", "--formats", "dwg"]) == 2
    out, err = capsys.readouterr()
    assert got == {} and out == "" and "formats takes all or ids" in err


def test_a_256_colour_bitmap_preview_is_sent_as_a_png(conn):
    """SOLIDWORKS stores some previews as 8-bit bitmaps with a colour table; the preview
    tool converts them as it does 24- and 32-bit ones."""
    import struct
    from types import SimpleNamespace

    width, rows = 4, 2
    table = bytes((0, 0, 255, 0, 0, 255, 0, 0))  # entry 0 red, entry 1 green (stored B, G, R, 0)
    pixels = bytes((0, 1, 0, 1, 1, 0, 1, 0))
    offset = 54 + len(table)
    bmp = b"BM" + struct.pack("<IHHI", offset + len(pixels), 0, 0, offset)
    bmp += struct.pack("<IiiHHIIiiII", 40, width, rows, 1, 8, 0, len(pixels), 0, 0, 2, 0) + table + pixels
    result = conn.connector._picture(SimpleNamespace(body=bmp, source={"root": "jobs", "path": PARTS[1]}))
    assert result["isError"] is False
    meta = result["structuredContent"]
    assert meta["converted_from_bitmap"] is True and (meta["width"], meta["height"]) == (4, 2)
    assert base64.b64decode(result["content"][1]["data"]).startswith(PNG)


def test_the_command_checks_its_roots_before_it_serves(capsys, tmp_path):
    assert cli.main(["mcp"]) == 2
    assert mcp.main(["--root", f"jobs={tmp_path / 'gone'}", "--json"]) == 1
    out, err = capsys.readouterr()
    assert out == "" and "needs at least one --root" in err and "not found" in err  # stdout is the protocol's


def test_a_real_pipe_from_initialize_to_a_clean_exit(tmp_path):
    shutil.copy2(fixture_path(PARTS[1]), tmp_path / PARTS[1])
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    log = open(tmp_path / "stderr.txt", "wb")  # a file: a pipe nobody reads could fill
    proc = subprocess.Popen(
        [sys.executable, "-m", "solidseas", "mcp", "--root", f"jobs={tmp_path}", "--workers", "1"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=log,
        env=env,
    )
    try:

        def ask(rid, method, params=None):
            message = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}
            proc.stdin.write(json.dumps(message).encode() + b"\n")
            proc.stdin.flush()
            reply = json.loads(proc.stdout.readline())
            assert reply["id"] == rid
            return reply["result"]

        # a 2026-07-28 client first, with no handshake; then an older one, on the same pipe
        assert ask("probe", "server/discover", {"_meta": MODERN})["supportedVersions"][0] == "2026-07-28"
        modern = ask("now", "tools/call", {"name": "roots", "arguments": {}, "_meta": MODERN})
        assert modern["resultType"] == "complete" and _ok(modern)["data"]["roots"][0]["id"] == "jobs"
        assert ask(1, "initialize", {"protocolVersion": "2025-06-18"})["protocolVersion"] == "2025-06-18"
        proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        assert {t["name"] for t in ask(2, "tools/list")["tools"]} == CORE_TOOLS
        result = ask(
            3, "tools/call", {"name": "document_info", "arguments": {"root": "jobs", "path": PARTS[1]}}
        )
        env = _ok(result)
        assert env["kind"] == "document_summary" and env["source"] == {"root": "jobs", "path": PARTS[1]}
        assert str(tmp_path) not in json.dumps(result)
        proc.stdin.close()
        assert proc.wait(within(30)) == 0
        assert proc.stdout.read() == b""
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        log.close()
    text = (tmp_path / "stderr.txt").read_text(encoding="utf-8", errors="replace")
    assert "mcp stopped" in text and "Traceback" not in text


# Imported by every Python process started with the folder on its path: the first one (the
# server) notes its process id, and every process it starts (the workers, and any process
# they start) writes to descriptor 1 at once, as a native library or a child program would.
NOISY_SITE = """\
import os
first = os.environ.get("SOLIDSEAS_TEST_FIRST_PID")
if first is None:
    os.environ["SOLIDSEAS_TEST_FIRST_PID"] = str(os.getpid())
elif first != str(os.getpid()):
    os.write(1, b"noise from a child process\\n")
"""


CLAIMING = """\
import os, subprocess, sys
from solidseas.mcpwire import claim_stdout
writer = claim_stdout()
print("printed by the server itself")
os.write(1, b"written to descriptor 1\\n")
subprocess.run([sys.executable, "-c", "print('printed by a child program')"], check=True)
writer.write(b'{"jsonrpc":"2.0","id":1,"result":{}}\\n')
writer.flush()
"""


def test_claiming_stdout_leaves_the_protocol_alone_on_it():
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    done = subprocess.run([sys.executable, "-c", CLAIMING], capture_output=True, env=env, timeout=within(60))
    assert done.returncode == 0, done.stderr
    assert done.stdout == b'{"jsonrpc":"2.0","id":1,"result":{}}\n'
    for said in (b"printed by the server itself", b"written to descriptor 1", b"printed by a child program"):
        assert said in done.stderr


def test_what_a_worker_prints_never_reaches_the_protocol_stream(tmp_path):
    """Descriptor 1 is pointed at standard error before the workers start, so a worker (or
    a native library in one) that prints lands in the log, never among the protocol's
    lines; the server writes those to a private copy of the pipe."""
    site = tmp_path / "site"
    site.mkdir()
    (site / "sitecustomize.py").write_text(NOISY_SITE, encoding="utf-8")
    (tmp_path / "jobs").mkdir()
    shutil.copy2(fixture_path(PARTS[1]), tmp_path / "jobs" / PARTS[1])
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(site), str(SRC)])}
    env.pop("SOLIDSEAS_TEST_FIRST_PID", None)
    log = open(tmp_path / "stderr.txt", "wb")
    proc = subprocess.Popen(
        [sys.executable, "-m", "solidseas", "mcp", "--root", f"jobs={tmp_path / 'jobs'}", "--workers", "1"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=log,
        env=env,
    )
    try:
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                "name": "document_info", "arguments": {"root": "jobs", "path": PARTS[1]}}},
        ]  # fmt: skip
        replies = []
        for message in messages:
            proc.stdin.write(json.dumps(message).encode() + b"\n")
            proc.stdin.flush()
            replies.append(proc.stdout.readline())
        proc.stdin.close()
        assert proc.wait(within(30)) == 0
        rest = proc.stdout.read()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        log.close()
    first, second = (json.loads(line) for line in replies)  # each a protocol line, nothing else
    assert first["id"] == 1 and second["id"] == 2 and _ok(second["result"])["kind"] == "document_summary"
    assert rest == b""
    assert b"noise from a child process" in (tmp_path / "stderr.txt").read_bytes()
