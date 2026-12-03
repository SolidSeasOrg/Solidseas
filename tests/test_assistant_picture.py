"""The picture of a part the assistant shows the AI (``solidseas_app.assistant.picture``)
is drawn in a worker process with the viewer's caps, never in the window's or the chat
server's own process (security review, finding 47). The damaged parts here are made by
the tests themselves."""

import os

import pytest

from solidseas.errors import SolidSeasError
from support import fixture_path


@pytest.fixture
def picture():
    from solidseas_app.assistant import picture

    yield picture
    picture.close_workers()


def test_the_picture_is_drawn_in_a_worker_with_the_viewer_s_caps(picture, monkeypatch):
    from solidseas import export, formats
    from solidseas_app.assistant import picturejob
    from solidseas_app.viewer import modelpool

    def refused(*args, **kwargs):
        raise AssertionError("the part was read in this process")

    monkeypatch.setattr(formats, "open_any", refused)
    monkeypatch.setattr(export, "print_model", refused)
    monkeypatch.setattr(picturejob, "draw", refused)
    image = picture.saved_picture(str(fixture_path("o02_boxA.SLDPRT")), side=200)
    assert image.png.startswith(b"\x89PNG") and image.caption == picture.CAPTION
    assert max(image.width, image.height) == 200 and min(image.width, image.height) > 0
    pool = picture._pool()
    caps = (pool.workers, pool.memory_mb, pool.timeout_s, pool.helpers)
    assert caps == (1, modelpool.MEMORY_MB, modelpool.TIMEOUT_S, 0)
    pids = pool.worker_pids()
    assert pids and os.getpid() not in pids


def test_a_part_that_cannot_be_read_is_an_error_and_the_next_one_is_drawn(picture, tmp_path):
    whole = fixture_path("o02_boxA.SLDPRT").read_bytes()
    damaged = {
        "noise.SLDPRT": os.urandom(4096),
        "cut short.SLDPRT": whole[: len(whole) // 3],
        "empty.SLDPRT": b"",
    }
    for name, data in damaged.items():
        (tmp_path / name).write_bytes(data)
        with pytest.raises(SolidSeasError):
            picture.drawn(str(tmp_path / name), "a damaged part")
    with pytest.raises(SolidSeasError):
        picture.drawn(str(tmp_path / "gone.SLDPRT"), "a part that is not there")
    for side in (0, 5000):
        with pytest.raises(SolidSeasError):
            picture.drawn(str(fixture_path("o02_boxA.SLDPRT")), "too small or too large", side=side)
    assert picture.drawn(str(fixture_path("o02_boxA.SLDPRT")), "the part").png.startswith(b"\x89PNG")


def test_closing_ends_the_worker_and_the_next_picture_starts_another(picture):
    path = str(fixture_path("o02_boxA.SLDPRT"))
    picture.drawn(path, "the part", side=64)
    first = picture._pool()
    picture.close_workers()
    assert not first.running
    picture.drawn(path, "the part", side=64)
    assert picture._pool() is not first and picture._pool().running
