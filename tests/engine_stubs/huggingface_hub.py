"""Finding a model that's already in the image, as engines/runpod/handler.py does."""

import tempfile


def snapshot_download(repo_id: str, local_files_only: bool = False) -> str:
    assert local_files_only, "nothing may be downloaded once the worker runs"
    return tempfile.gettempdir()
