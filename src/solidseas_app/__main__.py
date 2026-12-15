"""``python -m solidseas_app [FOLDER]``: the SolidSeas Viewer preview.

Absolute imports only: PyInstaller runs this file as a script, outside its package.
``freeze_support`` comes first: in the executable, the 3D view's mesh process
(:mod:`solidseas_app.viewer.meshproc`) is this program started again, and it
must turn into that process before anything else runs. So is the assistant's
script runner (``--assistant-child``, :mod:`solidseas_app.assistant.child`), which
turns into it before the viewer is imported.

``--assistant`` opens the modeling assistant's window on its own
(:func:`solidseas_app.assistant.window.main`), so the executable can open it without
the viewer: ``SolidSeasViewer.exe --assistant``.

``--mcp`` makes it an MCP server for Claude Desktop, Claude Code or another client that
starts it, on standard input and output (:mod:`solidseas_app.assistant.mcp_server`):
``SolidSeasViewer.exe --mcp``, with ``--send-names`` to let the chat read typed names.

``--cli`` runs the ``solidseas`` command line with the rest of the arguments and exits with
its code (:func:`solidseas.cli.main`): ``SolidSeasViewer.exe --cli serve ...`` is how the
viewer's Connector starts the local API, and ``SolidSeasViewer.exe --cli mcp --root ...``
is what an MCP client starts to read a folder. The worker processes of both are this
program started again, which ``freeze_support`` turns into them first. The windowed
executable has no console, but a program that starts it with pipes (an MCP client, the
viewer) gives it working standard input, output and error, as for ``--mcp``; with none,
the command line writes to nothing rather than failing.

``--set-policy`` writes the machine policy, run as administrator, and exits
(:mod:`solidseas_app.setpolicy`). It imports no Qt, so nothing that reads a part file
runs elevated.

SolidSeas Viewer Lite (:mod:`solidseas.edition`) refuses every internet socket in each of
its processes before anything else runs, the processes ``freeze_support`` turns into
included, and answers ``--assistant``, ``--assistant-child``, ``--mcp``, ``--cli`` and
``--set-policy`` with a line saying they are not in this edition and exit code 2: the code
they would run is not in the program.
"""

import multiprocessing
import sys

ASSISTANT_FLAG = "--assistant"
CLI_FLAG = "--cli"
CHILD_FLAG = "--assistant-child"
MCP_FLAG = "--mcp"
SET_POLICY_FLAG = "--set-policy"
NOT_IN_LITE = (ASSISTANT_FLAG, CLI_FLAG, CHILD_FLAG, MCP_FLAG, SET_POLICY_FLAG)


def main(argv: list[str]) -> int:
    """Run what ``argv`` asks for: the assistant's script runner, the machine policy's
    writer, the command line, the MCP server, the assistant's window or the viewer."""
    from solidseas import edition

    if edition.LITE and argv[1:2] and argv[1] in NOT_IN_LITE:
        print(f"{argv[1]} is not in {edition.PRODUCT_LITE}.", file=sys.stderr)
        return 2
    if argv[1:2] == [CHILD_FLAG]:
        from solidseas_app.assistant.child import main as child_main

        child_main()  # ends the process
        return 0
    if argv[1:2] == [SET_POLICY_FLAG]:
        from solidseas_app.setpolicy import main as set_policy_main

        return set_policy_main(argv[2:])
    if argv[1:2] == [CLI_FLAG]:
        from solidseas.cli import main as cli_main

        return cli_main(argv[2:])
    if argv[1:2] == [MCP_FLAG]:
        from solidseas_app.assistant.mcp_server import main as mcp_main

        return mcp_main(argv[2:])
    if argv[1:2] == [ASSISTANT_FLAG]:
        from solidseas_app.assistant.window import main as assistant_main

        return assistant_main(argv[:1] + argv[2:])
    from solidseas_app.viewer.app import main as viewer_main

    return viewer_main()


def guard() -> None:
    """In SolidSeas Viewer Lite, refuse internet sockets in this process from now on."""
    from solidseas import edition

    if edition.LITE:
        edition.forbid_network()


if __name__ == "__main__":
    guard()
    multiprocessing.freeze_support()
    sys.exit(main(sys.argv))
