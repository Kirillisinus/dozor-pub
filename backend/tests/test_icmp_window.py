import pytest

from dozor.icmp_window import IcmpWindow


def test_window_counts_each_completed_attempt():
    window = IcmpWindow().append(10, 20).append(None, 20).append(30, 20)

    assert window.mean_rtt_ms == 20
    assert window.loss_ratio == pytest.approx(1 / 3)

    for _ in range(20):
        window = window.append(None, 20)

    assert window.mean_rtt_ms is None
    assert window.loss_ratio == 1


def test_each_node_and_address_generation_starts_with_an_empty_window():
    first_node = IcmpWindow().append(None, 20)
    second_node = IcmpWindow().append(0, 20)
    assert first_node.loss_ratio == 1
    assert second_node.mean_rtt_ms == 0
    assert second_node.loss_ratio == 0

    for fresh_window in (IcmpWindow(), IcmpWindow()):
        assert fresh_window.mean_rtt_ms is None
        assert fresh_window.loss_ratio is None
        window = fresh_window.append(12, 20)
        assert window.mean_rtt_ms == 12
        assert window.loss_ratio == 0


def test_window_evicts_old_attempts_and_does_not_restore_them_after_growth():
    window = IcmpWindow().append(10, 3).append(None, 3).append(30, 3)
    evicted = window.append(50, 3)
    assert evicted.mean_rtt_ms == 40
    assert evicted.loss_ratio == pytest.approx(1 / 3)
    assert window.mean_rtt_ms == 20

    shrunk = evicted.append(None, 2)
    assert shrunk.mean_rtt_ms == 50
    assert shrunk.loss_ratio == 0.5

    grown = shrunk.append(10, 5)
    assert grown.mean_rtt_ms == 30
    assert grown.loss_ratio == pytest.approx(1 / 3)

    single = grown.append(12, 1)
    assert single.mean_rtt_ms == 12
    assert single.loss_ratio == 0
