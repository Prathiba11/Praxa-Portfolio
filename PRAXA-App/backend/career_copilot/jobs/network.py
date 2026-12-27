"""The trained job classifier: a small neural network on a posting's meaning.

Capstone phase 6. Sorting a posting into one of the expert packs was a keyword
rule (`base.classify_by_rules`): count the pack's words, weight the title,
require a clear lead. It is predictable and it fails in one predictable way - a
posting that describes the work without using the expected words is left
unlabelled, and an unlabelled posting is hidden from the person it suits.

This is the alternative, kept deliberately small:

    posting text -> the embedding the search already uses (multilingual-e5)
                 -> one hidden layer of 64 units (ReLU)
                 -> 8 outputs: the seven packs and "none"
                 -> softmax: how sure it is

It was trained by `scripts/train_classifier.py` on real postings labelled by a
model and spot-checked by a person, and measured against the keyword rule on
postings it never saw (`docs/evaluation-classifier.md`). **The measurement
decides whether it is used**: the training script saves it switched off when
it does not clearly beat the rule, and then this module answers "not
available" and the rule decides alone.

The weights are four plain arrays in `classifier_net.npz`, and the forward
pass is two matrix products in NumPy - no PyTorch at run time, nothing to
unpickle, a few hundred kilobytes.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
import numpy.typing as npt

from career_copilot.core.config import get_settings
from career_copilot.core.errors import CopilotError
from career_copilot.core.logging import get_logger
from career_copilot.core.packs import PACKS
from career_copilot.core.types import Profile

__all__ = [
    "CLASSES",
    "NONE",
    "WEIGHTS",
    "Guess",
    "Network",
    "decide",
    "load",
    "predict",
    "text_for",
]

log = get_logger(__name__)

WEIGHTS = Path(__file__).with_name("classifier_net.npz")
#: The posting text the network reads: the title, then the start of the body.
#: e5 reads 512 tokens at most; the opening of a posting says what the job is.
_BODY_CHARS = 1500

Floats = npt.NDArray[np.float32]

#: The network's name for "no pack fits".
NONE = "none"

#: What the network chooses between: every expert pack but General, and "none".
#: The labelling script, the training script and the saved weights all use this.
CLASSES: tuple[str, ...] = (
    *(str(pack.profile) for pack in PACKS if pack.profile is not Profile.GENERAL),
    NONE,
)


@dataclass(frozen=True)
class Guess:
    """The network's answer: a pack key or "none", and whether it is sure."""

    label: str
    confidence: float
    confident: bool


@dataclass(frozen=True)
class Network:
    w1: Floats
    b1: Floats
    w2: Floats
    b2: Floats
    classes: tuple[str, ...]
    threshold: float
    embed_model: str
    enabled: bool

    def probabilities(self, vector: Floats) -> Floats:
        hidden = np.maximum(vector @ self.w1 + self.b1, 0.0)
        logits = hidden @ self.w2 + self.b2
        shifted = np.exp(logits - logits.max())
        result: Floats = (shifted / shifted.sum()).astype(np.float32)
        return result

    def guess(self, vector: Floats) -> Guess:
        probabilities = self.probabilities(vector)
        best = int(probabilities.argmax())
        confidence = float(probabilities[best])
        return Guess(self.classes[best], confidence, confidence >= self.threshold)


def decide(by_rules: str | None, guess: Guess | None) -> str | None:
    """Network first, rule as backup - the one place this policy is written.

    The app (`base.classify_profile`) and the evaluation
    (`scripts/train_classifier.py`) both call this, so what is measured is
    exactly what runs. Returns a pack key, or None for "no pack".
    """
    if guess is None or not guess.confident:
        return by_rules
    return None if guess.label == NONE else guess.label


def text_for(title: str, description: str) -> str:
    return f"{title.strip()}\n{description.strip()[:_BODY_CHARS]}"


@lru_cache(maxsize=1)
def load(path: Path = WEIGHTS) -> Network | None:
    """The saved network, or None when there is none to use.

    None when the file is missing (not trained yet), unreadable, saved switched
    off because it did not beat the rule, or trained on a different embedding
    model than this server uses - its numbers would mean nothing.
    """
    if not path.exists():
        return None
    try:
        with np.load(path, allow_pickle=False) as data:
            network = Network(
                w1=data["w1"].astype(np.float32),
                b1=data["b1"].astype(np.float32),
                w2=data["w2"].astype(np.float32),
                b2=data["b2"].astype(np.float32),
                classes=tuple(str(item) for item in data["classes"]),
                threshold=float(data["threshold"]),
                embed_model=str(data["embed_model"]),
                enabled=bool(data["enabled"]),
            )
    except (OSError, KeyError, ValueError) as exc:
        log.warning(
            "job classifier weights unreadable - using the keyword rule", extra={"error": str(exc)}
        )
        return None
    if not network.enabled:
        return None
    if network.embed_model != get_settings().embed_model:
        log.warning(
            "job classifier was trained on another embedding model - using the keyword rule",
            extra={"trained_on": network.embed_model},
        )
        return None
    return network


def predict(title: str, description: str) -> Guess | None:
    """The network's guess for one posting, or None to let the rule decide."""
    network = load()
    if network is None:
        return None
    # Imported here: the embedder brings in the transformer, and nothing that
    # only uses the keyword rule should pay for that.
    from career_copilot.rag.embeddings import get_embedder

    try:
        vector = np.asarray(
            get_embedder().embed_documents([text_for(title, description)])[0], dtype=np.float32
        )
    except (CopilotError, OSError, RuntimeError, ValueError) as exc:
        log.warning(
            "job classifier could not embed a posting - using the keyword rule",
            extra={"error": str(exc)},
        )
        return None
    return network.guess(vector)
