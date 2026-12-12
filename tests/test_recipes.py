"""Test diskcache.recipes."""

import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import diskcache as dc


@pytest.fixture
def cache():
    with dc.Cache() as cache:
        yield cache
    shutil.rmtree(cache.directory, ignore_errors=True)


def test_averager(cache):
    nums = dc.Averager(cache, 'nums')
    for i in range(10):
        nums.add(i)
    assert nums.get() == 4.5
    assert nums.pop() == 4.5
    for i in range(20):
        nums.add(i)
    assert nums.get() == 9.5
    assert nums.pop() == 9.5


def test_lock(cache):
    state = {'num': 0}
    lock = dc.Lock(cache, 'demo')

    def worker():
        state['num'] += 1
        with lock:
            assert lock.locked()
            state['num'] += 1
            time.sleep(0.1)

    with lock:
        thread = threading.Thread(target=worker)
        thread.start()
        time.sleep(0.1)
        assert state['num'] == 1
    thread.join()
    assert state['num'] == 2


@pytest.mark.parametrize('cache_type', [dc.Cache, dc.FanoutCache])
def test_expired_lock_release_preserves_replacement(
    tmp_path, monkeypatch, cache_type
):
    clock = [10]
    monkeypatch.setattr(dc.core.time, 'time', lambda: clock[0])

    with cache_type(
        str(tmp_path), eviction_policy='none'
    ) as first_cache, cache_type(
        str(tmp_path), eviction_policy='none'
    ) as second_cache:
        first = dc.Lock(first_cache, 'resource', expire=1)
        replacement = dc.Lock(second_cache, 'resource', expire=10)
        first.acquire()

        clock[0] += 2
        replacement.acquire()
        first.release()
        assert replacement.locked()

        replacement.release()
        assert not first.locked()


def test_expired_lock_release_keeps_other_thread_lease(cache, monkeypatch):
    clock = [10]
    monkeypatch.setattr(dc.core.time, 'time', lambda: clock[0])
    lock = dc.Lock(cache, 'shared', expire=1)
    acquired = threading.Event()
    release = threading.Event()

    def run_replacement():
        with lock:
            acquired.set()
            assert release.wait(3)

    lock.acquire()
    clock[0] += 2
    with ThreadPoolExecutor(max_workers=1) as executor:
        worker = executor.submit(run_replacement)
        try:
            assert acquired.wait(3)
            lock.release()
            assert lock.locked()
        finally:
            release.set()
        worker.result(timeout=3)
    assert not lock.locked()


def test_reacquiring_same_lock_keeps_release_order(cache, monkeypatch):
    clock = [10]
    monkeypatch.setattr(dc.core.time, 'time', lambda: clock[0])
    lock = dc.Lock(cache, 'same-holder', expire=1)
    replacement = dc.Lock(cache, 'same-holder', expire=10)

    with lock:
        clock[0] += 2
        with lock:
            assert lock.locked()
        replacement.acquire()

    assert replacement.locked()
    replacement.release()
    assert not lock.locked()


def test_lock_without_expiration_can_release_from_another_instance(cache):
    acquired = dc.Lock(cache, 'non-expiring')
    acquired.acquire()
    dc.Lock(cache, 'non-expiring').release()
    assert not acquired.locked()


def test_rlock(cache):
    state = {'num': 0}
    rlock = dc.RLock(cache, 'demo')

    def worker():
        state['num'] += 1
        with rlock:
            with rlock:
                state['num'] += 1
                time.sleep(0.1)

    with rlock:
        thread = threading.Thread(target=worker)
        thread.start()
        time.sleep(0.1)
        assert state['num'] == 1
    thread.join()
    assert state['num'] == 2


def test_semaphore(cache):
    state = {'num': 0}
    semaphore = dc.BoundedSemaphore(cache, 'demo', value=3)

    def worker():
        state['num'] += 1
        with semaphore:
            state['num'] += 1
            time.sleep(0.1)

    semaphore.acquire()
    semaphore.acquire()
    with semaphore:
        thread = threading.Thread(target=worker)
        thread.start()
        time.sleep(0.1)
        assert state['num'] == 1
    thread.join()
    assert state['num'] == 2
    semaphore.release()
    semaphore.release()


def test_memoize_stampede(cache):
    state = {'num': 0}

    @dc.memoize_stampede(cache, 0.1)
    def worker(num):
        time.sleep(0.01)
        state['num'] += 1
        return num

    start = time.time()
    while (time.time() - start) < 1:
        worker(100)
    assert state['num'] > 0
