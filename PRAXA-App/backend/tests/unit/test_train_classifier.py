"""The arithmetic behind the classifier report.

The report says whether the network beats the keyword rule, and the app is
switched on or off by that sentence - so the scoring, the split and the
spot-check reading are pinned down here.
"""

from __future__ import annotations

import numpy as np
import pytest

from career_copilot.jobs.network import CLASSES, NONE
from scripts.train_classifier import combined, corrections, pick_threshold, score, stratified_split

PACKS = ("devops", "embedded")


def test_scores_count_what_matters_for_a_job_list():
    truth = ["devops", "devops", "embedded", NONE]
    predicted = ["devops", NONE, "devops", NONE]
    s = score(truth, predicted, PACKS)

    assert s.found == 1 / 3  # one of three pack postings got its right pack
    assert s.precise == 1 / 2  # of two given a pack, one was right
    assert s.accuracy == 2 / 4
    assert s.per_class == {"devops": 2 * 1 / (2 * 1 + 1 + 1), "embedded": 0.0}


def test_a_pack_absent_from_the_test_set_is_not_averaged_in():
    s = score(["devops", NONE], ["devops", NONE], ("devops", "embedded"))
    assert s.per_class == {"devops": 1.0}
    assert s.macro_f1 == 1.0


def test_the_split_holds_back_every_label_and_never_overlaps():
    labels = ["devops"] * 8 + ["embedded"] * 4 + ["qa_test"]
    kept, held = stratified_split(labels, 0.25, seed=1)

    assert set(kept).isdisjoint(held)
    assert sorted(kept + held) == list(range(len(labels)))
    held_labels = [labels[i] for i in held]
    assert held_labels.count("devops") == 2 and held_labels.count("embedded") == 1
    assert "qa_test" not in held_labels  # a single example is learned, not tested


def test_the_spot_check_reads_agreements_and_corrections(tmp_path):
    path = tmp_path / "spotcheck.csv"
    path.write_text(
        "id,title,start of posting,ai_label,your_label\n"
        "p1,a,b,devops,ok\n"
        "p2,a,b,devops,DevOps\n"
        "p3,a,b,devops,embedded\n"
        "p4,a,b,devops,\n",
        encoding="utf-8-sig",
    )
    fixed, checked, agreed = corrections(path)
    assert (checked, agreed) == (3, 2)
    assert fixed == {"p3": "embedded"}


def test_an_empty_cell_is_not_checked_rather_than_agreed(tmp_path):
    # The first version counted a blank file as "a person agreed on 40 of 40".
    path = tmp_path / "spotcheck.csv"
    path.write_text(
        "id,title,start of posting,ai_label,your_label\np1,a,b,devops,\np2,a,b,none,\n",
        encoding="utf-8-sig",
    )
    assert corrections(path) == ({}, 0, 0)


def test_the_spot_check_reads_excel_on_a_german_windows(tmp_path):
    # Plain "CSV" in German Excel: semicolons, and the old Windows encoding.
    path = tmp_path / "spotcheck.csv"
    path.write_bytes(
        "id;title;start of posting;ai_label;your_label\r\n"
        "p1;Entwickler;Für Prüfstände;embedded;OK\r\n"
        "p2;Tester;Qualität;none;qa_test\r\n".encode("cp1252")
    )
    fixed, checked, agreed = corrections(path)
    assert (checked, agreed) == (2, 1)
    assert fixed == {"p2": "qa_test"}


def test_a_spot_check_without_your_column_stops_instead_of_agreeing(tmp_path):
    path = tmp_path / "spotcheck.csv"
    path.write_text("id\ttitle\tai_label\tyour_label\np1\ta\tnone\tdevops\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="your_label"):
        corrections(path)


def test_the_evaluation_decides_exactly_as_the_app_does():
    classes = ("devops", "embedded", NONE)
    probabilities = np.asarray(
        [[0.9, 0.05, 0.05], [0.4, 0.35, 0.25], [0.05, 0.05, 0.9]], dtype=np.float32
    )
    rules = ["embedded", "embedded", "devops"]

    assert combined(rules, probabilities, classes, threshold=0.8) == ["devops", "embedded", NONE]


def test_on_a_tie_the_higher_threshold_wins_so_the_rule_keeps_deciding():
    classes = ("devops", NONE)
    probabilities = np.asarray([[0.99, 0.01], [0.01, 0.99]], dtype=np.float32)
    # Every threshold gives the same answers here; the highest tried is kept.
    assert pick_threshold(["devops", NONE], probabilities, ["devops", NONE], classes) == 0.95


def test_the_network_learns_every_pack_but_general_and_none():
    assert "general" not in CLASSES
    assert CLASSES[-1] == NONE
    assert len(CLASSES) == 8
