from app.locations import DEFAULT, LABELS, label, ordered


def test_label_keeps_the_ercot_code():
    assert label("HB_PAN") == "Panhandle (hub) · HB_PAN"


def test_unknown_code_passes_through():
    assert label("LZ_NEW") == "LZ_NEW"


def test_ordered_puts_known_first_and_keeps_new_ones():
    codes = ["LZ_NEW", "HB_PAN", "HB_HUBAVG"]
    assert ordered(codes) == ["HB_HUBAVG", "HB_PAN", "LZ_NEW"]


def test_default_is_labelled():
    assert DEFAULT in LABELS
