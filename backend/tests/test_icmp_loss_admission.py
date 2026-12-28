from dozor.icmp_window import IcmpWindow, LossWindow


def test_uncertain_probes_are_admitted_in_original_order():
    window = LossWindow()
    window = window.advance("hold", (None, 3.0), 2)
    assert window.ratio is None
    window = window.advance("admit", (None,), 2)
    assert window.samples == (3.0, None)
    assert window.ratio == 0.5


def test_secondary_probes_and_earlier_window_are_discarded():
    window = LossWindow().advance("admit", (3.0,), 20)
    window = window.advance("hold", (None,), 20)
    window = window.advance("discard", (None,), 20)
    assert window.ratio is None
    assert window.advance("admit", (2.0,), 20).ratio == 0


def test_primary_failure_keeps_display_loss_until_confirmed_recovery():
    raw = IcmpWindow().append(10, 20).append(None, 20).append(30, 20)
    window = LossWindow().advance("down", (None,), 20)
    assert window.advance("discard", (30.0,), 20).ratio == 1
    window = window.advance("up", (30.0,), 20)
    assert window.ratio == 0
    assert window.samples == ()
    window = window.advance("admit", (20.0,), 20)
    assert window.samples == (20.0,)
    assert raw.mean_rtt_ms == 20
    assert raw.loss_ratio == 1 / 3
