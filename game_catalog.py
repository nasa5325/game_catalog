"""Sega game catalog, built with Tkinter and SQLite."""

from __future__ import annotations

import sqlite3
import re
import csv
import json
import os
import tempfile
from datetime import datetime
from decimal import Decimal
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

try:
    from PIL import Image, ImageTk
except ImportError:
    Image = ImageTk = None


DB_PATH = Path(__file__).with_name("games.db")
CSV_FIELDS = (
    ("title", "タイトル"),
    ("title_en", "英語タイトル"),
    ("platform", "機種"),
    ("publisher", "発売元"),
    ("release_year", "発売年"),
    ("region", "地域"),
    ("product_code", "型番"),
    ("genre", "ジャンル"),
    ("reader_race_rank", "読者レース順位"),
    ("reader_race_score", "読者レース全投票平均スコア"),
    ("image_path", "タイトル画像パス"),
    ("notes", "メモ"),
)
GENRES = (
    "NOV", "A・RPG", "A-ADV", "ACT", "ACT+RPG", "ACT他", "ADV",
    "ADV+ACT", "ADV+SLG", "A-PUZ", "A-RPG", "A-SHT", "EDU", "ETC",
    "FREE", "MILCD", "MIL CD", "MOV", "PIN", "PUZ", "PUZ&ACT", "QIZ", "RAC",
    "RAC+ADV", "RAC+RPG", "RAC+SHT", "RPG", "RPG+ADV", "SHT", "SLG",
    "SLG&RPG", "SLG+ADV", "SLG+RPG", "SLG+TAB", "SPT", "SPT+RPG",
    "S-RPG", "TAB", "TAB&ADV",
)
PLATFORM_OPTIONS = (
    "メガドライブ", "スーパー32X", "セガサターン", "ドリームキャスト", "ゲームギア",
)


def validate_csv_game(game: dict[str, str]) -> str | None:
    score = game["reader_race_score"]
    if score and not re.fullmatch(r"[0-9](?:\.[0-9]{1,4})?", score):
        return "スコアは整数または小数点以下1〜4桁、最大9.9999で入力してください"
    rank = game["reader_race_rank"]
    if rank and (not rank.isdecimal() or int(rank) < 1):
        return "順位は1以上の整数で入力してください"
    if game["genre"] and game["genre"] not in GENRES:
        return f"ジャンル「{game['genre']}」は選択肢にありません"
    return None


class CatalogDB:
    def __init__(self, path: Path = DB_PATH):
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute(
            """CREATE TABLE IF NOT EXISTS games (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                title_en TEXT DEFAULT '',
                platform TEXT DEFAULT '',
                publisher TEXT DEFAULT '',
                release_year TEXT DEFAULT '',
                region TEXT DEFAULT '',
                product_code TEXT DEFAULT '',
                genre TEXT DEFAULT '',
                reader_race_rank TEXT DEFAULT '',
                reader_race_score TEXT DEFAULT '',
                image_path TEXT DEFAULT '',
                notes TEXT DEFAULT ''
            )"""
        )
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        # Add fields to catalogs created by earlier versions of the app.
        columns = {row[1] for row in self.connection.execute("PRAGMA table_info(games)")}
        if "reader_race_score" not in columns:
            self.connection.execute("ALTER TABLE games ADD COLUMN reader_race_score TEXT DEFAULT ''")
        if "reader_race_rank" not in columns:
            self.connection.execute("ALTER TABLE games ADD COLUMN reader_race_rank TEXT DEFAULT ''")
        if "image_path" not in columns:
            self.connection.execute("ALTER TABLE games ADD COLUMN image_path TEXT DEFAULT ''")
        if "product_code" not in columns:
            self.connection.execute("ALTER TABLE games ADD COLUMN product_code TEXT DEFAULT ''")
        if "platform" not in columns:
            self.connection.execute("ALTER TABLE games ADD COLUMN platform TEXT DEFAULT ''")
            self.connection.execute(
                "UPDATE games SET platform = 'メガドライブ' WHERE platform = ''"
            )
        self.connection.commit()

    def list_games(self, query: str = "", genre: str = "", year: str = "", platform: str = "") -> list[sqlite3.Row]:
        pattern = f"%{query}%"
        return self.connection.execute(
            """SELECT * FROM games
               WHERE (title LIKE ? OR title_en LIKE ? OR publisher LIKE ?
                     OR release_year LIKE ? OR region LIKE ? OR product_code LIKE ? OR platform LIKE ? OR genre LIKE ?
                     OR reader_race_rank LIKE ? OR reader_race_score LIKE ? OR notes LIKE ?)
                 AND (? = '' OR genre = ?)
                 AND (? = '' OR release_year = ?)
                 AND (? = '' OR platform = ?)
               ORDER BY title COLLATE NOCASE, id""",
            (pattern, pattern, pattern, pattern, pattern, pattern, pattern, pattern, pattern, pattern, pattern,
             genre, genre, year, year, platform, platform),
        ).fetchall()

    def save(self, values: dict[str, str], game_id: int | None = None) -> None:
        fields = ("title", "title_en", "platform", "publisher", "release_year", "region", "product_code", "genre", "reader_race_rank", "reader_race_score", "image_path", "notes")
        if game_id is None:
            self.connection.execute(
                f"INSERT INTO games ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})",
                tuple(values[f] for f in fields),
            )
        else:
            self.connection.execute(
                f"UPDATE games SET {', '.join(f'{f} = ?' for f in fields)} WHERE id = ?",
                (*[values[f] for f in fields], game_id),
            )
        self.connection.commit()

    def insert_many(self, games: list[dict[str, str]]) -> None:
        fields = tuple(key for key, _label in CSV_FIELDS)
        with self.connection:
            self.connection.executemany(
                f"INSERT INTO games ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})",
                [tuple(game[field] for field in fields) for game in games],
            )

    def update_or_insert_many(self, games: list[tuple[int, dict[str, str]]]) -> tuple[int, int, int]:
        fields = tuple(key for key, _label in CSV_FIELDS)
        updated = inserted = unchanged = 0
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            seen: dict[tuple[str, str], int] = {}
            for line, game in games:
                key = (game["title"], game["platform"])
                if key in seen:
                    raise ValueError(f"{line}行目: タイトルと機種が{seen[key]}行目と重複しています")
                seen[key] = line
                matches = self.connection.execute(
                    "SELECT id FROM games WHERE title = ? AND platform = ?", key
                ).fetchall()
                if len(matches) > 1:
                    raise ValueError(f"{line}行目: 同じタイトルと機種の作品が複数登録されています")
                if matches:
                    update_fields = [field for field in ("publisher", "release_year") if game[field]]
                    if update_fields:
                        self.connection.execute(
                            f"UPDATE games SET {', '.join(f'{field} = ?' for field in update_fields)} WHERE id = ?",
                            (*[game[field] for field in update_fields], matches[0]["id"]),
                        )
                        updated += 1
                    else:
                        unchanged += 1
                else:
                    error = validate_csv_game(game)
                    if error:
                        raise ValueError(f"{line}行目: {error}")
                    self.connection.execute(
                        f"INSERT INTO games ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})",
                        tuple(game[field] for field in fields),
                    )
                    inserted += 1
        return updated, inserted, unchanged

    def delete(self, game_id: int) -> None:
        self.connection.execute("DELETE FROM games WHERE id = ?", (game_id,))
        self.connection.commit()

    def get_setting(self, key: str) -> str | None:
        row = self.connection.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_setting(self, key: str, value: str) -> None:
        self.connection.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self.connection.commit()

    def _check_backup_path(self, path: Path) -> None:
        db_file = self.connection.execute("PRAGMA database_list").fetchone()[2]
        if not db_file:
            return
        current = Path(db_file)
        for protected in (current, *(Path(f"{current}{suffix}") for suffix in ("-wal", "-shm", "-journal"))):
            if path.resolve() == protected.resolve() or (
                path.exists() and protected.exists() and path.samefile(protected)
            ):
                raise ValueError("使用中のデータベースまたは関連ファイルは指定できません。")

    def backup_to(self, path: Path) -> None:
        self._check_backup_path(path)
        if self.connection.in_transaction:
            raise ValueError("データベースの処理中はバックアップできません。")
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".db", delete=False) as file:
                temp_path = Path(file.name)
            destination = sqlite3.connect(temp_path)
            try:
                self.connection.backup(destination)
            finally:
                destination.close()
            os.replace(temp_path, path)
        finally:
            if temp_path is not None and temp_path.exists():
                temp_path.unlink()

    def restore_from(self, path: Path) -> None:
        self._check_backup_path(path)
        if self.connection.in_transaction:
            raise ValueError("データベースの処理中は復元できません。")
        source = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            source.execute("BEGIN")
            check = source.execute("PRAGMA quick_check").fetchall()
            if check != [("ok",)]:
                raise ValueError("バックアップの整合性を確認できませんでした。")
            tables = {row[0] for row in source.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )}
            required = {
                "games": {"id", *(key for key, _label in CSV_FIELDS)},
                "app_settings": {"key", "value"},
            }
            for table, columns in required.items():
                if table not in tables:
                    raise ValueError("ゲームカタログのバックアップではありません。")
                table_info = source.execute(f"PRAGMA table_info({table})").fetchall()
                present = {row[1] for row in table_info}
                if not columns.issubset(present):
                    raise ValueError("バックアップに必要な項目がありません。")
                primary_key = "id" if table == "games" else "key"
                if [row[1] for row in table_info if row[5]] != [primary_key]:
                    raise ValueError("バックアップのテーブル構造が正しくありません。")
            source.backup(self.connection)
        finally:
            source.close()


class GameDialog(tk.Toplevel):
    FIELDS = [
        ("title", "タイトル *"),
        ("title_en", "英語タイトル"),
        ("platform", "機種"),
        ("publisher", "発売元"),
        ("release_year", "発売年"),
        ("region", "地域"),
        ("product_code", "型番"),
        ("genre", "ジャンル"),
        ("reader_race_rank", "読者レース 順位"),
        ("reader_race_score", "読者レース 全投票平均スコア"),
        ("image_path", "タイトル画像"),
    ]

    def __init__(self, parent: tk.Misc, initial: sqlite3.Row | None = None):
        super().__init__(parent)
        self.title("ゲームを編集" if initial else "ゲームを追加")
        self.transient(parent)
        self.grab_set()
        self.result: dict[str, str] | None = None
        self.entries: dict[str, tk.Entry] = {}
        frame = ttk.Frame(self, padding=16)
        frame.grid(sticky="nsew")
        frame.columnconfigure(1, weight=1)
        for row, (key, label) in enumerate(self.FIELDS):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=5)
            if key == "image_path":
                image_frame = ttk.Frame(frame)
                image_frame.grid(row=row, column=1, sticky="ew", pady=5)
                image_frame.columnconfigure(0, weight=1)
                entry = ttk.Entry(image_frame, width=30)
                entry.grid(row=0, column=0, sticky="ew")
                ttk.Button(image_frame, text="参照...", command=lambda e=entry: self._browse_image(e)).grid(row=0, column=1, padx=(6, 0))
                ttk.Button(image_frame, text="解除", command=lambda e=entry: (e.delete(0, "end"))).grid(row=0, column=2, padx=(4, 0))
            elif key in ("genre", "platform"):
                values = GENRES if key == "genre" else PLATFORM_OPTIONS
                entry = ttk.Combobox(frame, width=35, values=values, state="readonly")
                entry.grid(row=row, column=1, sticky="ew", pady=5)
            else:
                entry = ttk.Entry(frame, width=38)
                entry.grid(row=row, column=1, sticky="ew", pady=5)
            if initial:
                if key in ("genre", "platform"):
                    entry.set(initial[key] or "")
                else:
                    entry.insert(0, initial[key] or "")
            self.entries[key] = entry
        notes_row = len(self.FIELDS)
        ttk.Label(frame, text="メモ").grid(row=notes_row, column=0, sticky="nw", padx=(0, 12), pady=5)
        self.notes = tk.Text(frame, width=38, height=5, wrap="word")
        self.notes.grid(row=notes_row, column=1, sticky="ew", pady=5)
        if initial:
            self.notes.insert("1.0", initial["notes"] or "")
        buttons = ttk.Frame(frame)
        buttons.grid(row=notes_row + 1, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text="キャンセル", command=self.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(buttons, text="保存", command=self._save).pack(side="right")
        self.bind("<Escape>", lambda _event: self.destroy())
        self.bind("<Return>", lambda _event: self._save())
        self.entries["title"].focus_set()
        self.wait_visibility()
        self.geometry(f"+{parent.winfo_rootx() + 120}+{parent.winfo_rooty() + 80}")

    def _browse_image(self, entry: tk.Entry) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="タイトル画像を選択",
            filetypes=[("画像ファイル", "*.png *.jpg *.jpeg *.gif *.bmp"), ("すべてのファイル", "*.*")],
        )
        if path:
            entry.delete(0, "end")
            entry.insert(0, path)

    def _save(self) -> None:
        title = self.entries["title"].get().strip()
        if not title:
            messagebox.showwarning("入力を確認", "タイトルを入力してください。", parent=self)
            self.entries["title"].focus_set()
            return
        score = self.entries["reader_race_score"].get().strip()
        if score and not re.fullmatch(r"[0-9](?:\.[0-9]{1,4})?", score):
            messagebox.showwarning(
                "入力を確認",
                "全投票平均スコアは 9、9.42、6.2934 の形式で入力してください（小数点以下0〜4桁、最大9.9999）。",
                parent=self,
            )
            self.entries["reader_race_score"].focus_set()
            return
        rank = self.entries["reader_race_rank"].get().strip()
        if rank and (not rank.isdecimal() or int(rank) < 1):
            messagebox.showwarning("入力を確認", "順位は1以上の整数で入力してください。", parent=self)
            self.entries["reader_race_rank"].focus_set()
            return
        self.result = {key: entry.get().strip() for key, entry in self.entries.items()}
        self.result["notes"] = self.notes.get("1.0", "end-1c").strip()
        self.destroy()


class GameCatalogApp(tk.Tk):
    PAGE_SIZE = 50
    COLUMNS = (
        ("title", "タイトル", 240),
        ("title_en", "英語タイトル", 210),
        ("platform", "機種", 110),
        ("publisher", "発売元", 140),
        ("release_year", "年", 65),
        ("region", "地域", 90),
        ("product_code", "型番", 110),
        ("genre", "ジャンル", 110),
        ("reader_race_rank", "読者レース順位", 110),
        ("reader_race_score", "読者レース平均", 125),
        ("image_path", "タイトル画像", 0),
    )

    def __init__(self):
        super().__init__()
        self.db = CatalogDB()
        self.title("セガゲームカタログ")
        self.geometry("1050x650")
        self.minsize(760, 450)
        self.sort_key = "title"
        self.sort_reverse = False
        self.search_committed = ""
        self.current_page = 0
        self.page_games: list[sqlite3.Row] = []
        self.card_columns = 0
        self.available_columns = tuple(key for key, _label, _width in self.COLUMNS if key != "image_path")
        self.visible_columns = self._load_visible_columns()
        self._build_ui()
        self.image_refs: list[tk.PhotoImage] = []
        self.refresh()
        self.protocol("WM_DELETE_WINDOW", self._close)

    def _load_visible_columns(self) -> tuple[str, ...]:
        try:
            saved_columns = json.loads(self.db.get_setting("visible_columns") or "null")
        except (json.JSONDecodeError, TypeError):
            saved_columns = None
        if isinstance(saved_columns, list):
            visible_columns = tuple(key for key in self.available_columns if key in saved_columns)
        else:
            visible_columns = self.available_columns
        return visible_columns or self.available_columns

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        header = ttk.Frame(self, padding=(16, 14, 16, 8))
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(1, weight=1)
        ttk.Label(header, text="セガゲームカタログ", font=("Yu Gothic UI", 17, "bold")).grid(
            row=0, column=0, sticky="w", padx=(0, 20)
        )
        ttk.Label(header, text="検索").grid(row=0, column=1, sticky="w")
        self.search_var = tk.StringVar()
        search = ttk.Entry(header, textvariable=self.search_var, width=32)
        search.grid(row=0, column=2, sticky="ew", padx=(8, 0))
        search.bind("<Return>", lambda _event: self.run_search())
        header.columnconfigure(2, weight=1)
        ttk.Button(header, text="検索", command=self.run_search).grid(row=0, column=3, padx=(8, 0))
        self.view_var = tk.StringVar(value="list")
        ttk.Radiobutton(header, text="リスト", variable=self.view_var, value="list", command=self._switch_view).grid(row=0, column=4, padx=(12, 2))
        ttk.Radiobutton(header, text="画像", variable=self.view_var, value="cards", command=self._switch_view).grid(row=0, column=5, padx=(2, 0))

        filters = ttk.Frame(self, padding=(16, 0, 16, 8))
        filters.grid(row=1, column=0, sticky="ew")
        ttk.Label(filters, text="ジャンル").pack(side="left")
        self.genre_filter = tk.StringVar(value="すべて")
        self.genre_combo = ttk.Combobox(filters, textvariable=self.genre_filter, values=("すべて", *GENRES), state="readonly", width=12)
        self.genre_combo.pack(side="left", padx=(6, 16))
        self.genre_combo.bind("<<ComboboxSelected>>", lambda _event: self.refresh(reset_page=True))
        ttk.Label(filters, text="機種").pack(side="left")
        self.platform_filter = tk.StringVar(value="すべて")
        self.platform_combo = ttk.Combobox(
            filters,
            textvariable=self.platform_filter,
            values=("すべて", *PLATFORM_OPTIONS),
            state="readonly",
            width=14,
        )
        self.platform_combo.pack(side="left", padx=(6, 16))
        self.platform_combo.bind("<<ComboboxSelected>>", lambda _event: self.refresh(reset_page=True))
        ttk.Label(filters, text="発売年").pack(side="left")
        self.year_filter = tk.StringVar(value="すべて")
        self.year_combo = ttk.Combobox(filters, textvariable=self.year_filter, values=("すべて",), state="readonly", width=12)
        self.year_combo.pack(side="left", padx=(6, 0))
        self.year_combo.bind("<<ComboboxSelected>>", lambda _event: self.refresh(reset_page=True))
        ttk.Button(filters, text="表示列...", command=self.choose_columns).pack(side="right")

        body = ttk.Frame(self, padding=(16, 0, 16, 12))
        body.grid(row=2, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.results = ttk.Frame(body)
        self.results.grid(row=0, column=0, sticky="nsew")
        self.results.columnconfigure(0, weight=1)
        self.results.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(self.results, columns=[c[0] for c in self.COLUMNS], show="headings", selectmode="browse")
        self.tree.configure(displaycolumns=self.visible_columns)
        for key, label, width in self.COLUMNS:
            heading = f"{label} ▲" if key == self.sort_key else label
            self.tree.heading(key, text=heading, command=lambda k=key: self.sort_by(k))
            self.tree.column(key, width=width, minwidth=55, anchor="w")
        self.tree.column("image_path", width=0, stretch=False)
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.tree_scroll = ttk.Scrollbar(self.results, orient="vertical", command=self.tree.yview)
        self.tree_scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=self.tree_scroll.set)
        self.tree.bind("<Double-1>", lambda _event: self.edit_game())
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self.show_details())
        self.tree.bind("<Delete>", lambda _event: self.delete_game())
        self.card_canvas = tk.Canvas(self.results, highlightthickness=0)
        self.card_scroll = ttk.Scrollbar(self.results, orient="vertical", command=self.card_canvas.yview)
        self.card_canvas.configure(yscrollcommand=self.card_scroll.set)
        self.card_inner = ttk.Frame(self.card_canvas, padding=8)
        self.card_window = self.card_canvas.create_window((0, 0), window=self.card_inner, anchor="nw")
        self.card_inner.bind("<Configure>", lambda _event: self.card_canvas.configure(scrollregion=self.card_canvas.bbox("all")))
        self.card_canvas.bind("<Configure>", self._resize_cards)

        pagination = ttk.Frame(body)
        pagination.grid(row=1, column=0, pady=(8, 0))
        self.previous_button = ttk.Button(pagination, text="前へ", command=lambda: self._change_page(-1))
        self.previous_button.pack(side="left")
        self.page_label = ttk.Label(pagination)
        self.page_label.pack(side="left", padx=12)
        self.next_button = ttk.Button(pagination, text="次へ", command=lambda: self._change_page(1))
        self.next_button.pack(side="left")

        details = ttk.LabelFrame(body, text="作品メモ", padding=10)
        details.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        details.columnconfigure(0, weight=1)
        self.detail_text = tk.Text(details, height=3, wrap="word", state="disabled", relief="flat", background=self.cget("background"))
        self.detail_text.grid(row=0, column=0, sticky="ew")

        footer = ttk.Frame(self, padding=(16, 0, 16, 14))
        footer.grid(row=3, column=0, sticky="ew")
        self.count_label = ttk.Label(footer, text="0 件")
        self.count_label.pack(side="left")
        ttk.Button(footer, text="削除", command=self.delete_game).pack(side="right", padx=(8, 0))
        ttk.Button(footer, text="編集", command=self.edit_game).pack(side="right", padx=(8, 0))
        csv_button = ttk.Menubutton(footer, text="CSV...")
        csv_menu = tk.Menu(csv_button, tearoff=False)
        csv_menu.add_command(label="CSV一括登録", command=self.import_csv)
        csv_menu.add_command(label="CSV再取り込み（発売元・発売年）", command=lambda: self.import_csv(update_existing=True))
        csv_menu.add_command(label="CSVエクスポート", command=self.export_csv)
        csv_menu.add_command(label="CSVテンプレート", command=self.export_csv_template)
        csv_button.configure(menu=csv_menu)
        csv_button.pack(side="right", padx=(8, 0))
        data_button = ttk.Menubutton(footer, text="データ...")
        data_menu = tk.Menu(data_button, tearoff=False)
        data_menu.add_command(label="バックアップを作成", command=self.backup_database)
        data_menu.add_command(label="バックアップから復元", command=self.restore_database)
        data_button.configure(menu=data_menu)
        data_button.pack(side="right", padx=(8, 0))
        ttk.Button(footer, text="ゲームを追加", command=self.add_game).pack(side="right")
        self.bind("<Control-n>", lambda _event: self.add_game())
        self.bind("<Control-f>", lambda _event: search.focus_set())

    def refresh(self, reset_page: bool = False) -> None:
        selected = self.tree.selection()[0] if self.tree.selection() else None
        self.tree.delete(*self.tree.get_children())
        rows = self._visible_games()
        page_count = (len(rows) + self.PAGE_SIZE - 1) // self.PAGE_SIZE
        previous_page = self.current_page
        if reset_page:
            self.current_page = 0
        self.current_page = min(max(self.current_page, 0), max(page_count - 1, 0))
        start = self.current_page * self.PAGE_SIZE
        self.page_games = rows[start:start + self.PAGE_SIZE]
        for game in self.page_games:
            self.tree.insert("", "end", iid=str(game["id"]), values=tuple(game[c[0]] or "" for c in self.COLUMNS))
        if self.view_var.get() == "cards":
            self._render_cards(self.page_games)
        self.count_label.configure(text=f"{len(rows)} 件")
        self.page_label.configure(text=f"{self.current_page + 1 if page_count else 0} / {page_count} ページ")
        self.previous_button.configure(state="normal" if self.current_page > 0 else "disabled")
        self.next_button.configure(state="normal" if self.current_page + 1 < page_count else "disabled")
        if reset_page or self.current_page != previous_page:
            self.tree.yview_moveto(0)
            self.card_canvas.yview_moveto(0)
        if selected and self.tree.exists(selected):
            self.tree.selection_set(selected)
        else:
            self._set_detail("")

    def _change_page(self, offset: int) -> None:
        self.current_page += offset
        self.tree.yview_moveto(0)
        self.card_canvas.yview_moveto(0)
        self.refresh()

    def _visible_games(self) -> list[sqlite3.Row]:
        rows = self.db.list_games(
            self.search_committed,
            "" if self.genre_filter.get() == "すべて" else self.genre_filter.get(),
            "" if self.year_filter.get() == "すべて" else self.year_filter.get(),
            "" if self.platform_filter.get() == "すべて" else self.platform_filter.get(),
        )
        self._update_year_filter()
        populated = [game for game in rows if (game[self.sort_key] or "").strip()]
        empty = [game for game in rows if not (game[self.sort_key] or "").strip()]
        populated.sort(key=lambda game: self._sort_value(self.sort_key, game[self.sort_key]), reverse=self.sort_reverse)
        return populated + empty

    def run_search(self) -> None:
        self.search_committed = self.search_var.get().strip()
        self.refresh(reset_page=True)

    @staticmethod
    def _sort_value(key: str, value: str):
        value = (value or "").strip()
        if key in ("release_year", "reader_race_rank") and value.isdecimal():
            return (0, int(value))
        if key == "reader_race_score":
            try:
                return (0, Decimal(value))
            except Exception:
                pass
        return (1, value.casefold())

    def sort_by(self, key: str) -> None:
        if key == "image_path":
            return
        if self.sort_key == key:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_key = key
            self.sort_reverse = False
        for column, label, _width in self.COLUMNS:
            heading = label
            if column == self.sort_key:
                heading += " ▼" if self.sort_reverse else " ▲"
            self.tree.heading(column, text=heading)
        self.refresh(reset_page=True)

    def choose_columns(self) -> None:
        dialog = tk.Toplevel(self)
        dialog.title("表示する列")
        dialog.transient(self)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=16)
        frame.grid(sticky="nsew")
        ttk.Label(frame, text="一覧に表示する項目を選択してください").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        variables: dict[str, tk.BooleanVar] = {}
        labels = {key: label for key, label, _width in self.COLUMNS}
        for index, key in enumerate(self.available_columns):
            variable = tk.BooleanVar(value=key in self.visible_columns)
            variables[key] = variable
            ttk.Checkbutton(frame, text=labels[key], variable=variable).grid(
                row=1 + index // 2, column=index % 2, sticky="w", padx=(0, 18), pady=3
            )

        def apply() -> None:
            selected = tuple(key for key in self.available_columns if variables[key].get())
            if not selected:
                messagebox.showwarning("列を選択", "少なくとも1つの列を選択してください。", parent=dialog)
                return
            self.visible_columns = selected
            self.tree.configure(displaycolumns=selected)
            self.db.set_setting("visible_columns", json.dumps(selected, ensure_ascii=False))
            dialog.destroy()

        buttons = ttk.Frame(frame)
        buttons.grid(row=1 + (len(self.available_columns) + 1) // 2, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text="キャンセル", command=dialog.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(buttons, text="適用", command=apply).pack(side="right")
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.wait_visibility()
        dialog.geometry(f"+{self.winfo_rootx() + 150}+{self.winfo_rooty() + 100}")

    def _update_year_filter(self) -> None:
        current = self.year_filter.get()
        years = [row[0] for row in self.db.connection.execute(
            "SELECT DISTINCT release_year FROM games WHERE release_year <> ''"
        )]
        years.sort(key=lambda year: (0, int(year)) if year.isdecimal() else (1, year.casefold()))
        choices = ("すべて", *years)
        self.year_combo.configure(values=choices)
        if current not in choices:
            self.year_filter.set("すべて")

    def _switch_view(self) -> None:
        if self.view_var.get() == "cards":
            self.tree.grid_remove()
            self.tree_scroll.grid_remove()
            self.results.rowconfigure(0, weight=1)
            self.card_canvas.grid(row=0, column=0, sticky="nsew")
            self.card_scroll.grid(row=0, column=1, sticky="ns")
            self._render_cards(self.page_games)
        else:
            self.card_canvas.grid_remove()
            self.card_scroll.grid_remove()
            self.tree.grid()
            self.tree_scroll.grid()
            self._clear_cards()

    def _clear_cards(self) -> None:
        for child in self.card_inner.winfo_children():
            child.destroy()
        self.image_refs.clear()
        self.card_columns = 0

    def _resize_cards(self, event: tk.Event) -> None:
        self.card_canvas.itemconfigure(self.card_window, width=event.width)
        self._layout_cards(event.width)

    def _layout_cards(self, width: int) -> None:
        columns = max(1, min(4, width // 210))
        if columns == self.card_columns:
            return
        self.card_columns = columns
        for column in range(4):
            self.card_inner.columnconfigure(column, weight=1 if column < columns else 0)
        for index, card in enumerate(self.card_inner.winfo_children()):
            card.grid_configure(row=index // columns, column=index % columns)

    def _render_cards(self, games: list[sqlite3.Row]) -> None:
        self._clear_cards()
        for game in games:
            card = ttk.Frame(self.card_inner, relief="ridge", padding=8)
            card.grid(sticky="nsew", padx=6, pady=6)
            image = self._load_thumbnail(game["image_path"] or "")
            if image:
                image_label = ttk.Label(card, image=image)
                image_label.image = image
                self.image_refs.append(image)
            else:
                image_label = ttk.Label(card, text="画像なし", anchor="center", width=24, padding=18)
            image_label.pack(fill="x", pady=(0, 6))
            title_label = ttk.Label(card, text=game["title"], font=("Yu Gothic UI", 10, "bold"), wraplength=185, justify="center")
            title_label.pack(fill="x")
            subtitle = " / ".join(x for x in (game["title_en"], game["release_year"]) if x)
            if subtitle:
                ttk.Label(card, text=subtitle, wraplength=185, justify="center").pack(fill="x", pady=(2, 0))
            if game["platform"]:
                ttk.Label(card, text=game["platform"], wraplength=185, justify="center").pack(fill="x", pady=(2, 0))
            race = "  ".join(x for x in (
                f"順位 {game['reader_race_rank']}位" if game["reader_race_rank"] else "",
                f"平均 {game['reader_race_score']}" if game["reader_race_score"] else "",
            ) if x)
            if race:
                ttk.Label(card, text=race, justify="center").pack(fill="x", pady=(4, 0))
            for widget in (card, *card.winfo_children()):
                widget.bind("<Button-1>", lambda _event, gid=str(game["id"]): self._select_game(gid))
        self._layout_cards(self.card_canvas.winfo_width())

    @staticmethod
    def _load_thumbnail(path: str) -> tk.PhotoImage | None:
        if not path or not Path(path).is_file():
            return None
        try:
            if Image is not None:
                with Image.open(path) as source:
                    source.thumbnail((180, 180))
                    return ImageTk.PhotoImage(source.copy())
            image = tk.PhotoImage(file=path)
            factor = max(1, (max(image.width(), image.height()) + 179) // 180)
            return image.subsample(factor, factor)
        except Exception:
            return None

    def _select_game(self, game_id: str) -> None:
        if self.tree.exists(game_id):
            self.tree.selection_set(game_id)
            self.tree.focus(game_id)
            self.show_details()

    def _selected_game(self) -> sqlite3.Row | None:
        selection = self.tree.selection()
        if not selection:
            return None
        return self.db.connection.execute("SELECT * FROM games WHERE id = ?", (int(selection[0]),)).fetchone()

    def _set_detail(self, text: str) -> None:
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        self.detail_text.insert("1.0", text)
        self.detail_text.configure(state="disabled")

    def show_details(self) -> None:
        game = self._selected_game()
        if game:
            self._set_detail(game["notes"] or "メモはありません。")

    def add_game(self) -> None:
        dialog = GameDialog(self)
        if dialog.result:
            self.db.save(dialog.result)
            self.refresh()

    def backup_database(self) -> None:
        path = filedialog.asksaveasfilename(
            parent=self,
            title="バックアップの保存先を選択",
            defaultextension=".db",
            initialfile=f"game_catalog_backup_{datetime.now():%Y%m%d_%H%M%S}.db",
            filetypes=[("データベースファイル", "*.db")],
        )
        if not path:
            return
        try:
            self.db.backup_to(Path(path))
        except (OSError, sqlite3.Error, ValueError) as error:
            messagebox.showerror("バックアップエラー", f"バックアップを作成できませんでした。\n{error}", parent=self)
            return
        messagebox.showinfo(
            "バックアップ完了",
            "ゲーム情報と表示設定を保存しました。\n画像ファイルは含まれないため、別途保存してください。",
            parent=self,
        )

    def restore_database(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="復元するバックアップを選択",
            filetypes=[("データベースファイル", "*.db"), ("すべてのファイル", "*.*")],
        )
        if not path:
            return
        if not messagebox.askyesno(
            "復元の確認",
            "現在のゲーム情報と表示設定がバックアップの内容に置き換わります。復元しますか？\n\n"
            "画像ファイルは復元されません。現在のデータが必要な場合は先にバックアップしてください。",
            parent=self,
        ):
            return
        try:
            self.db.restore_from(Path(path))
        except (OSError, sqlite3.Error, ValueError) as error:
            messagebox.showerror("復元エラー", f"バックアップを復元できませんでした。\n{error}", parent=self)
            return
        self.visible_columns = self._load_visible_columns()
        self.tree.configure(displaycolumns=self.visible_columns)
        selection = self.tree.selection()
        if selection:
            self.tree.selection_remove(*selection)
        self.search_var.set("")
        self.search_committed = ""
        self.genre_filter.set("すべて")
        self.platform_filter.set("すべて")
        self.year_filter.set("すべて")
        self.refresh(reset_page=True)
        messagebox.showinfo(
            "復元完了",
            "ゲーム情報と表示設定を復元しました。\n画像を表示するには、元のパスに画像ファイルが必要です。",
            parent=self,
        )

    def export_csv_template(self) -> None:
        path = filedialog.asksaveasfilename(
            parent=self,
            title="CSVテンプレートを保存",
            defaultextension=".csv",
            initialfile="game_catalog_template.csv",
            filetypes=[("CSVファイル", "*.csv")],
        )
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as file:
                writer = csv.writer(file)
                writer.writerow([label for _key, label in CSV_FIELDS])
                writer.writerow(["サンプルタイトル", "Sample Game", "メガドライブ", "セガ", "1990", "日本", "", "ACT", "1", "6.2934", "", "サンプル行。登録前に削除してください"])
            messagebox.showinfo("保存しました", "CSVテンプレートを保存しました。サンプル行を置き換えてご利用ください。", parent=self)
        except OSError as error:
            messagebox.showerror("保存できません", str(error), parent=self)

    def export_csv(self) -> None:
        path = filedialog.asksaveasfilename(
            parent=self,
            title="CSVをエクスポート",
            defaultextension=".csv",
            initialfile="game_catalog_export.csv",
            filetypes=[("CSVファイル", "*.csv")],
        )
        if not path:
            return
        games = self._visible_games()
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as file:
                writer = csv.DictWriter(file, fieldnames=[label for _key, label in CSV_FIELDS])
                writer.writeheader()
                for game in games:
                    writer.writerow({
                        label: game[key] or ""
                        for key, label in CSV_FIELDS
                    })
        except (OSError, csv.Error) as error:
            messagebox.showerror("保存できません", f"CSVを保存できませんでした。\n{error}", parent=self)
            return
        messagebox.showinfo("エクスポートしました", f"{len(games)}件をCSVに保存しました。", parent=self)

    def import_csv(self, update_existing: bool = False) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="登録するCSVを選択",
            filetypes=[("CSVファイル", "*.csv"), ("すべてのファイル", "*.*")],
        )
        if not path:
            return
        try:
            try:
                with open(path, "r", newline="", encoding="utf-8-sig") as file:
                    reader = csv.DictReader(file)
                    rows = list(reader)
                    headers = reader.fieldnames or []
            except UnicodeDecodeError:
                with open(path, "r", newline="", encoding="cp932") as file:
                    reader = csv.DictReader(file)
                    rows = list(reader)
                    headers = reader.fieldnames or []
        except (OSError, csv.Error) as error:
            messagebox.showerror("読み込みエラー", f"CSVを読み込めませんでした。\n{error}", parent=self)
            return

        key_by_header = {key: key for key, _label in CSV_FIELDS}
        key_by_header.update({label: key for key, label in CSV_FIELDS})
        header_map = {key_by_header.get((header or "").strip()): header for header in headers}
        if "title" not in header_map:
            messagebox.showerror("CSV形式を確認", "CSVに「タイトル」または title 列が必要です。テンプレートを使ってください。", parent=self)
            return
        if update_existing and ("platform" not in header_map or not {"publisher", "release_year"} & header_map.keys()):
            messagebox.showerror(
                "CSV形式を確認",
                "再取り込みには「機種」列と、「発売元」または「発売年」列が必要です。",
                parent=self,
            )
            return

        games: list[dict[str, str]] = []
        game_lines: list[int] = []
        errors: list[str] = []
        for line, row in enumerate(rows, start=2):
            if not any(isinstance(value, str) and value.strip() for value in row.values()):
                continue
            game = {
                key: (row.get(header).strip() if isinstance(row.get(header), str) else "")
                for key, header in header_map.items()
                if key
            }
            for key, _label in CSV_FIELDS:
                game.setdefault(key, "")
            if not game["title"]:
                errors.append(f"{line}行目: タイトルが空です")
                continue
            if update_existing and not game["platform"]:
                errors.append(f"{line}行目: 機種が空です")
                continue
            if game["platform"] and game["platform"] not in PLATFORM_OPTIONS:
                errors.append(f"{line}行目: 機種「{game['platform']}」は選択肢にありません")
                continue
            if not update_existing:
                error = validate_csv_game(game)
                if error:
                    errors.append(f"{line}行目: {error}")
                    continue
            image_path = game["image_path"]
            if image_path and not Path(image_path).is_absolute():
                game["image_path"] = str((Path(path).resolve().parent / image_path).resolve())
            games.append(game)
            game_lines.append(line)

        if errors:
            preview = "\n".join(errors[:10])
            suffix = f"\nほか{len(errors) - 10}件" if len(errors) > 10 else ""
            messagebox.showerror(
                "CSVの内容を確認",
                f"入力エラーが{len(errors)}件あります。1件も登録していません。\n\n{preview}{suffix}",
                parent=self,
            )
            return
        if not games:
            messagebox.showinfo("登録対象なし", "CSVに登録できるデータ行がありません。", parent=self)
            return
        if update_existing:
            confirmation = (
                f"{len(games)}件を再取り込みしますか？\n\n"
                "タイトルと機種が一致する作品は、空でない発売元・発売年だけを更新します。"
                "一致しない作品は新規登録します。"
            )
        else:
            confirmation = f"{len(games)}件をカタログに追加しますか？"
        if not messagebox.askyesno("取り込みの確認", confirmation, parent=self):
            return
        try:
            if update_existing:
                updated, inserted, unchanged = self.db.update_or_insert_many(list(zip(game_lines, games)))
            else:
                self.db.insert_many(games)
        except (sqlite3.Error, ValueError) as error:
            messagebox.showerror("登録エラー", f"CSVを取り込めませんでした。変更はありません。\n{error}", parent=self)
            return
        self.refresh()
        if update_existing:
            result = f"更新: {updated}件\n新規登録: {inserted}件\n更新項目なし: {unchanged}件"
        else:
            result = f"{len(games)}件を登録しました。"
        messagebox.showinfo("取り込みました", result, parent=self)

    def edit_game(self) -> None:
        game = self._selected_game()
        if not game:
            return
        dialog = GameDialog(self, game)
        if dialog.result:
            self.db.save(dialog.result, game["id"])
            self.refresh()

    def delete_game(self) -> None:
        game = self._selected_game()
        if game and messagebox.askyesno("削除の確認", f"「{game['title']}」を削除しますか？", parent=self):
            self.db.delete(game["id"])
            self.refresh()

    def _close(self) -> None:
        self.db.connection.close()
        self.destroy()


if __name__ == "__main__":
    GameCatalogApp().mainloop()
