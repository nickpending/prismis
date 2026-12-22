"""Unit tests for the embedding link: its observability record and its device.

Invariants protected:
  - A successful embedding emits embedding.generate with a success status, the model
    name, the real vector dimension and a duration
  - A failure emits a distinguishable error event and still re-raises, so callers keep
    the behavior they have today
  - The Embedder carries no piece method
  - The model runs on the CPU, whatever accelerator the library would pick
  - Threads that each load an Embedder at once all finish

Success criteria covered:
  SC-5 (the dark links emit records)
  embedder-cpu C1 (concurrent loads finish), C2 (vectors are computed on the CPU)

Real collaborators throughout: the real sentence-transformers model for the success
path (huggingface_hub resolves its cache at import, before the env seal, so this uses
the machine/CI cache and at most asks huggingface.co whether it is current), and a
real invalid local model path for the failure path, which raises before any lookup is
attempted.
"""

import os
import subprocess
import sys
import uuid

import huggingface_hub.constants
import pytest
import torch
from sentence_transformers.util import get_device_name

from prismis_daemon.embeddings import Embedder
from prismis_daemon.observability import get_logger, set_run_id
from prismis_daemon.verify_chain import read_run_events

# Eight threads, each with its own Embedder, released together. They are not daemon
# threads, so the interpreter exits only once every one of them has returned.
_CONCURRENT_EMBEDDERS = """
import threading
from prismis_daemon.embeddings import Embedder

start = threading.Barrier(8)
sizes = []

def embed(i):
    start.wait()
    sizes.append(len(Embedder().generate_embedding(f"probe text {i}")))

threads = [threading.Thread(target=embed, args=(i,)) for i in range(8)]
for t in threads:
    t.start()
for t in threads:
    t.join()
print(sizes)
"""


def _events_for(run_id: str) -> list[dict]:
    """This run's events only.

    The JSONL is shared by every test in the process, so selection is by a run id
    generated here — a value that cannot appear in any line written before this test.
    """
    return read_run_events(get_logger().base_dir, run_id)


def test_successful_embedding_emits_success_event() -> None:
    """
    SC-5: a generated embedding leaves a record carrying outcome, model and dimension.
    BREAKS: the embed link is dark — the chain (and the unattended daemon) cannot tell
    an embedding that ran from one that never happened.
    """
    run_id = str(uuid.uuid4())
    set_run_id(run_id)

    vector = Embedder().generate_embedding("a short piece of text", title="A title")

    events = [e for e in _events_for(run_id) if e["event"] == "embedding.generate"]
    assert len(events) == 1, f"expected exactly one embedding event, got {events}"
    event = events[0]
    assert event["status"] == "success"
    assert event["model"] == "all-MiniLM-L6-v2"
    assert event["dimension"] == len(vector)
    assert isinstance(event["duration_ms"], int)


def test_failed_embedding_emits_error_event_and_re_raises() -> None:
    """
    SC-5: a failure is a distinguishable event, not silence — and the exception still
    reaches the caller, because every orchestrator call site relies on catching it.

    The model name is a path that cannot resolve locally, so sentence-transformers
    raises for real without any lookup.

    BREAKS: an embedding failure is indistinguishable from an embedding that never ran,
    or the re-raise is dropped and the orchestrator silently believes it succeeded.
    """
    run_id = str(uuid.uuid4())
    set_run_id(run_id)

    with pytest.raises(FileNotFoundError):
        Embedder(model_name="not/a/real/model").generate_embedding("text")

    events = [e for e in _events_for(run_id) if e["event"] == "embedding.generate"]
    assert len(events) == 1
    event = events[0]
    assert event["status"] == "error"
    assert event["model"] == "not/a/real/model"
    assert "not/a/real/model" in event["error"]
    assert isinstance(event["duration_ms"], int)


def test_the_embedder_has_no_piece_methods() -> None:
    """
    INVARIANT: an Embedder has neither cut_pieces nor embed_pieces
    BREAKS: the dropped chunk-vector path is still callable, so a caller can go on
    writing pieces no table holds and no search reads.
    """
    embedder = Embedder()

    assert not hasattr(embedder, "cut_pieces")
    assert not hasattr(embedder, "embed_pieces")


def test_the_model_and_its_computation_are_on_the_cpu() -> None:
    """
    C2: the model's weights and the tensors it computes a vector from are on the CPU.
    BREAKS: the library picks MPS on Apple silicon, which returns wrong vectors on
    virtualized Macs.
    """
    if get_device_name() == "cpu":
        pytest.skip("the library picks the CPU itself here, so nothing is overridden")
    embedder = Embedder()
    computed_on: set[str] = set()

    def record(_module: torch.nn.Module, _args: object, output: object) -> None:
        if isinstance(output, torch.Tensor):
            computed_on.add(output.device.type)

    for module in embedder.model.modules():
        module.register_forward_hook(record)
    embedder.generate_embedding("a short piece of text")

    assert {p.device.type for p in embedder.model.parameters()} == {"cpu"}
    assert computed_on == {"cpu"}


def test_threads_that_each_load_an_embedder_at_once_all_finish() -> None:
    """
    C1: in one fresh process, every thread gets its 384-float vector and the process
    exits normally. A subprocess, because the failure is a segfault or a stuck thread.
    BREAKS: two API searches at once crash or hang the daemon on Apple silicon.
    """
    # Loaded here so the child finds the model in the cache; the child is told where that
    # is, because isolated_xdg_env has moved the default since huggingface_hub read it.
    _ = Embedder().model
    env = {
        **os.environ,
        "HF_HUB_CACHE": huggingface_hub.constants.HF_HUB_CACHE,
        "HF_HUB_OFFLINE": "1",
    }
    try:
        result = subprocess.run(
            [sys.executable, "-c", _CONCURRENT_EMBEDDERS],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
    except subprocess.TimeoutExpired:
        pytest.fail("a thread was still stuck after 120 seconds")

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str([384] * 8)
