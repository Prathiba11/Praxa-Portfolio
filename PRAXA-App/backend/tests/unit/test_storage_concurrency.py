"""The database is set up once, however many requests arrive first (W32).

A fresh page load sends several requests at once. Before the engine was built
under a lock, each of them could miss the cache together and create the tables
side by side, and on a new database one of them failed - "table jobs already
exists" or "database is locked". Reproduced 15 times out of 15 with eight
threads before the fix.
"""

from __future__ import annotations

import threading

from career_copilot.storage import db


def test_simultaneous_first_requests_build_one_engine_without_errors(isolated_settings):
    db.reset_engine()
    errors: list[BaseException] = []
    engines: list[object] = []
    start = threading.Barrier(8)

    def first_request() -> None:
        start.wait()
        try:
            db.init_db()
            engines.append(db.get_engine())
            with db.get_engine().connect() as connection:
                connection.exec_driver_sql("SELECT 1")
        except BaseException as exc:  # recorded and asserted on below
            errors.append(exc)

    threads = [threading.Thread(target=first_request) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert len({id(engine) for engine in engines}) == 1
