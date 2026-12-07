from frontdesk.triage.data import build, is_junk, read_complaints
from frontdesk.triage.labels import systems_for

TEXT = "my brakes grind loudly every time I stop at a light"


def row(odino, comp, text=TEXT, date="20220115", prod="V", cmpl_type="IVOQ"):
    f = [""] * 51
    f[1], f[3], f[4], f[5], f[11], f[16], f[19], f[20], f[45] = (
        odino, "HONDA", "CIVIC", "2018", comp, date, text, cmpl_type, prod)
    return "\t".join(f) + "\n"


def splits_for(*lines):
    splits, dropped = build(read_complaints(lines))
    return splits, dropped


def test_systems_merge_variants_and_ignore_unknown():
    assert systems_for({"SERVICE BRAKES, HYDRAULIC:FOUNDATION", "UNKNOWN OR OTHER"}) == {"brakes"}
    assert systems_for({"ENGINE", "ENGINE AND ENGINE COOLING:COOLING"}) == {"engine"}
    assert systems_for({"UNKNOWN OR OTHER", "EQUIPMENT"}) == set()


def test_rows_group_into_one_complaint_per_odino():
    splits, _ = splits_for(row("1", "SERVICE BRAKES"), row("1", "UNKNOWN OR OTHER"))
    assert [r["label"] for r in splits["train"]] == ["brakes"]


def test_split_by_year_received():
    splits, _ = splits_for(
        row("1", "STEERING", "the steering wheel shakes at highway speed", "20231231"),
        row("2", "STEERING", "steering pulls hard to the left after rain", "20240101"),
        row("3", "STEERING", "the wheel is stiff and hard to turn now", "20250601"),
    )
    assert [len(splits[s]) for s in ("train", "val", "test")] == [1, 1, 1]


def test_multi_system_goes_to_test_multi_only_in_test_years():
    splits, dropped = splits_for(
        row("1", "SERVICE BRAKES", date="20220101"), row("1", "STEERING", date="20220101"),
        row("2", "SERVICE BRAKES", "brakes and steering both failed on the highway", "20250101"),
        row("2", "STEERING", "brakes and steering both failed on the highway", "20250101"),
    )
    assert splits["train"] == []
    assert [r["label"] for r in splits["test_multi"]] == ["brakes|steering"]
    assert dropped["multi-system (train/val; not used)"] == 1


def test_drops_equipment_unknown_and_junk():
    splits, dropped = splits_for(
        row("1", "SERVICE BRAKES", prod="C"),
        row("2", "UNKNOWN OR OTHER"),
        row("3", "SERVICE BRAKES", "See attached document for complaint."),
    )
    assert all(not rows for rows in splits.values())
    assert sum(dropped.values()) == 3


def test_junk_rule_keeps_real_text():
    assert is_junk("See attached document for complaint.")
    assert is_junk("unknown")
    assert not is_junk("See attached photos. The brakes failed on the highway twice.")
    assert not is_junk("Unknown cause, but the car stalled on the highway")


def test_dedupe_within_and_across_splits():
    splits, dropped = splits_for(
        row("1", "SERVICE BRAKES", date="20220101"),
        row("2", "SERVICE BRAKES", date="20220102"),            # same text, same label → keep one
        row("3", "STEERING", "car pulls left and the wheel shakes", "20220101"),
        row("4", "SUSPENSION", "car pulls left and the wheel shakes", "20220101"),  # conflict → drop both
        row("5", "SERVICE BRAKES", date="20250101"),            # already in train → not in test
    )
    assert [r["odino"] for r in splits["train"]] == ["1"]
    assert splits["test"] == []
    assert dropped["duplicate text, conflicting labels"] == 2


def test_source_owner_online_vs_staff_hotline():
    splits, _ = splits_for(
        row("1", "STEERING", "the steering wheel shakes at highway speed", cmpl_type="IVOQ"),
        row("2", "STEERING", "The contact owns a 2018 Honda Civic. The contact stated the steering failed.",
            cmpl_type="EVOQ"),
    )
    assert {r["odino"]: r["source"] for r in splits["train"]} == {"1": "owner", "2": "staff"}
