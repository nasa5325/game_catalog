import csv
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from game_catalog import CSV_FIELDS, CatalogDB, GameCatalogApp


class PaginationHarness:
    PAGE_SIZE = GameCatalogApp.PAGE_SIZE
    COLUMNS = GameCatalogApp.COLUMNS
    refresh = GameCatalogApp.refresh
    _change_page = GameCatalogApp._change_page
    _visible_games = GameCatalogApp._visible_games
    _sort_value = staticmethod(GameCatalogApp._sort_value)
    run_search = GameCatalogApp.run_search
    sort_by = GameCatalogApp.sort_by
    export_csv = GameCatalogApp.export_csv
    _switch_view = GameCatalogApp._switch_view

    def __init__(self):
        self.db = CatalogDB(":memory:")
        self.current_page = 0
        self.sort_key = "title"
        self.sort_reverse = False
        self.search_committed = ""
        self.search_var = Mock()
        self.view_var = Mock()
        self.view_var.get.return_value = "cards"
        self.genre_filter = Mock()
        self.genre_filter.get.return_value = "すべて"
        self.year_filter = Mock()
        self.year_filter.get.return_value = "すべて"
        self.platform_filter = Mock()
        self.platform_filter.get.return_value = "すべて"
        self.tree = Mock()
        self.tree.selection.return_value = ()
        self.tree.get_children.return_value = ()
        self.card_canvas = Mock()
        self.card_scroll = Mock()
        self.tree_scroll = Mock()
        self.results = Mock()
        self.count_label = Mock()
        self.page_label = Mock()
        self.previous_button = Mock()
        self.next_button = Mock()
        self._render_cards = Mock()
        self._clear_cards = Mock()
        self._set_detail = Mock()
        self._update_year_filter = Mock()

    def add_games(self, count):
        games = []
        for index in range(count):
            game = {key: "" for key, _label in CSV_FIELDS}
            game.update(title=f"Game {index:03}", genre="ACT", platform="ゲームギア")
            games.append(game)
        self.db.insert_many(games)


class PaginationTests(unittest.TestCase):
    def setUp(self):
        self.app = PaginationHarness()

    def tearDown(self):
        self.app.db.connection.close()

    def test_page_boundaries_and_empty_results(self):
        self.app.refresh()
        self.app.page_label.configure.assert_called_with(text="0 / 0 ページ")
        self.app.next_button.configure.assert_called_with(state="disabled")
        self.app.add_games(101)

        for page, expected in enumerate((50, 50, 1)):
            self.app.tree.insert.reset_mock()
            if page:
                self.app._change_page(1)
            else:
                self.app.refresh()
            self.assertEqual(self.app.tree.insert.call_count, expected)
            self.assertEqual(len(self.app._render_cards.call_args.args[0]), expected)
            self.app.page_label.configure.assert_called_with(text=f"{page + 1} / 3 ページ")
        self.app.next_button.configure.assert_called_with(state="disabled")
        self.app.previous_button.configure.assert_called_with(state="normal")
        self.app._change_page(-1)
        self.assertEqual(self.app.current_page, 1)

    def test_empty_last_page_after_deletion_is_clamped(self):
        self.app.add_games(51)
        self.app.current_page = 1
        self.app.db.delete(51)
        self.app.refresh()
        self.assertEqual(self.app.current_page, 0)
        self.app.page_label.configure.assert_called_with(text="1 / 1 ページ")
        self.assertEqual(len(self.app._render_cards.call_args.args[0]), 50)

    def test_search_filter_and_sort_apply_before_pagination(self):
        self.app.add_games(101)
        self.app.current_page = 2
        self.app.search_var.get.return_value = "Game 0"
        self.app.run_search()
        self.assertEqual(self.app.current_page, 0)
        self.app.count_label.configure.assert_called_with(text="100 件")
        self.app.sort_by("title")
        self.assertEqual(self.app._render_cards.call_args.args[0][0]["title"], "Game 099")
        self.app.platform_filter.get.return_value = "セガサターン"
        self.app.refresh(reset_page=True)
        self.app.count_label.configure.assert_called_with(text="0 件")
        self.app.page_label.configure.assert_called_with(text="0 / 0 ページ")

    def test_export_contains_all_filtered_pages_in_sort_order(self):
        self.app.add_games(101)
        self.app.current_page = 1
        self.app.sort_reverse = True
        self.app.platform_filter.get.return_value = "ゲームギア"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "export.csv"
            with patch("game_catalog.filedialog.asksaveasfilename", return_value=str(path)), \
                 patch("game_catalog.messagebox.showinfo"), \
                 patch("game_catalog.messagebox.showerror") as showerror:
                self.app.export_csv()
            showerror.assert_not_called()
            with path.open(encoding="utf-8-sig", newline="") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual(len(rows), 101)
            self.assertEqual(rows[0]["タイトル"], "Game 100")
            self.assertEqual(rows[-1]["タイトル"], "Game 000")

    def test_list_mode_does_not_render_cards_and_switch_uses_current_page(self):
        self.app.add_games(51)
        self.app.view_var.get.return_value = "list"
        self.app.refresh()
        self.app._change_page(1)
        self.app._render_cards.assert_not_called()
        self.assertEqual(len(self.app.page_games), 1)

        self.app.view_var.get.return_value = "cards"
        self.app._switch_view()
        self.app._render_cards.assert_called_once_with(self.app.page_games)
        self.app.view_var.get.return_value = "list"
        self.app._switch_view()
        self.app._clear_cards.assert_called_once()


class CardTests(unittest.TestCase):
    def test_resize_repositions_cards_and_resets_column_weights(self):
        cards = [Mock() for _ in range(5)]
        app = SimpleNamespace(card_columns=0, card_inner=Mock())
        app.card_inner.winfo_children.return_value = cards
        GameCatalogApp._layout_cards(app, 630)
        cards[3].grid_configure.assert_called_with(row=1, column=0)
        cards[4].grid_configure.assert_called_with(row=1, column=1)

        GameCatalogApp._layout_cards(app, 210)
        cards[4].grid_configure.assert_called_with(row=4, column=0)
        app.card_inner.columnconfigure.assert_any_call(2, weight=0)

    def test_every_card_part_selects_its_game(self):
        card = Mock()
        children = []
        card.winfo_children.side_effect = lambda: children

        def make_label(*args, **kwargs):
            label = Mock()
            children.append(label)
            return label

        app = SimpleNamespace(
            card_inner=Mock(), card_canvas=Mock(), image_refs=[],
            _clear_cards=Mock(), _layout_cards=Mock(),
            _load_thumbnail=Mock(return_value=None), _select_game=Mock(),
        )
        game = {
            "id": 42, "title": "Title", "title_en": "English", "release_year": "1994",
            "platform": "ゲームギア", "reader_race_rank": "1", "reader_race_score": "9",
            "image_path": "",
        }
        with patch("game_catalog.ttk.Frame", return_value=card), \
             patch("game_catalog.ttk.Label", side_effect=make_label):
            GameCatalogApp._render_cards(app, [game])

        self.assertEqual(len(children), 5)
        for widget in (card, *children):
            event, callback = widget.bind.call_args.args
            self.assertEqual(event, "<Button-1>")
            callback(None)
        self.assertEqual(app._select_game.call_count, 6)
        app._select_game.assert_called_with("42")


class CsvUpdateTests(unittest.TestCase):
    def setUp(self):
        self.db = CatalogDB(":memory:")

    def tearDown(self):
        self.db.connection.close()

    @staticmethod
    def game(title, platform="ドリームキャスト", **values):
        game = {key: "" for key, _label in CSV_FIELDS}
        game.update(title=title, platform=platform, **values)
        return game

    def test_updates_only_supplied_fields_and_inserts_unmatched_titles(self):
        self.db.save(self.game("作品", publisher="旧発売元", release_year="1999", notes="保存するメモ"))
        self.db.save(self.game("作品", platform="セガサターン", publisher="別機種"))
        games = [
            (2, self.game("作品", publisher="新発売元", notes="変更しない", genre="旧ジャンル")),
            (3, self.game("新作", publisher="新発売元", release_year="2000", genre="ACT")),
            (4, self.game("作品", platform="セガサターン")),
        ]
        self.assertEqual(self.db.update_or_insert_many(games), (1, 1, 1))
        dreamcast = self.db.list_games(platform="ドリームキャスト")
        existing = next(row for row in dreamcast if row["title"] == "作品")
        self.assertEqual(existing["publisher"], "新発売元")
        self.assertEqual(existing["release_year"], "1999")
        self.assertEqual(existing["notes"], "保存するメモ")
        self.assertEqual(self.db.list_games(platform="セガサターン")[0]["publisher"], "別機種")
        self.assertEqual(len(dreamcast), 2)

        self.assertEqual(self.db.update_or_insert_many(games), (2, 0, 1))
        self.assertEqual(len(self.db.list_games()), 3)

    def test_duplicate_existing_matches_roll_back_earlier_writes(self):
        self.db.save(self.game("重複"))
        self.db.save(self.game("重複"))
        games = [(2, self.game("新作")), (3, self.game("重複", publisher="変更"))]
        with self.assertRaisesRegex(ValueError, "3行目"):
            self.db.update_or_insert_many(games)
        self.assertEqual(len(self.db.list_games()), 2)
        self.assertTrue(all(not row["publisher"] for row in self.db.list_games()))

    def test_duplicate_csv_keys_and_invalid_new_record_roll_back_updates(self):
        self.db.save(self.game("既存", publisher="元"))
        for games in (
            [(2, self.game("既存", publisher="変更")), (4, self.game("既存", publisher="別"))],
            [(2, self.game("既存", publisher="変更")), (4, self.game("新作", genre="不正"))],
        ):
            with self.subTest(games=games), self.assertRaisesRegex(ValueError, "4行目"):
                self.db.update_or_insert_many(games)
            self.assertEqual(self.db.list_games()[0]["publisher"], "元")
            self.assertEqual(len(self.db.list_games()), 1)

    def test_reimport_csv_updates_and_validates_required_platform(self):
        self.db.save(self.game("既存", release_year="1998", notes="保持"))
        app = SimpleNamespace(db=self.db, refresh=Mock())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "games.csv"
            with path.open("w", encoding="utf-8-sig", newline="") as file:
                writer = csv.writer(file)
                writer.writerow(["title", "platform", "publisher", "release_year"])
                writer.writerow(["既存", "ドリームキャスト", "セガ", ""])
                writer.writerow(["新作", "ドリームキャスト", "セガ", "2000"])
            with patch("game_catalog.filedialog.askopenfilename", return_value=str(path)), \
                 patch("game_catalog.messagebox.askyesno", return_value=True), \
                 patch("game_catalog.messagebox.showinfo") as showinfo, \
                 patch("game_catalog.messagebox.showerror") as showerror:
                GameCatalogApp.import_csv(app, update_existing=True)
            showerror.assert_not_called()
            self.assertIn("更新: 1件", showinfo.call_args.args[1])
            self.assertIn("新規登録: 1件", showinfo.call_args.args[1])
            existing = next(row for row in self.db.list_games() if row["title"] == "既存")
            self.assertEqual((existing["publisher"], existing["release_year"], existing["notes"]), ("セガ", "1998", "保持"))

            with path.open("w", encoding="utf-8-sig", newline="") as file:
                writer = csv.writer(file)
                writer.writerow(["title", "publisher"])
                writer.writerow(["既存", "変更"])
            with patch("game_catalog.filedialog.askopenfilename", return_value=str(path)), \
                 patch("game_catalog.messagebox.askyesno") as confirm, \
                 patch("game_catalog.messagebox.showerror") as showerror:
                GameCatalogApp.import_csv(app, update_existing=True)
            confirm.assert_not_called()
            showerror.assert_called_once()
            self.assertEqual(len(self.db.list_games()), 2)

            with path.open("w", encoding="utf-8-sig", newline="") as file:
                writer = csv.writer(file)
                writer.writerow(["title", "platform", "publisher"])
                writer.writerow(["既存", "", "変更"])
            with patch("game_catalog.filedialog.askopenfilename", return_value=str(path)), \
                 patch("game_catalog.messagebox.askyesno") as confirm, \
                 patch("game_catalog.messagebox.showerror") as showerror:
                GameCatalogApp.import_csv(app, update_existing=True)
            confirm.assert_not_called()
            self.assertIn("機種が空", showerror.call_args.args[1])
            existing = next(row for row in self.db.list_games() if row["title"] == "既存")
            self.assertEqual(existing["publisher"], "セガ")

    def test_normal_csv_import_still_adds_duplicate_titles(self):
        self.db.save(self.game("既存"))
        app = SimpleNamespace(db=self.db, refresh=Mock())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "games.csv"
            with path.open("w", encoding="utf-8-sig", newline="") as file:
                writer = csv.writer(file)
                writer.writerow(["title", "platform"])
                writer.writerow(["既存", "ドリームキャスト"])
            with patch("game_catalog.filedialog.askopenfilename", return_value=str(path)), \
                 patch("game_catalog.messagebox.askyesno", return_value=True), \
                 patch("game_catalog.messagebox.showinfo"), \
                 patch("game_catalog.messagebox.showerror") as showerror:
                GameCatalogApp.import_csv(app)
        showerror.assert_not_called()
        self.assertEqual(len(self.db.list_games()), 2)


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)
        self.db = CatalogDB(self.path / "games.db")
        self.addCleanup(self.db.connection.close)
        game = {key: "" for key, _label in CSV_FIELDS}
        game.update(title="元の作品", platform="ドリームキャスト", image_path="cover.png", notes="メモ")
        self.db.save(game)
        self.db.set_setting("visible_columns", json.dumps(["title", "platform"]))

    def test_backup_and_restore_games_and_settings(self):
        backup = self.path / "backup.db"
        self.db.backup_to(backup)
        with closing(sqlite3.connect(backup)) as copied:
            self.assertEqual(copied.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(copied.execute("SELECT title, image_path FROM games").fetchone(), ("元の作品", "cover.png"))
        self.db.delete(self.db.list_games()[0]["id"])
        self.db.set_setting("visible_columns", json.dumps(["publisher"]))
        self.db.restore_from(backup)
        self.assertEqual(self.db.list_games()[0]["notes"], "メモ")
        self.assertEqual(json.loads(self.db.get_setting("visible_columns")), ["title", "platform"])
        with closing(sqlite3.connect(self.path / "games.db")) as reopened:
            self.assertEqual(reopened.execute("SELECT title FROM games").fetchone()[0], "元の作品")

    def test_cannot_use_current_database_as_backup_or_restore(self):
        current = self.path / "games.db"
        for operation in (self.db.backup_to, self.db.restore_from):
            with self.subTest(operation=operation), self.assertRaises(ValueError):
                operation(current)
        with self.assertRaises(ValueError):
            self.db.backup_to(self.path / "games.db-wal")
        self.assertEqual(self.db.list_games()[0]["title"], "元の作品")

    def test_backup_captures_wal_data(self):
        self.db.connection.execute("PRAGMA journal_mode=WAL")
        self.db.set_setting("wal_test", "最新")
        backup = self.path / "backup.db"
        self.db.backup_to(backup)
        with closing(sqlite3.connect(backup)) as copied:
            row = copied.execute("SELECT value FROM app_settings WHERE key = 'wal_test'").fetchone()
            self.assertEqual(row[0], "最新")
        self.db.set_setting("wal_test", "変更後")
        self.db.restore_from(backup)
        self.assertEqual(self.db.get_setting("wal_test"), "最新")

    def test_invalid_backups_do_not_change_live_data(self):
        invalid = self.path / "invalid.db"
        with closing(sqlite3.connect(invalid)) as connection:
            connection.execute("CREATE TABLE unrelated (id INTEGER)")
            connection.commit()
        corrupt = self.path / "corrupt.db"
        corrupt.write_bytes(b"not a database")
        for path in (invalid, corrupt, self.path / "missing.db"):
            with self.subTest(path=path), self.assertRaises((ValueError, sqlite3.Error)):
                self.db.restore_from(path)
            self.assertEqual(self.db.list_games()[0]["title"], "元の作品")
            self.assertEqual(json.loads(self.db.get_setting("visible_columns")), ["title", "platform"])

    def test_failed_backup_preserves_existing_file_and_cleans_temporary_file(self):
        backup = self.path / "backup.db"
        backup.write_bytes(b"previous backup")
        before = set(self.path.iterdir())
        with patch("game_catalog.os.replace", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                self.db.backup_to(backup)
        self.assertEqual(backup.read_bytes(), b"previous backup")
        self.assertEqual(set(self.path.iterdir()), before)

    def test_restore_cancelled_before_changes(self):
        app = SimpleNamespace(db=self.db)
        with patch("game_catalog.filedialog.askopenfilename", return_value=str(self.path / "backup.db")), \
             patch("game_catalog.messagebox.askyesno", return_value=False), \
             patch.object(self.db, "restore_from") as restore:
            GameCatalogApp.restore_database(app)
        restore.assert_not_called()
        self.assertEqual(self.db.list_games()[0]["title"], "元の作品")


if __name__ == "__main__":
    unittest.main()
