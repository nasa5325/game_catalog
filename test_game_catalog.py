import csv
import tempfile
import unittest
from pathlib import Path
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

    def __init__(self):
        self.db = CatalogDB(":memory:")
        self.current_page = 0
        self.sort_key = "title"
        self.sort_reverse = False
        self.search_committed = ""
        self.search_var = Mock()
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
        self.count_label = Mock()
        self.page_label = Mock()
        self.previous_button = Mock()
        self.next_button = Mock()
        self._render_cards = Mock()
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


if __name__ == "__main__":
    unittest.main()
