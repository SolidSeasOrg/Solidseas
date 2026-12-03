"""The worker job that draws the picture of a part the assistant shows the AI
(:func:`.picture.drawn`).

It runs in a :class:`solidseas.workers.WorkerPool` worker with the viewer's caps
(:mod:`solidseas_app.viewer.modelpool`: a spawned process below normal priority, a
memory cap of 2 GiB, a deadline of 60 s, and on Windows no other process it may
start), so a crafted or huge part costs that worker, never the window or the chat server
(security review, finding 47). What comes back is JSON and the PNG, never a
pickle. This module imports only the library, so the worker starts quickly; nothing
here imports Qt.
"""

from typing import Any

from solidseas.errors import InvalidArgumentError

JOB = "assistant_part_picture"
MIN_SIDE = 16  # pixels


def draw(params: dict[str, Any]) -> tuple[dict[str, Any], bytes]:
    """The part or model file at ``path`` rendered as a PNG at most ``side`` pixels a side
    (a SOLIDWORKS part through the meshes 3D Print makes, a model file from its own
    scene), white background, the home view: ``{"width", "height"}`` and the PNG."""
    from solidseas.ai.prompts import MAX_IMAGE_SIDE
    from solidseas.formats import open_any
    from solidseas.render import render_preview

    path, side = params.get("path"), params.get("side")
    if not isinstance(path, str) or not path or "\0" in path:
        raise InvalidArgumentError("path is the part file's path", detail={"parameter": "path"})
    if type(side) is not int or not MIN_SIDE <= side <= MAX_IMAGE_SIDE:
        raise InvalidArgumentError(
            f"side is {MIN_SIDE} to {MAX_IMAGE_SIDE} pixels", detail={"parameter": "side"}
        )
    doc = open_any(path)
    try:
        scene = doc if callable(getattr(doc, "scene", None)) else _scene_of(doc)
        rendered = render_preview(scene, width=side, height=side, background=(255, 255, 255))
    finally:
        close = getattr(doc, "close", None)
        if callable(close):
            close()
    return {"width": rendered.width, "height": rendered.height}, rendered.data


def _scene_of(doc):
    """A SOLIDWORKS part's or assembly's meshes as a scene the renderer draws."""
    from solidseas.export import print_model
    from solidseas.formats.base import SCENE_COUNTS, MeshObject, Scene, SceneItem

    model = print_model(doc)
    objects = tuple(
        MeshObject(name=o.name, positions=o.positions, triangles=o.triangles) for o in model.objects
    )
    items = tuple(SceneItem(object=i.object, instance=i.instance, placement=i.placement) for i in model.items)
    return Scene(objects, items, {k: None for k in SCENE_COUNTS})


__all__ = ["JOB", "MIN_SIDE", "draw"]
