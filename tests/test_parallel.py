"""并行比对：结果与逐对比对完全一样，界面里能用，随时能取消。"""

import multiprocessing
import time

import numpy as np
import pytest

from bootleg import align, tui, windows


@pytest.fixture(scope="module")
def recordings():
    sound = np.random.default_rng(1).normal(0, 3000, align.RATE * 300).astype(np.int16)
    other = np.random.default_rng(2).normal(0, 3000, align.RATE * 100).astype(np.int16)
    return [sound, sound[align.RATE * 20:], sound[align.RATE * 50:align.RATE * 200], other]


PAIRS = [(0, 1), (0, 2), (1, 2), (0, 3)]


def test_same_results_as_one_by_one(recordings, monkeypatch):
    seen = []
    together = list(align.align_all(recordings, PAIRS, seen.append))
    assert seen and all(0 <= x <= 1 for x in seen)
    monkeypatch.setattr(align, "PARALLEL_FROM", 1e9)
    assert together == list(align.align_all(recordings, PAIRS))
    assert [round(r.offset, 3) for r in together[:3]] == [20, 50, 30] and together[3].confidence == "低"
    assert not multiprocessing.active_children()


async def test_works_and_cancels_inside_the_interface(recordings):
    """界面会换掉 stderr，启动子进程时不能用它。"""
    app = tui.BootlegApp()
    results = []
    async with app.run_test(size=(80, 24)) as pilot:
        job = lambda log, on_progress: list(align.align_all(recordings, PAIRS, on_progress))
        app.start_job("比对", job, results.append)
        while app.busy:
            await pilot.pause(0.05)
        assert len(results[0]) == 4 and not app.messages

        app.start_job("比对", job, results.append)
        await pilot.pause(0.8)
        begin = time.time()
        await pilot.press("escape")
        while app.busy:
            await pilot.pause(0.05)
        assert app.messages == ["已取消"] and len(results) == 1 and time.time() - begin < 3
    assert not multiprocessing.active_children()


def test_long_recordings_do_not_fill_the_memory(monkeypatch):
    """内存不够同时放下两对时，逐对比对。"""
    monkeypatch.setattr(align.os, "sysconf", lambda name: {"SC_PAGE_SIZE": 1, "SC_PHYS_PAGES": 8e9}[name], raising=False)
    monkeypatch.setattr(windows, "memory", lambda: 8e9)
    monkeypatch.setattr(align, "ProcessPoolExecutor", None)
    monkeypatch.setattr(align, "align", lambda a, b, on_progress: "ok")
    hour = np.zeros(align.RATE * 3600, np.int16)
    assert list(align.align_all([hour, hour], [(0, 1), (1, 0)])) == ["ok", "ok"]
