"""Unit tests for the C-13 pool internals: token bucket accounting."""

from compendium.pipeline.pool import TokenBucket
from fakes import FakeClock


def test_burst_of_capacity_plus_one_spaces_the_last_call():
    clock = FakeClock()
    rate, capacity = 1.0, 3
    bucket = TokenBucket(rate=rate, capacity=capacity, clock=clock)
    grants = [bucket.reserve() for _ in range(capacity + 1)]
    assert [wait for _, wait in grants[:capacity]] == [0.0] * capacity
    last_slot, last_wait = grants[-1]
    assert last_wait > 0
    interval = 1.0 / rate
    prev_slot = grants[capacity - 1][0]
    assert last_slot - prev_slot >= interval - 1e-9


def test_burst_wait_accumulates_across_rapid_reservations():
    clock = FakeClock()
    bucket = TokenBucket(rate=2.0, capacity=2, clock=clock)
    waits = [bucket.reserve()[1] for _ in range(5)]
    assert waits[0] == 0.0
    assert waits[1] == 0.0
    assert waits == sorted(waits)
    assert waits[-1] >= 1.0
