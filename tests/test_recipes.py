"""Test diskcache.recipes."""

import shutil
import threading
import time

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


def test_memoize_stampede_refresh_does_not_overwrite_a_newer_value(cache):
    from unittest.mock import patch

    source = ['old']
    started, resume = threading.Event(), threading.Event()
    workers = []

    @dc.memoize_stampede(cache, 60)
    def read():
        snapshot = source[0]
        if snapshot == 'refresh':
            workers.append(threading.current_thread())
            started.set()
            assert resume.wait(5)
        return snapshot

    assert read() == 'old'
    key = read.__cache_key__()
    cache.set(key, ('old', 1.0), expire=60)

    # Make the next read start a background refresh that is held mid-flight.
    source[0] = 'refresh'
    with patch('diskcache.recipes.random.random', return_value=1e-50):
        assert read() == 'old'
        assert started.wait(5)

    # Delete the key and compute a newer value while the refresh is paused.
    source[0] = 'new'
    del cache[key]
    assert read() == 'new'

    resume.set()
    workers[0].join(5)
    assert cache[key][0] == 'new'
