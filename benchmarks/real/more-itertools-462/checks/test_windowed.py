"""Independent checks for more-itertools issue 462."""

from more_itertools import windowed


def test_empty_iterator():
    assert list(windowed(iter(()), 3, fillvalue="missing")) == []


def test_single_none():
    windows = windowed(iter([None]), 3, fillvalue="missing")
    assert list(windows) == [(None, "missing", "missing")]


def test_overlapping_windows():
    assert list(windowed("red", 2)) == [("r", "e"), ("e", "d")]
