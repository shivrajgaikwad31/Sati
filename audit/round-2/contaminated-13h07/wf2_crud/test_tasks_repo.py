import os
import tempfile
import threading
import unittest

from tasks_repo import MAX_TITLE_LENGTH, Task, TaskRepository


class TaskRepositoryTest(unittest.TestCase):
    def setUp(self):
        self.repo = TaskRepository(":memory:")

    def tearDown(self):
        self.repo.close()

    def test_create_returns_task_with_id_and_defaults(self):
        task = self.repo.create("  Buy milk  ")
        self.assertEqual(task, Task(id=1, title="Buy milk", done=False))

    def test_create_with_done_true(self):
        self.assertTrue(self.repo.create("x", done=True).done)

    def test_create_rejects_invalid_title(self):
        for bad in ["", "   ", None, 5, ["a"], "a" * (MAX_TITLE_LENGTH + 1)]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.repo.create(bad)

    def test_create_accepts_max_length_title(self):
        self.assertEqual(len(self.repo.create("a" * MAX_TITLE_LENGTH).title), MAX_TITLE_LENGTH)

    def test_create_rejects_non_boolean_done(self):
        for bad in [1, 0, "true", None]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.repo.create("x", done=bad)

    def test_get_existing_and_missing(self):
        created = self.repo.create("a")
        self.assertEqual(self.repo.get(created.id), created)
        self.assertIsNone(self.repo.get(999))

    def test_get_rejects_non_integer_id(self):
        for bad in ["1", 1.0, True, None]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.repo.get(bad)

    def test_list_empty_then_ordered_by_id(self):
        self.assertEqual(self.repo.list(), [])
        a = self.repo.create("a")
        b = self.repo.create("b")
        self.assertEqual(self.repo.list(), [a, b])

    def test_update_title_only(self):
        task = self.repo.create("old", done=True)
        updated = self.repo.update(task.id, title=" new ")
        self.assertEqual(updated, Task(id=task.id, title="new", done=True))
        self.assertEqual(self.repo.get(task.id), updated)

    def test_update_done_only(self):
        task = self.repo.create("t")
        self.assertEqual(self.repo.update(task.id, done=True), Task(task.id, "t", True))
        self.assertEqual(self.repo.update(task.id, done=False), Task(task.id, "t", False))

    def test_update_both_fields(self):
        task = self.repo.create("t")
        self.assertEqual(self.repo.update(task.id, title="u", done=True), Task(task.id, "u", True))

    def test_update_with_no_changes_returns_current(self):
        task = self.repo.create("t")
        self.assertEqual(self.repo.update(task.id), task)

    def test_update_missing_returns_none(self):
        self.assertIsNone(self.repo.update(42, title="x"))
        self.assertIsNone(self.repo.update(42))

    def test_update_validates_and_leaves_row_unchanged(self):
        task = self.repo.create("t")
        with self.assertRaises(ValueError):
            self.repo.update(task.id, title="")
        with self.assertRaises(ValueError):
            self.repo.update(task.id, done=1)
        self.assertEqual(self.repo.get(task.id), task)

    def test_delete(self):
        task = self.repo.create("t")
        self.assertTrue(self.repo.delete(task.id))
        self.assertIsNone(self.repo.get(task.id))
        self.assertFalse(self.repo.delete(task.id))

    def test_ids_are_not_reused_after_delete(self):
        first = self.repo.create("a")
        self.repo.delete(first.id)
        self.assertGreater(self.repo.create("b").id, first.id)

    def test_title_is_stored_verbatim_not_interpreted_as_sql(self):
        title = "x'); DROP TABLE tasks; --"
        task = self.repo.create(title)
        self.assertEqual(self.repo.get(task.id).title, title)
        self.assertEqual(len(self.repo.list()), 1)

    def test_to_dict(self):
        self.assertEqual(Task(1, "a", False).to_dict(), {"id": 1, "title": "a", "done": False})

    def test_concurrent_creates_from_threads(self):
        def worker():
            for i in range(25):
                self.repo.create(f"t{i}")

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        tasks = self.repo.list()
        self.assertEqual(len(tasks), 100)
        self.assertEqual(len({t.id for t in tasks}), 100)


class TaskRepositoryFileTest(unittest.TestCase):
    def test_data_persists_across_instances(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "tasks.db")
            with TaskRepository(path) as repo:
                created = repo.create("persist me")
            with TaskRepository(path) as repo:
                self.assertEqual(repo.get(created.id), created)


if __name__ == "__main__":
    unittest.main()
