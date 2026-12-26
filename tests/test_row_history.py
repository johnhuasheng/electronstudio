"""变量历史：内存有上限，合并小批次后数据与接收时刻不变。"""
import numpy as np

from electronstudio.io.parsers import Batch, RowHistory


def one(i, names=("a", "b")):
    return Batch(names, np.array([[i], [i * 2.0]]), 1000.0 + i)


def test_values_and_times_survive_packing():
    h = RowHistory()
    for i in range(3000):
        h.append(one(i))
    h.append(Batch(("a", "b"), np.arange(10.0).reshape(2, 5), 9999.0))
    assert len(h) == 3005
    t = np.concatenate([b[1] for b in h.blocks()])
    d = np.concatenate([b[2] for b in h.blocks()], axis=1)
    assert np.array_equal(t[:3000], 1000.0 + np.arange(3000)) and (t[3000:] == 9999.0).all()
    assert np.array_equal(d[0, :3000], np.arange(3000)) and np.array_equal(d[1, 3000:], [5, 6, 7, 8, 9])


def test_row_limit_keeps_latest():
    h = RowHistory(max_rows=5000)
    for i in range(20000):
        h.append(one(i))
        assert len(h) <= 5000 + h.BLOCK
    d = np.concatenate([b[2] for b in h.blocks()], axis=1)
    assert d.shape[1] == len(h) and np.array_equal(d[0], np.arange(20000 - len(h), 20000))


def test_slow_device_memory_is_small():
    """每批一行时，20 万行的实际内存应接近数据本身，而不是每行一个对象。"""
    import tracemalloc
    tracemalloc.start()
    try:
        h = RowHistory()
        for i in range(210_000):
            h.append(one(i))
        used = tracemalloc.get_traced_memory()[0]
    finally:
        tracemalloc.stop()
    assert used < 200_000 * 3 * 8 * 1.3
    assert abs(used - h.bytes) < 1 << 20


def test_alternating_names_are_bounded_by_bytes():
    h = RowHistory(max_bytes=1 << 20)
    for i in range(20000):
        h.append(one(i, ("a", "b") if i % 2 else ("c", "d")))
    assert h.bytes <= 1 << 20 and len(h) < 3000
    assert [b[0] for b in h.blocks()][-1] == ("a", "b")


def test_clear():
    h = RowHistory()
    h.append(one(1))
    h.clear()
    assert len(h) == 0 and not list(h.blocks())
