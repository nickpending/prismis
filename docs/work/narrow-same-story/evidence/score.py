"""Ask every pair under every wording, on the daemon host, in the installed daemon's
Python with the provider key in the environment:

    python score.py < jobs.json > scores.jsonl

`jobs.json` is {"wordings": {name: question}, "pairs": {id: {"a": item, "b": item}}},
each item {title, source, lead} as the grouping pass builds it.
"""

import json
import sys
from concurrent.futures import ThreadPoolExecutor

from prismis_daemon import kind_classifier, story
from prismis_daemon.__main__ import _load_ambient_env
from prismis_daemon.config import Config

_load_ambient_env()
SERVICE = Config.from_file().llm_kind_service
JOB = json.load(sys.stdin)


def ask(task: tuple[str, str]) -> tuple[str, str, float | None, float | None, str]:
    """One ask, tried three times; the last field is the model, or the error."""
    wording, pair = task
    error = ""
    for _ in range(3):
        try:
            result = kind_classifier.submit_decision(
                JOB["pairs"][pair],
                service=SERVICE,
                questions={story.QUESTION_NAME: JOB["wordings"][wording]},
            )
            score = story._score(result.answers)
            return wording, pair, score, result.cost, result.model
        except Exception as e:
            error = str(e)
    return wording, pair, None, None, error


with ThreadPoolExecutor(8) as ex:
    for row in ex.map(ask, [(w, k) for w in JOB["wordings"] for k in JOB["pairs"]]):
        print(json.dumps(row))
