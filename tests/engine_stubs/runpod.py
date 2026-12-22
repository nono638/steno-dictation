"""RunPod's Serverless SDK as engines/runpod/handler.py uses it: runs the handler on the jobs in
``STUB_JOBS`` and writes what the SDK would report for each (2.5.0, ``rp_job.run_job``: the
reply's ``error`` and ``refresh_worker`` are taken out of it) to ``STUB_DONE``."""

import json
import os


class serverless:  # noqa: N801
    @staticmethod
    def start(config: dict) -> None:
        done = []
        with open(os.environ["STUB_JOBS"], encoding="utf-8") as f:
            jobs = json.load(f)
        for job in jobs:
            out = json.loads(json.dumps(config["handler"](job), allow_nan=False))
            error, refresh = out.pop("error", None), out.pop("refresh_worker", None)
            result = {"output": out}
            if error:
                result["error"] = error
            if refresh:
                result["stopPod"] = True
            done.append(result)
        with open(os.environ["STUB_DONE"], "w", encoding="utf-8") as f:
            json.dump(done, f)
