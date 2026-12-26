"""docs/phases/M9b.md §9b.12: a live kernel whose env no longer matches requirements.txt is flagged."""

from __future__ import annotations

from paperpath.runners import envs
from paperpath.services import kernels


def _home(tmp_path, reqs: str):
    folder = tmp_path / "experiments" / "exp-aaaaaaaaaaaa"
    folder.mkdir(parents=True)
    (folder / "requirements.txt").write_text(reqs)
    return tmp_path, "exp-aaaaaaaaaaaa", folder


def test_reqs_changed_only_for_a_live_session_with_a_different_env(tmp_path):
    home, eid, folder = _home(tmp_path, "numpy\n")
    h = envs.env_hash(kernels.session_reqs(home, eid))
    live = {"status": "idle", "env_hash": h}
    assert kernels.reqs_changed(home, eid, live) is False
    (folder / "requirements.txt").write_text("numpy\nopencv-python\n")
    assert kernels.reqs_changed(home, eid, live) is True
    assert (
        kernels.reqs_changed(home, eid, {**live, "status": "ended"}) is False
    )  # a stopped kernel: no notice
    assert kernels.reqs_changed(home, eid, None) is False
    # a comment or blank line isn't a change in what's installed
    (folder / "requirements.txt").write_text("# data\nnumpy\n\n")
    assert kernels.reqs_changed(home, eid, live) is False
