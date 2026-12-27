"""Train the job classifier network, and measure it against the keyword rule.

    python scripts/train_classifier.py

Step three (after `build_classifier_data.py` and your spot check). No model
calls, no cost: everything runs on this machine in a minute or two.

**What it trains.** Each posting becomes the embedding PRAXA's search already
computes (multilingual-e5, 768 numbers), and a small network learns to map it
to one of the seven packs or "none": one hidden layer of 64 units, trained in
PyTorch with class weights (some packs have fewer examples) and early stopping
on a validation split.

**How it is measured.** 25% of the postings are held back and never seen in
training. On them, three ways of deciding are compared:

    rule      the keyword rule alone - what PRAXA did until now
    network   the network alone, always picking its most likely label
    combined  what PRAXA will do: the network when it is sure, the rule when
              not (`jobs.network.decide`, the same function the app calls)

with the numbers that matter for a job list:

    macro-F1      per pack, how well it finds that pack's postings without
                  pulling in others, averaged so a small pack counts as much
                  as a big one
    found         postings that belong to a pack and were given the right one -
                  a posting left unlabelled is hidden from its reader
    precise       postings given a pack that were given the right one
    accuracy      exact answer, "none" included

**The measurement decides.** The network is saved switched on only if the
combined way beats the rule by at least two points of macro-F1. Otherwise it is
saved switched off, PRAXA keeps the rule, and the report says so.

Writes `career_copilot/jobs/classifier_net.npz` (commit it) and
`docs/evaluation-classifier.md`.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import random
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import numpy.typing as npt

from career_copilot.core.config import get_settings
from career_copilot.core.logging import configure_logging
from career_copilot.jobs.base import classify_by_rules
from career_copilot.jobs.network import CLASSES, NONE, WEIGHTS, Guess, decide, text_for

DATA = Path("data/eval/classifier")
LABELLED = DATA / "labelled.jsonl"
SPOTCHECK = DATA / "spotcheck.csv"
REPORT = Path("../docs/evaluation-classifier.md")
RESULTS = DATA / "results.json"

HIDDEN = 64
TEST_SHARE = 0.25
VALIDATION_SHARE = 0.2
#: The combined way must beat the rule by this much macro-F1 to be switched on.
MIN_GAIN = 0.02
SEED = 7

Floats = npt.NDArray[np.float32]


# ------------------------------------------------------------------ the data


@dataclass(frozen=True)
class Example:
    id: str
    title: str
    description: str
    tags: tuple[str, ...]
    label: str


#: What to type in `your_label` when the AI's label is right.
AGREE = frozenset({"ok", "yes", "y"})


def _read_spotcheck(path: Path) -> str:
    """The file's text, however Excel saved it.

    "CSV UTF-8" keeps the UTF-8 the script wrote; plain "CSV" on Windows
    saves in the old Windows encoding (cp1252), which UTF-8 cannot read.
    """
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252")


def corrections(path: Path) -> tuple[dict[str, str], int, int]:
    """Your spot-check answers: {id: right label}, rows checked, rows the AI got right.

    In `your_label`: `ok` (or the AI's own label) means the AI was right; any
    other label is the right answer; **empty means not checked yet** and is not
    counted. An empty cell cannot be read as "agreed" - the first version did
    that, and reported a 100% check nobody had made.
    Excel on a German Windows saves CSV with semicolons, so either separator
    is read. A file without a `your_label` column stops the run: reading it
    as "the AI was right everywhere" would hide your answers without a word.
    """
    if not path.exists():
        return {}, 0, 0
    text = _read_spotcheck(path)
    header = text.splitlines()[0] if text else ""
    delimiter = ";" if header.count(";") > header.count(",") else ","
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter)
    if "your_label" not in (reader.fieldnames or []) or "id" not in (reader.fieldnames or []):
        raise SystemExit(
            f"{path} has no 'id' and 'your_label' columns - was it saved in another format? "
            "In Excel: File > Save As > 'CSV UTF-8 (Comma delimited)'."
        )
    fixed: dict[str, str] = {}
    checked = agreed = 0
    for row in reader:
        yours = (row.get("your_label") or "").strip().lower()
        if not yours:
            continue
        checked += 1
        if yours in AGREE or yours == (row.get("ai_label") or "").strip().lower():
            agreed += 1
        else:
            fixed[row["id"]] = yours
    return fixed, checked, agreed


def load_examples(classes: tuple[str, ...]) -> tuple[list[Example], int, int, list[str]]:
    fixed, checked, agreed = corrections(SPOTCHECK)
    examples: list[Example] = []
    unknown: list[str] = []
    for line in LABELLED.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        label = fixed.get(row["id"], row["ai_label"])
        if label not in classes:
            unknown.append(f"{row['id']}: {label!r}")
            continue
        examples.append(
            Example(row["id"], row["title"], row["description"], tuple(row.get("tags", [])), label)
        )
    return examples, checked, agreed, unknown


def stratified_split(labels: list[str], share: float, seed: int) -> tuple[list[int], list[int]]:
    """Indices for (kept, held back), holding back `share` of every label.

    A label with a single example stays in the kept part - it cannot be both
    learned and tested.
    """
    rng = random.Random(seed)
    by_label: dict[str, list[int]] = {}
    for index, label in enumerate(labels):
        by_label.setdefault(label, []).append(index)
    kept: list[int] = []
    held: list[int] = []
    for indices in by_label.values():
        rng.shuffle(indices)
        count = round(len(indices) * share) if len(indices) > 1 else 0
        held += indices[:count]
        kept += indices[count:]
    return sorted(kept), sorted(held)


# ------------------------------------------------------------------ the scores


@dataclass(frozen=True)
class Scores:
    macro_f1: float
    found: float
    precise: float
    accuracy: float
    per_class: dict[str, float]


def score(truth: list[str], predicted: list[str], packs: tuple[str, ...]) -> Scores:
    """Compare predictions with the truth; "none" is the no-pack answer."""
    per_class: dict[str, float] = {}
    for pack in packs:
        tp = sum(1 for t, p in zip(truth, predicted, strict=True) if t == pack and p == pack)
        fp = sum(1 for t, p in zip(truth, predicted, strict=True) if t != pack and p == pack)
        fn = sum(1 for t, p in zip(truth, predicted, strict=True) if t == pack and p != pack)
        if tp + fn == 0:
            continue  # no such posting in this test set: nothing to find
        per_class[pack] = 2 * tp / (2 * tp + fp + fn) if tp else 0.0
    in_a_pack = [index for index, label in enumerate(truth) if label != NONE]
    given_a_pack = [index for index, label in enumerate(predicted) if label != NONE]
    found = (
        sum(1 for i in in_a_pack if predicted[i] == truth[i]) / len(in_a_pack) if in_a_pack else 0.0
    )
    precise = (
        sum(1 for i in given_a_pack if predicted[i] == truth[i]) / len(given_a_pack)
        if given_a_pack
        else 0.0
    )
    accuracy = (
        sum(1 for t, p in zip(truth, predicted, strict=True) if t == p) / len(truth)
        if truth
        else 0.0
    )
    macro = sum(per_class.values()) / len(per_class) if per_class else 0.0
    return Scores(macro, found, precise, accuracy, per_class)


def combined(
    rules: list[str], probabilities: Floats, classes: tuple[str, ...], threshold: float
) -> list[str]:
    """What PRAXA does, for each posting - through the app's own `decide`."""
    out: list[str] = []
    for rule, row in zip(rules, probabilities, strict=True):
        best = int(row.argmax())
        guess = Guess(classes[best], float(row[best]), float(row[best]) >= threshold)
        out.append(decide(None if rule == NONE else rule, guess) or NONE)
    return out


def pick_threshold(
    rules: list[str], probabilities: Floats, truth: list[str], classes: tuple[str, ...]
) -> float:
    """The confidence above which the network decides, chosen on validation data.

    The highest macro-F1 for the combined way; on a tie, the higher threshold -
    the more often the familiar rule keeps deciding.
    """
    packs = tuple(c for c in classes if c != NONE)
    best_threshold, best_f1 = 0.95, -1.0
    for step in range(30, 96, 5):
        threshold = step / 100
        f1 = score(truth, combined(rules, probabilities, classes, threshold), packs).macro_f1
        if f1 >= best_f1:
            best_threshold, best_f1 = threshold, f1
    return best_threshold


# ------------------------------------------------------------------ training


def _train(
    x: Floats, y: npt.NDArray[np.int64], classes: int, epochs: int, seed: int
) -> list[Floats]:
    import torch

    torch.manual_seed(seed)
    first = torch.nn.Linear(x.shape[1], HIDDEN)
    last = torch.nn.Linear(HIDDEN, classes)
    model = torch.nn.Sequential(first, torch.nn.ReLU(), torch.nn.Dropout(0.2), last)
    counts = np.bincount(y, minlength=classes).astype(np.float32)
    weights = torch.tensor(
        np.where(counts > 0, counts.sum() / (classes * np.maximum(counts, 1)), 0.0)
    )
    loss_fn = torch.nn.CrossEntropyLoss(weight=weights.float())
    optimiser = torch.optim.Adam(model.parameters(), lr=1e-3, weight_decay=1e-4)
    inputs, targets = torch.tensor(x), torch.tensor(y)
    model.train()
    for _ in range(epochs):
        optimiser.zero_grad()
        loss = loss_fn(model(inputs), targets)
        loss.backward()
        optimiser.step()
    return [
        first.weight.detach().numpy().T.astype(np.float32),
        first.bias.detach().numpy().astype(np.float32),
        last.weight.detach().numpy().T.astype(np.float32),
        last.bias.detach().numpy().astype(np.float32),
    ]


def _forward(params: list[Floats], x: Floats) -> Floats:
    w1, b1, w2, b2 = params
    logits = np.maximum(x @ w1 + b1, 0.0) @ w2 + b2
    shifted = np.exp(logits - logits.max(axis=1, keepdims=True))
    result: Floats = (shifted / shifted.sum(axis=1, keepdims=True)).astype(np.float32)
    return result


def _best_epochs(
    x: Floats, y: npt.NDArray[np.int64], x_val: Floats, y_val: npt.NDArray[np.int64], classes: int
) -> int:
    """How long to train: the epoch count with the best validation accuracy."""
    best, best_accuracy = 100, -1.0
    for epochs in (100, 200, 300, 400, 600):
        accuracy = float(
            (_forward(_train(x, y, classes, epochs, SEED), x_val).argmax(axis=1) == y_val).mean()
        )
        if accuracy > best_accuracy:
            best, best_accuracy = epochs, accuracy
    return best


# ------------------------------------------------------------------ the report


def report(
    results: dict[str, Scores],
    *,
    enabled: bool,
    threshold: float,
    n_train: int,
    n_test: int,
    checked: int,
    agreed: int,
    counts: dict[str, int],
    packs: tuple[str, ...],
) -> str:
    def pct(value: float) -> str:
        return f"{value:.0%}"

    lines = [
        "# Does a neural network sort postings better than the keyword rule?",
        "",
        "`scripts/train_classifier.py` - generated; edit the script, not this file.",
        "",
        f"{n_train + n_test} real postings from the public job boards, labelled by a model;",
        f"{n_train} trained the network, **{n_test} were held back** and are what is measured here.",
    ]
    if checked:
        lines.append(
            f"A person checked {checked} of the labels: the model agreed with them on "
            f"{agreed} ({agreed / checked:.0%}), and their answer was used where it differed."
        )
    else:
        lines.append(
            "**No person has checked the labels yet** - they are the model's alone, so these "
            "numbers measure agreement with GPT-4o mini, not with the truth."
        )
    lines += [
        "",
        "| way of deciding | macro-F1 | found | precise | accuracy |",
        "|---|---|---|---|---|",
    ]
    names = {
        "rule": "keyword rule (before)",
        "network": "network alone",
        "combined": "**network first, rule as backup**",
    }
    for key in ("rule", "network", "combined"):
        s = results[key]
        lines.append(
            f"| {names[key]} | {pct(s.macro_f1)} | {pct(s.found)} | {pct(s.precise)} | {pct(s.accuracy)} |"
        )
    gain = results["combined"].macro_f1 - results["rule"].macro_f1
    lines += ["", "## The decision", ""]
    if enabled:
        lines.append(
            f"The combined way beats the rule by {gain * 100:.0f} points of macro-F1 (at least "
            f"{MIN_GAIN * 100:.0f} needed), so **the network is switched on**. It decides when it is "
            f"at least {threshold:.0%} sure; otherwise the keyword rule does."
        )
    else:
        lines.append(
            f"The combined way changes macro-F1 by {gain * 100:+.0f} points - not the "
            f"{MIN_GAIN * 100:.0f} needed - so **the network is saved switched off** and PRAXA keeps "
            "the keyword rule. A result worth stating as it is."
        )
    lines += [
        "",
        "## Per pack (F1 on the held-back postings)",
        "",
        "| pack | examples | rule | combined |",
        "|---|---|---|---|",
    ]
    missing: list[str] = []
    for pack in packs:
        rule_f1 = results["rule"].per_class.get(pack)
        comb_f1 = results["combined"].per_class.get(pack)
        if rule_f1 is None and comb_f1 is None:
            missing.append(f"`{pack}`")
            continue
        lines.append(
            f"| `{pack}` | {counts.get(pack, 0)} | {pct(rule_f1 or 0.0)} | {pct(comb_f1 or 0.0)} |"
        )
    if missing:
        lines += [
            "",
            f"Not measured - no held-back postings: {', '.join(missing)}. The network has "
            "nothing to say about these; the keyword rule still handles them.",
        ]
    lines += [
        "",
        "## What the words mean",
        "",
        "- **found** - postings that belong to a pack and were given the right one. A posting",
        "  left unlabelled is hidden from the person whose track it is.",
        "- **precise** - postings given a pack that were given the right one.",
        "- **macro-F1** - per pack, finding its postings without pulling in others; averaged so",
        "  a small pack counts as much as a big one.",
        "",
        "## Limits",
        "",
        (
            "- The labels are a model's, checked by a person on a sample - not every one."
            if checked
            else "- The labels are a model's alone; nobody has checked them."
        ),
        f"- {n_test} test postings is a small sample: a few points either way is noise.",
        "- The postings are one week's worth from three boards; the mix of jobs changes.",
        "",
        "## Reproducing this",
        "",
        "```powershell",
        "Set-Location backend",
        "python scripts\\build_classifier_data.py    # add --email on Supabase; ~$0.06",
        "# check data\\eval\\classifier\\spotcheck.csv",
        "python scripts\\train_classifier.py",
        "```",
        "",
    ]
    return "\n".join(lines)


# ------------------------------------------------------------------ running


def main() -> int:
    argparse.ArgumentParser(description=__doc__.split("\n", 1)[0]).parse_args()
    configure_logging()
    settings = get_settings()

    if not LABELLED.exists():
        print(f"no labelled postings at {LABELLED} - run scripts/build_classifier_data.py first")
        return 1
    examples, checked, agreed, unknown = load_examples(CLASSES)
    if unknown:
        print("Ignored - not an allowed label: " + "; ".join(unknown))
    packs = tuple(c for c in CLASSES if c != NONE)
    labels = [example.label for example in examples]
    print(f"{len(examples)} postings. Labels: {dict(Counter(labels))}")
    if checked:
        print(f"Spot check: the AI agreed with you on {agreed} of {checked}.")
    else:
        print("Spot check: none filled in yet - the report will say the labels are unchecked.")

    from career_copilot.rag.embeddings import get_embedder

    print("Embedding the postings (the same model the search uses) ...")
    embedder = get_embedder()
    texts = [text_for(e.title, e.description + "\n" + " ".join(e.tags)) for e in examples]
    vectors = np.asarray(
        [
            v
            for start in range(0, len(texts), 32)
            for v in embedder.embed_documents(texts[start : start + 32])
        ],
        dtype=np.float32,
    )
    y_all = np.asarray([CLASSES.index(label) for label in labels], dtype=np.int64)
    rules_all = [str(classify_by_rules(e.title, e.description, e.tags) or NONE) for e in examples]

    train_idx, test_idx = stratified_split(labels, TEST_SHARE, SEED)
    fit_idx, val_idx = stratified_split([labels[i] for i in train_idx], VALIDATION_SHARE, SEED + 1)
    fit_idx = [train_idx[i] for i in fit_idx]
    val_idx = [train_idx[i] for i in val_idx]

    print("Training ...")
    epochs = _best_epochs(
        vectors[fit_idx], y_all[fit_idx], vectors[val_idx], y_all[val_idx], len(CLASSES)
    )
    val_params = _train(vectors[fit_idx], y_all[fit_idx], len(CLASSES), epochs, SEED)
    threshold = pick_threshold(
        [rules_all[i] for i in val_idx],
        _forward(val_params, vectors[val_idx]),
        [labels[i] for i in val_idx],
        CLASSES,
    )
    params = _train(vectors[train_idx], y_all[train_idx], len(CLASSES), epochs, SEED)

    probabilities = _forward(params, vectors[test_idx])
    truth = [labels[i] for i in test_idx]
    rules = [rules_all[i] for i in test_idx]
    results = {
        "rule": score(truth, rules, packs),
        "network": score(truth, [CLASSES[int(row.argmax())] for row in probabilities], packs),
        "combined": score(truth, combined(rules, probabilities, CLASSES, threshold), packs),
    }
    enabled = results["combined"].macro_f1 >= results["rule"].macro_f1 + MIN_GAIN

    w1, b1, w2, b2 = params
    np.savez(
        WEIGHTS,
        w1=w1,
        b1=b1,
        w2=w2,
        b2=b2,
        classes=np.asarray(CLASSES),
        threshold=np.float32(threshold),
        embed_model=np.asarray(settings.embed_model),
        enabled=np.asarray(enabled),
        trained_at=np.asarray(datetime.now(UTC).isoformat(timespec="seconds")),
    )
    counts = dict(Counter(truth))
    REPORT.write_text(
        report(
            results,
            enabled=enabled,
            threshold=threshold,
            n_train=len(train_idx),
            n_test=len(test_idx),
            checked=checked,
            agreed=agreed,
            counts=counts,
            packs=packs,
        ),
        encoding="utf-8",
    )
    RESULTS.write_text(
        json.dumps(
            {key: s.__dict__ for key, s in results.items()}
            | {"threshold": threshold, "enabled": enabled, "epochs": epochs},
            indent=1,
        ),
        encoding="utf-8",
    )
    for key, s in results.items():
        print(
            f"  {key:9} macro-F1 {s.macro_f1:.0%}  found {s.found:.0%}  precise {s.precise:.0%}  accuracy {s.accuracy:.0%}"
        )
    print(
        f"\nNetwork {'SWITCHED ON' if enabled else 'saved switched OFF - the rule stays'}. "
        f"Weights: {WEIGHTS}\nReport: {REPORT}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
