"""The picture worker for real: two pictures through the app's own client. Needs the imagegen
engine and its model (Set up), so it's skipped without them. `pytest -m gpu`, about a minute."""

import pytest

pytestmark = pytest.mark.gpu


def test_the_worker_draws_pictures_the_video_can_use(tmp_path):
    from PIL import Image, ImageStat

    from steno_dictation import illustrate
    from steno_dictation.imagegen import ImageGenerator, availability

    ready, why = availability()
    if not ready:
        pytest.skip(why)
    prompts = [f"A quiet courthouse hallway in {t} light. {illustrate.STYLE}"
               for t in ("morning", "evening")]  # fmt: skip
    outs = [tmp_path / f"scene_{i}.png" for i in range(2)]
    images = ImageGenerator()
    try:
        assert images.prepare(prompts)["count"] == 2
        assert images.prepare(prompts)["count"] == 0  # kept, not encoded again
        for i, (prompt, out) in enumerate(zip(prompts, outs, strict=True)):
            images.generate([{"prompt": prompt, "out": str(out), "width": illustrate.WIDTH,
                              "height": illustrate.HEIGHT, "seed": i}])  # fmt: skip
    finally:
        images.unload()
    for out in outs:
        with Image.open(out) as im:
            assert im.size == (illustrate.WIDTH, illustrate.HEIGHT)
            assert max(ImageStat.Stat(im.convert("L")).stddev) > 5  # a picture, not a blank
