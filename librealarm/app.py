from __future__ import annotations

import queue
import threading
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from tkinter import messagebox, ttk

try:
    import keyring
except ImportError:
    keyring = None

from .config import AppSettings, SettingsStore
from .llu_service import LibreLinkUpService
from .models import ConnectionState, DataEvent, DataSnapshot, MMOL_PER_MGDL, Reading
from .notifications import show_alert
from .paths import DATABASE_PATH
from .storage import ReadingStore

APP_NAME = "LibreAlarm"
KEYRING_SERVICE = "LibreAlarm LibreLinkUp"

BG = "#0c111b"
PANEL = "#111a28"
CARD = "#151f2f"
CARD_HOVER = "#1c2a3d"
BORDER = "#273448"
TEXT = "#eef3fa"
MUTED = "#91a0b5"
ACCENT = "#61d6c3"
BLUE = "#77a9ff"
AMBER = "#ffc766"
RED = "#ff7b82"

REGIONS = {
    "EU": "Европа",
    "EU2": "Европа 2",
    "US": "США",
    "RU": "Россия",
    "AU": "Австралия",
    "CA": "Канада",
    "DE": "Германия",
    "FR": "Франция",
    "AE": "ОАЭ",
    "AP": "Азия и Тихоокеанский регион",
    "JP": "Япония",
    "LA": "Латинская Америка",
}
REGION_LABELS = {f"{code} — {label}": code for code, label in REGIONS.items()}
TREND_LABELS = {
    0: ("?", "Направление неизвестно"),
    1: ("↓", "Быстро снижается"),
    2: ("↘", "Снижается"),
    3: ("→", "Стабильно"),
    4: ("↗", "Растёт"),
    5: ("↑", "Быстро растёт"),
}


class LibreAlarmApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("LibreAlarm — монитор LibreLinkUp")
        self.root.geometry("1120x760")
        self.root.minsize(940, 650)
        self.root.configure(bg=BG)

        self.settings_store = SettingsStore()
        self.settings = self.settings_store.load()
        self.reading_store = ReadingStore()
        self.service = LibreLinkUpService()
        self.jobs: queue.Queue[tuple[str, bool, object, object]] = queue.Queue()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="librealarm")
        self.busy = False
        self.poll_after_id: str | None = None
        self.snapshot: DataSnapshot | None = None
        self.latest_history: tuple[Reading, ...] = self.reading_store.recent_hours(12)
        self.patient_by_label: dict[str, str] = {}
        self.last_alert_state: str | None = None
        self.last_page = "overview"
        self._closing = False

        self._configure_theme()
        self._build_shell()
        self._build_overview()
        self._build_history()
        self._build_events()
        self._build_settings()
        self.show_page("overview")
        self._refresh_history_table()
        self._draw_chart()

        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self.root.after(150, self._drain_jobs)
        self.root.after(500, self._resume_saved_connection)

    def _configure_theme(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Treeview",
            background=CARD,
            fieldbackground=CARD,
            foreground=TEXT,
            rowheight=31,
            borderwidth=0,
            font=("Segoe UI", 10),
        )
        style.configure(
            "Treeview.Heading",
            background=PANEL,
            foreground=MUTED,
            relief="flat",
            font=("Segoe UI Semibold", 9),
        )
        style.map("Treeview", background=[("selected", "#284463")])
        style.configure(
            "TCombobox",
            fieldbackground="#0e1724",
            background="#0e1724",
            foreground=TEXT,
            arrowcolor=ACCENT,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            padding=8,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", "#0e1724")],
            foreground=[("readonly", TEXT)],
        )

    def _build_shell(self) -> None:
        shell = tk.Frame(self.root, bg=BG)
        shell.pack(fill="both", expand=True)
        self.sidebar = tk.Frame(shell, bg=PANEL, width=220)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        brand = tk.Frame(self.sidebar, bg=PANEL)
        brand.pack(fill="x", padx=22, pady=(27, 35))
        tk.Label(
            brand,
            text="◉",
            bg=PANEL,
            fg=ACCENT,
            font=("Segoe UI Semibold", 27),
        ).pack(side="left", padx=(0, 10))
        brand_text = tk.Frame(brand, bg=PANEL)
        brand_text.pack(side="left")
        tk.Label(
            brand_text,
            text="LibreAlarm",
            bg=PANEL,
            fg=TEXT,
            font=("Segoe UI Semibold", 16),
        ).pack(anchor="w")
        tk.Label(
            brand_text,
            text="DESKTOP · V1",
            bg=PANEL,
            fg=MUTED,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w", pady=(2, 0))

        self.nav_buttons: dict[str, tk.Button] = {}
        for key, label in (
            ("overview", "◉   Обзор"),
            ("history", "▤   История"),
            ("events", "✎   Журнал событий"),
            ("settings", "⚙   Настройки"),
        ):
            button = tk.Button(
                self.sidebar,
                text=label,
                anchor="w",
                padx=20,
                pady=12,
                bd=0,
                relief="flat",
                bg=PANEL,
                fg=MUTED,
                activebackground=CARD_HOVER,
                activeforeground=TEXT,
                font=("Segoe UI Semibold", 10),
                cursor="hand2",
                command=lambda page=key: self.show_page(page),
            )
            button.pack(fill="x", padx=12, pady=3)
            self.nav_buttons[key] = button

        bottom = tk.Frame(self.sidebar, bg=PANEL)
        bottom.pack(side="bottom", fill="x", padx=21, pady=20)
        tk.Label(
            bottom,
            text="Источник данных",
            bg=PANEL,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(anchor="w")
        tk.Label(
            bottom,
            text="LibreLinkUp · облако",
            bg=PANEL,
            fg=TEXT,
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(4, 0))

        self.content = tk.Frame(shell, bg=BG)
        self.content.pack(side="left", fill="both", expand=True)
        self.pages: dict[str, tk.Frame] = {}

    def _build_overview(self) -> None:
        page = tk.Frame(self.content, bg=BG)
        self.pages["overview"] = page
        self._page_header(page, "Обзор", "Текущие данные LibreLinkUp и состояние связи")

        status_row = tk.Frame(page, bg=BG)
        status_row.pack(fill="x", padx=30, pady=(6, 18))
        self.status_dot = tk.Label(
            status_row, text="●", bg=BG, fg=MUTED, font=("Segoe UI", 10)
        )
        self.status_dot.pack(side="left")
        self.connection_status = tk.Label(
            status_row,
            text="Не подключено",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI Semibold", 10),
        )
        self.connection_status.pack(side="left", padx=(7, 0))
        self.patient_status = tk.Label(
            status_row, text="", bg=BG, fg=MUTED, font=("Segoe UI", 9)
        )
        self.patient_status.pack(side="right")

        cards = tk.Frame(page, bg=BG)
        cards.pack(fill="x", padx=30)
        cards.grid_columnconfigure(0, weight=3, uniform="topcards")
        cards.grid_columnconfigure(1, weight=2, uniform="topcards")

        glucose_card = self._card(cards)
        glucose_card.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        tk.Label(
            glucose_card,
            text="ТЕКУЩЕЕ ПОКАЗАНИЕ",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI Semibold", 9),
        ).pack(anchor="w", padx=22, pady=(19, 0))
        value_line = tk.Frame(glucose_card, bg=CARD)
        value_line.pack(anchor="w", padx=20, pady=(8, 0))
        self.glucose_value = tk.Label(
            value_line,
            text="—",
            bg=CARD,
            fg=TEXT,
            font=("Segoe UI Semibold", 55),
        )
        self.glucose_value.pack(side="left")
        self.glucose_unit = tk.Label(
            value_line,
            text="ммоль/л",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 12),
        )
        self.glucose_unit.pack(side="left", padx=(10, 0), pady=(21, 0))
        self.trend_value = tk.Label(
            value_line,
            text="?",
            bg=CARD,
            fg=ACCENT,
            font=("Segoe UI Semibold", 37),
        )
        self.trend_value.pack(side="left", padx=(20, 0), pady=(7, 0))
        self.trend_caption = tk.Label(
            glucose_card,
            text="Ожидает подключения",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 10),
        )
        self.trend_caption.pack(anchor="w", padx=22, pady=(0, 18))

        info_card = self._card(cards)
        info_card.grid(row=0, column=1, sticky="nsew")
        tk.Label(
            info_card,
            text="ОБНОВЛЕНИЕ ДАННЫХ",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI Semibold", 9),
        ).pack(anchor="w", padx=19, pady=(19, 0))
        self.source_time = tk.Label(
            info_card,
            text="Нет данных",
            bg=CARD,
            fg=TEXT,
            font=("Segoe UI Semibold", 16),
        )
        self.source_time.pack(anchor="w", padx=19, pady=(11, 0))
        self.fetch_time = tk.Label(
            info_card,
            text="Подключите аккаунт в настройках",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 9),
            wraplength=265,
            justify="left",
        )
        self.fetch_time.pack(anchor="w", padx=19, pady=(6, 18))

        chart_card = self._card(page)
        chart_card.pack(fill="both", expand=True, padx=30, pady=(16, 0))
        chart_head = tk.Frame(chart_card, bg=CARD)
        chart_head.pack(fill="x", padx=19, pady=(17, 7))
        tk.Label(
            chart_head,
            text="График за последние 12 часов",
            bg=CARD,
            fg=TEXT,
            font=("Segoe UI Semibold", 12),
        ).pack(side="left")
        tk.Label(
            chart_head,
            text="История загружается из LibreLinkUp",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(side="right")
        self.chart = tk.Canvas(
            chart_card,
            bg=CARD,
            highlightthickness=0,
            height=270,
        )
        self.chart.pack(fill="both", expand=True, padx=14, pady=(0, 13))
        self.chart.bind("<Configure>", lambda _event: self._draw_chart())

        note = tk.Label(
            page,
            text="LibreAlarm показывает облачные данные. Из-за передачи через LibreLinkUp возможна задержка.",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
            anchor="w",
        )
        note.pack(fill="x", padx=32, pady=(12, 14))

    def _build_history(self) -> None:
        page = tk.Frame(self.content, bg=BG)
        self.pages["history"] = page
        header = self._page_header(page, "История", "Локальная история показаний, полученных приложением")
        self.history_refresh_button = self._button(
            header,
            "Обновить список",
            self._refresh_history_table,
            secondary=True,
        )
        self.history_refresh_button.pack(side="right", padx=30, pady=(22, 0))

        card = self._card(page)
        card.pack(fill="both", expand=True, padx=30, pady=(6, 14))
        columns = ("time", "value", "trend")
        self.history_tree = ttk.Treeview(
            card,
            columns=columns,
            show="headings",
            selectmode="browse",
        )
        self.history_tree.heading("time", text="ВРЕМЯ ПОЛУЧЕНИЯ ПОКАЗАНИЯ")
        self.history_tree.heading("value", text="ГЛЮКОЗА")
        self.history_tree.heading("trend", text="ТРЕНД")
        self.history_tree.column("time", width=320, anchor="w")
        self.history_tree.column("value", width=180, anchor="w")
        self.history_tree.column("trend", width=240, anchor="w")
        self.history_tree.pack(fill="both", expand=True, padx=14, pady=14)
        self.history_empty = tk.Label(
            card,
            text="История появится после подключения к LibreLinkUp.",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 10),
        )
        self.history_footer = tk.Label(
            page,
            text=f"Данные хранятся локально: {DATABASE_PATH}",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 8),
            anchor="w",
        )
        self.history_footer.pack(fill="x", padx=32, pady=(0, 14))

    def _build_settings(self) -> None:
        page = tk.Frame(self.content, bg=BG)
        self.pages["settings"] = page
        self._page_header(page, "Настройки", "Подключение и правила уведомлений")

        container = tk.Frame(page, bg=BG)
        container.pack(fill="both", expand=True, padx=30, pady=(2, 16))
        container.grid_columnconfigure(0, weight=3, uniform="settings")
        container.grid_columnconfigure(1, weight=2, uniform="settings")

        account_card = self._card(container)
        account_card.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self._section_title(account_card, "Аккаунт LibreLinkUp", "Используйте аккаунт подписчика LibreLinkUp.")
        self.email_var = tk.StringVar(value=self.settings.email)
        self.password_var = tk.StringVar()
        self.region_var = tk.StringVar(value=self._region_label(self.settings.region))
        self.patient_var = tk.StringVar()
        self.remember_password_var = tk.BooleanVar(value=self._has_saved_password())

        self._field_label(account_card, "Электронная почта")
        self.email_entry = self._entry(account_card, self.email_var)
        self.email_entry.pack(fill="x", padx=20, pady=(5, 14))
        self._field_label(account_card, "Пароль")
        self.password_entry = self._entry(account_card, self.password_var, show="●")
        self.password_entry.pack(fill="x", padx=20, pady=(5, 11))
        remember = tk.Checkbutton(
            account_card,
            text="Запомнить пароль в хранилище учётных данных Windows",
            variable=self.remember_password_var,
            bg=CARD,
            fg=MUTED,
            selectcolor="#0e1724",
            activebackground=CARD,
            activeforeground=TEXT,
            font=("Segoe UI", 9),
            anchor="w",
        )
        remember.pack(fill="x", padx=17, pady=(0, 14))

        self._field_label(account_card, "Регион аккаунта")
        self.region_combo = ttk.Combobox(
            account_card,
            textvariable=self.region_var,
            values=list(REGION_LABELS),
            state="readonly",
        )
        self.region_combo.pack(fill="x", padx=20, pady=(5, 14))

        self._field_label(account_card, "Пациент / подключение")
        self.patient_combo = ttk.Combobox(
            account_card,
            textvariable=self.patient_var,
            values=(),
            state="readonly",
        )
        self.patient_combo.pack(fill="x", padx=20, pady=(5, 7))
        self.patient_combo.bind("<<ComboboxSelected>>", self._on_patient_selected)
        self.patient_hint = tk.Label(
            account_card,
            text="При нескольких подключениях выберите нужного пациента после авторизации.",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 8),
            wraplength=395,
            justify="left",
        )
        self.patient_hint.pack(anchor="w", padx=20, pady=(0, 14))

        self.connect_button = self._button(
            account_card,
            "Подключиться и сохранить",
            self._connect_from_settings,
            primary=True,
        )
        self.connect_button.pack(fill="x", padx=20, pady=(0, 20))

        rules_card = self._card(container)
        rules_card.grid(row=0, column=1, sticky="nsew")
        self._section_title(rules_card, "Оповещения", "Пороговые уведомления Windows")
        unit_row = tk.Frame(rules_card, bg=CARD)
        unit_row.pack(fill="x", padx=20, pady=(5, 13))
        self.unit_var = tk.StringVar(value=self.settings.unit)
        for text, value in (("ммоль/л", "mmol/L"), ("мг/дл", "mg/dL")):
            tk.Radiobutton(
                unit_row,
                text=text,
                variable=self.unit_var,
                value=value,
                command=self._on_unit_changed,
                bg=CARD,
                fg=TEXT,
                selectcolor="#0e1724",
                activebackground=CARD,
                activeforeground=TEXT,
                font=("Segoe UI", 9),
            ).pack(side="left", padx=(0, 12))

        self.low_threshold_var = tk.StringVar(
            value=self._threshold_display(self.settings.low_threshold_mg_dl)
        )
        self.high_threshold_var = tk.StringVar(
            value=self._threshold_display(self.settings.high_threshold_mg_dl)
        )
        self._field_label(rules_card, "Оповестить, если ниже")
        self.low_threshold_entry = self._entry(rules_card, self.low_threshold_var)
        self.low_threshold_entry.pack(fill="x", padx=20, pady=(5, 12))
        self._field_label(rules_card, "Оповестить, если выше")
        self.high_threshold_entry = self._entry(rules_card, self.high_threshold_var)
        self.high_threshold_entry.pack(fill="x", padx=20, pady=(5, 12))
        self._field_label(rules_card, "Проверять данные каждые")
        self.interval_var = tk.StringVar(value=str(self.settings.poll_interval_minutes))
        self.interval_combo = ttk.Combobox(
            rules_card,
            textvariable=self.interval_var,
            values=("1", "5", "10", "15", "30"),
            state="readonly",
        )
        self.interval_combo.pack(fill="x", padx=20, pady=(5, 13))

        self._info_box(
            rules_card,
            "Оставьте порог пустым, чтобы отключить соответствующее уведомление. Пороговые значения укажите по вашему плану наблюдения. LibreAlarm не заменяет штатные тревоги сенсора.",
        ).pack(fill="x", padx=20, pady=(3, 10))
        self._info_box(
            rules_card,
            "Пароль при желании сохраняется в хранилище учётных данных Windows; в файле настроек он не записывается.",
        ).pack(fill="x", padx=20, pady=(0, 12))

        self.settings_note = tk.Label(
            page,
            text="Данные LibreLinkUp передаются через облако и могут приходить с задержкой. Используется неофициальный API-клиент.",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
            anchor="w",
            wraplength=780,
            justify="left",
        )
        self.settings_note.pack(fill="x", padx=32, pady=(0, 12))

    def _build_events(self) -> None:
        page = tk.Frame(self.content, bg=BG)
        self.pages["events"] = page
        header = self._page_header(
            page,
            "Журнал событий",
            "Записи для будущей персональной оценки динамики",
        )
        self.add_event_button = self._button(
            header,
            "+  Добавить событие",
            self._open_event_dialog,
            primary=True,
        )
        self.add_event_button.pack(side="right", padx=30, pady=(22, 0))

        note = self._info_box(
            page,
            "Записывайте время еды, углеводы в граммах и ХЕ, фактически введённый инсулин и активность. Значения можно оставить пустыми. Приложение не рассчитывает дозу.",
        )
        note.pack(fill="x", padx=30, pady=(0, 14))

        card = self._card(page)
        card.pack(fill="both", expand=True, padx=30, pady=(0, 15))
        columns = ("time", "category", "details", "carbs", "insulin")
        self.events_tree = ttk.Treeview(card, columns=columns, show="headings", selectmode="browse")
        for column, title in (
            ("time", "ВРЕМЯ"),
            ("category", "ТИП"),
            ("details", "ОПИСАНИЕ"),
            ("carbs", "УГЛЕВОДЫ"),
            ("insulin", "УЖЕ ВВЕДЕНО"),
        ):
            self.events_tree.heading(column, text=title)
        self.events_tree.column("time", width=155, anchor="w")
        self.events_tree.column("category", width=115, anchor="w")
        self.events_tree.column("details", width=270, anchor="w")
        self.events_tree.column("carbs", width=165, anchor="w")
        self.events_tree.column("insulin", width=190, anchor="w")
        self.events_tree.pack(fill="both", expand=True, padx=14, pady=14)
        self.events_empty = tk.Label(
            card,
            text="Пока нет записей. Журнал поможет собрать данные для проверки будущего прогноза.",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 10),
        )
        self.events_empty.place(relx=0.5, rely=0.55, anchor="center")
        self._refresh_events_table()

    def _open_event_dialog(self) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title("Добавить событие")
        dialog.configure(bg=CARD)
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.resizable(False, False)
        dialog.geometry("470x590")

        category_var = tk.StringVar(value="Еда")
        time_var = tk.StringVar(value=datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"))
        details_var = tk.StringVar()
        carbs_var = tk.StringVar()
        he_var = tk.StringVar()
        insulin_var = tk.StringVar()
        insulin_name_var = tk.StringVar()

        self._section_title(dialog, "Новое событие", "Локальная запись, без отправки данных в облако")
        self._field_label(dialog, "Категория")
        category_combo = ttk.Combobox(
            dialog,
            textvariable=category_var,
            values=("Еда", "Инсулин", "Активность", "Сон", "Самочувствие", "Другое"),
            state="readonly",
        )
        category_combo.pack(fill="x", padx=20, pady=(5, 12))
        self._field_label(dialog, "Дата и время (ГГГГ-ММ-ДД ЧЧ:ММ)")
        self._entry(dialog, time_var).pack(fill="x", padx=20, pady=(5, 12))
        self._field_label(dialog, "Описание / блюдо / заметка")
        self._entry(dialog, details_var).pack(fill="x", padx=20, pady=(5, 12))

        amount_row = tk.Frame(dialog, bg=CARD)
        amount_row.pack(fill="x", padx=20, pady=(0, 12))
        amount_row.grid_columnconfigure(0, weight=1)
        amount_row.grid_columnconfigure(1, weight=1)
        amount_labels = (("Углеводы, г", carbs_var, 0), ("ХЕ", he_var, 1))
        for label, variable, column in amount_labels:
            cell = tk.Frame(amount_row, bg=CARD)
            cell.grid(row=0, column=column, sticky="ew", padx=(0, 8) if column == 0 else (8, 0))
            self._field_label(cell, label)
            self._entry(cell, variable).pack(fill="x", padx=0, pady=(5, 0))

        self._field_label(dialog, "Уже введённый инсулин, ЕД")
        self._entry(dialog, insulin_var).pack(fill="x", padx=20, pady=(5, 12))
        self._field_label(dialog, "Название инсулина (необязательно)")
        self._entry(dialog, insulin_name_var).pack(fill="x", padx=20, pady=(5, 12))

        tk.Label(
            dialog,
            text="Вносите только уже случившиеся события. Не используйте журнал для выбора дозы.",
            bg=CARD,
            fg=AMBER,
            font=("Segoe UI", 8),
            wraplength=410,
            justify="left",
        ).pack(anchor="w", padx=20, pady=(0, 14))

        buttons = tk.Frame(dialog, bg=CARD)
        buttons.pack(fill="x", padx=20, pady=(0, 18))
        self._button(buttons, "Отмена", dialog.destroy, secondary=True).pack(side="right")

        def save_event() -> None:
            try:
                occurred_at = datetime.strptime(time_var.get().strip(), "%Y-%m-%d %H:%M").astimezone()
                carbohydrates = self._optional_positive_number(carbs_var.get(), "Углеводы")
                bread_units = self._optional_positive_number(he_var.get(), "ХЕ")
                insulin_units = self._optional_positive_number(insulin_var.get(), "Инсулин")
            except ValueError as exc:
                messagebox.showwarning("Проверьте запись", str(exc), parent=dialog)
                return
            details = details_var.get().strip()
            if not details and not any(value is not None for value in (carbohydrates, bread_units, insulin_units)):
                messagebox.showwarning("Пустая запись", "Добавьте описание или одно из числовых значений.", parent=dialog)
                return
            self.reading_store.save_event(
                DataEvent(
                    occurred_at=occurred_at,
                    category=category_var.get(),
                    details=details,
                    carbohydrates_g=carbohydrates,
                    bread_units=bread_units,
                    insulin_units=insulin_units,
                    insulin_name=insulin_name_var.get().strip(),
                )
            )
            dialog.destroy()
            self._refresh_events_table()

        self._button(buttons, "Сохранить событие", save_event, primary=True).pack(side="right", padx=(0, 8))

    @staticmethod
    def _optional_positive_number(raw: str, label: str) -> float | None:
        raw = raw.strip().replace(",", ".")
        if not raw:
            return None
        value = float(raw)
        if value <= 0:
            raise ValueError(f"{label}: укажите положительное значение или оставьте поле пустым.")
        return value

    def _refresh_events_table(self) -> None:
        if not hasattr(self, "events_tree"):
            return
        for item in self.events_tree.get_children():
            self.events_tree.delete(item)
        events = self.reading_store.recent_events(250)
        for event in events:
            carbs = []
            if event.carbohydrates_g is not None:
                carbs.append(f"{event.carbohydrates_g:g} г")
            if event.bread_units is not None:
                carbs.append(f"{event.bread_units:g} ХЕ")
            insulin = ""
            if event.insulin_units is not None:
                insulin = f"{event.insulin_units:g} ЕД"
                if event.insulin_name:
                    insulin += f" · {event.insulin_name}"
            self.events_tree.insert(
                "",
                "end",
                values=(
                    self._format_time(event.occurred_at),
                    event.category,
                    event.details or "—",
                    " · ".join(carbs) or "—",
                    insulin or "—",
                ),
            )
        if events:
            self.events_empty.place_forget()
        else:
            self.events_empty.place(relx=0.5, rely=0.55, anchor="center")

    def _page_header(self, parent: tk.Frame, title: str, subtitle: str) -> tk.Frame:
        header = tk.Frame(parent, bg=BG)
        header.pack(fill="x", padx=30, pady=(25, 16))
        title_box = tk.Frame(header, bg=BG)
        title_box.pack(side="left")
        tk.Label(
            title_box,
            text=title,
            bg=BG,
            fg=TEXT,
            font=("Segoe UI Semibold", 23),
        ).pack(anchor="w")
        tk.Label(
            title_box,
            text=subtitle,
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 10),
        ).pack(anchor="w", pady=(4, 0))
        if title == "Обзор":
            self.refresh_button = self._button(
                header, "↻  Обновить", self._refresh_now, secondary=True
            )
            self.refresh_button.pack(side="right", pady=(4, 0))
        return header

    @staticmethod
    def _card(parent: tk.Widget) -> tk.Frame:
        return tk.Frame(
            parent,
            bg=CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
            bd=0,
        )

    @staticmethod
    def _button(
        parent: tk.Widget,
        text: str,
        command,
        *,
        primary: bool = False,
        secondary: bool = False,
    ) -> tk.Button:
        bg = ACCENT if primary else CARD_HOVER if secondary else PANEL
        fg = "#071512" if primary else TEXT
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=ACCENT if primary else "#26364b",
            activeforeground="#071512" if primary else TEXT,
            relief="flat",
            bd=0,
            padx=15,
            pady=9,
            cursor="hand2",
            font=("Segoe UI Semibold", 9),
        )

    @staticmethod
    def _section_title(parent: tk.Frame, title: str, subtitle: str) -> None:
        tk.Label(
            parent,
            text=title,
            bg=CARD,
            fg=TEXT,
            font=("Segoe UI Semibold", 13),
        ).pack(anchor="w", padx=20, pady=(19, 3))
        tk.Label(
            parent,
            text=subtitle,
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(anchor="w", padx=20, pady=(0, 11))

    @staticmethod
    def _field_label(parent: tk.Frame, text: str) -> None:
        tk.Label(
            parent,
            text=text,
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI Semibold", 9),
        ).pack(anchor="w", padx=20)

    @staticmethod
    def _entry(parent: tk.Frame, variable: tk.StringVar, **kwargs) -> tk.Entry:
        return tk.Entry(
            parent,
            textvariable=variable,
            bg="#0e1724",
            fg=TEXT,
            insertbackground=TEXT,
            selectbackground="#284463",
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
            font=("Segoe UI", 10),
            **kwargs,
        )

    @staticmethod
    def _info_box(parent: tk.Frame, text: str) -> tk.Frame:
        box = tk.Frame(parent, bg="#101a27", highlightbackground=BORDER, highlightthickness=1)
        tk.Label(
            box,
            text=text,
            bg="#101a27",
            fg=MUTED,
            font=("Segoe UI", 8),
            justify="left",
            wraplength=295,
        ).pack(fill="x", padx=11, pady=10)
        return box

    def show_page(self, page: str) -> None:
        for frame in self.pages.values():
            frame.pack_forget()
        self.pages[page].pack(fill="both", expand=True)
        for key, button in self.nav_buttons.items():
            selected = key == page
            button.configure(
                bg="#203449" if selected else PANEL,
                fg=ACCENT if selected else MUTED,
            )
        self.last_page = page
        if page == "overview":
            self._draw_chart()
        if page == "history":
            self._refresh_history_table()
        if page == "events":
            self._refresh_events_table()

    def _connect_from_settings(self) -> None:
        email = self.email_var.get().strip()
        region = REGION_LABELS.get(self.region_var.get())
        if not email:
            messagebox.showwarning("LibreAlarm", "Введите электронную почту LibreLinkUp.", parent=self.root)
            self.email_entry.focus_set()
            return
        if not region:
            messagebox.showwarning("LibreAlarm", "Выберите регион аккаунта.", parent=self.root)
            return

        try:
            low = self._parse_threshold(self.low_threshold_var.get())
            high = self._parse_threshold(self.high_threshold_var.get())
            interval = int(self.interval_var.get())
            if low is not None and high is not None and low >= high:
                raise ValueError("Нижний порог должен быть меньше верхнего.")
        except ValueError as exc:
            messagebox.showwarning("Проверьте настройки", str(exc), parent=self.root)
            return

        password = self.password_var.get()
        remember_password = self.remember_password_var.get()
        if password and remember_password:
            try:
                if keyring is None:
                    raise RuntimeError("пакет keyring не установлен")
                keyring.set_password(KEYRING_SERVICE, email, password)
            except Exception as exc:
                messagebox.showwarning(
                    "Пароль не сохранён",
                    f"Подключение продолжится, но пароль не удалось записать в хранилище Windows.\n\n{exc}",
                    parent=self.root,
                )
        elif not remember_password:
            self._delete_saved_password(email)

        patient_id = self.patient_by_label.get(self.patient_var.get(), self.settings.patient_id)
        self.settings = AppSettings(
            email=email,
            region=region,
            patient_id=patient_id,
            unit=self.unit_var.get(),
            poll_interval_minutes=interval,
            low_threshold_mg_dl=self._display_to_mg_dl(low),
            high_threshold_mg_dl=self._display_to_mg_dl(high),
        )
        self.settings_store.save(self.settings)
        self.password_var.set("")

        if not password and self.service.is_connected and self.service.email == email and self.service.region == region:
            self._submit("refresh", self.service.refresh)
            return
        if not password:
            password = self._get_saved_password(email) or ""
        if not password:
            messagebox.showwarning(
                "Нужен пароль",
                "Введите пароль или отметьте сохранение в хранилище Windows.",
                parent=self.root,
            )
            self.password_entry.focus_set()
            return

        self._submit(
            "connect",
            lambda: self.service.connect(email, password, region, patient_id),
        )

    def _on_patient_selected(self, _event=None) -> None:
        patient_id = self.patient_by_label.get(self.patient_var.get())
        if not patient_id or not self.service.is_connected or self.busy:
            return
        self.settings.patient_id = patient_id
        self.settings_store.save(self.settings)
        self._submit("select_patient", lambda: self.service.select_patient(patient_id))

    def _on_unit_changed(self) -> None:
        self.settings.unit = self.unit_var.get()
        self.low_threshold_var.set(self._threshold_display(self.settings.low_threshold_mg_dl))
        self.high_threshold_var.set(self._threshold_display(self.settings.high_threshold_mg_dl))
        self.settings_store.save(self.settings)
        self._render_latest()
        self._draw_chart()
        self._refresh_history_table()

    def _refresh_now(self) -> None:
        if not self.service.is_connected:
            self.show_page("settings")
            self._set_status("Подключите аккаунт LibreLinkUp в настройках.", warning=True)
            return
        self._submit("refresh", self.service.refresh)

    def _resume_saved_connection(self) -> None:
        email = self.settings.email.strip()
        if not email:
            return
        password = self._get_saved_password(email)
        if not password:
            return
        self._submit(
            "connect",
            lambda: self.service.connect(
                email,
                password,
                self.settings.region,
                self.settings.patient_id,
            ),
        )

    def _submit(self, kind: str, work) -> None:
        if self.busy or self._closing:
            return
        self.busy = True
        self._set_status("Получаю данные…", warning=False, pending=True)
        self.refresh_button.configure(state="disabled")
        self.connect_button.configure(state="disabled")

        def run() -> None:
            try:
                self.jobs.put((kind, True, work(), None))
            except Exception as exc:
                self.jobs.put((kind, False, (type(exc).__name__, str(exc)), None))

        self.executor.submit(run)

    def _drain_jobs(self) -> None:
        if self._closing:
            return
        try:
            while True:
                kind, ok, payload, _meta = self.jobs.get_nowait()
                self.busy = False
                self.refresh_button.configure(state="normal")
                self.connect_button.configure(state="normal")
                if not ok:
                    name, detail = payload  # type: ignore[misc]
                    self._set_status(f"Ошибка: {detail or name}", warning=True)
                    self.fetch_time.configure(text=f"Не удалось обновить данные · {name}")
                    self._start_poll_timer()
                    continue

                if kind == "connect":
                    state, snapshot = payload  # type: ignore[misc]
                    self._apply_connection_state(state)
                    if snapshot is not None:
                        self._apply_snapshot(snapshot)
                    else:
                        self._set_status("Выберите подключение в настройках.", warning=True)
                        self.fetch_time.configure(text="Найдено несколько подключений — выберите пациента на вкладке «Настройки».")
                else:
                    self._apply_snapshot(payload)  # type: ignore[arg-type]
                self._start_poll_timer()
        except queue.Empty:
            pass
        self.root.after(150, self._drain_jobs)

    def _apply_connection_state(self, state: ConnectionState) -> None:
        self.settings.region = state.region
        self.region_var.set(self._region_label(state.region))
        self.patient_by_label = {option.label: option.identifier for option in state.patients}
        labels = list(self.patient_by_label)
        self.patient_combo.configure(values=labels)
        if state.selected_patient_id:
            selected_label = next(
                (label for label, identifier in self.patient_by_label.items() if identifier == state.selected_patient_id),
                "",
            )
            self.patient_var.set(selected_label)
            self.settings.patient_id = state.selected_patient_id
            self.patient_combo.configure(state="readonly")
        else:
            self.patient_var.set("")
            self.patient_combo.configure(state="readonly" if labels else "disabled")
        self.settings_store.save(self.settings)
        if state.patient_name:
            self.patient_status.configure(text=f"Подключение: {state.patient_name}", fg=MUTED)
        elif len(labels) > 1:
            self.patient_status.configure(text="Выберите подключение в настройках", fg=AMBER)
        self._set_status("Связь с LibreLinkUp установлена.", warning=False)

    def _apply_snapshot(self, snapshot: DataSnapshot) -> None:
        self.snapshot = snapshot
        self.reading_store.save(list(snapshot.history) + [snapshot.latest])
        self.latest_history = self.reading_store.recent_hours(12)
        self.settings.patient_id = snapshot.patient_id
        self.settings_store.save(self.settings)
        self.patient_status.configure(text=f"Подключение: {snapshot.patient_name}", fg=MUTED)
        self._set_status("Данные обновлены", warning=False)
        self.source_time.configure(text=self._format_time(snapshot.latest.timestamp))
        self.fetch_time.configure(
            text=f"Проверено приложением: {snapshot.fetched_at.astimezone().strftime('%H:%M:%S')}"
        )
        self._render_latest()
        self._draw_chart()
        self._refresh_history_table()
        self._check_alert(snapshot.latest)

    def _render_latest(self) -> None:
        if self.snapshot is None:
            self.glucose_unit.configure(text="ммоль/л" if self.settings.unit == "mmol/L" else "мг/дл")
            return
        reading = self.snapshot.latest
        value = reading.in_unit(self.settings.unit)
        self.glucose_value.configure(text=self._format_value(value, self.settings.unit))
        self.glucose_unit.configure(text="ммоль/л" if self.settings.unit == "mmol/L" else "мг/дл")
        trend, description = TREND_LABELS.get(reading.trend, TREND_LABELS[0])
        self.trend_value.configure(text=trend)
        self.trend_caption.configure(text=f"{description} · показание от {self._format_time(reading.timestamp)}")
        self._set_status("Данные обновлены", warning=False)

    def _refresh_history_table(self) -> None:
        if not hasattr(self, "history_tree"):
            return
        for item in self.history_tree.get_children():
            self.history_tree.delete(item)
        readings = self.reading_store.recent(250)
        for reading in readings:
            value = self._format_value(reading.in_unit(self.settings.unit), self.settings.unit)
            arrow, description = TREND_LABELS.get(reading.trend, TREND_LABELS[0])
            self.history_tree.insert(
                "",
                "end",
                values=(self._format_time(reading.timestamp), f"{value} {self.settings.unit}", f"{arrow}  {description}" if reading.trend else "—"),
            )
        if readings:
            self.history_empty.place_forget()
        else:
            self.history_empty.place(relx=0.5, rely=0.55, anchor="center")

    def _draw_chart(self) -> None:
        if not hasattr(self, "chart"):
            return
        canvas = self.chart
        canvas.delete("all")
        width = max(canvas.winfo_width(), 360)
        height = max(canvas.winfo_height(), 220)
        left, right, top, bottom = 54, width - 18, 19, height - 31
        if len(self.latest_history) < 2:
            canvas.create_text(
                width / 2,
                height / 2,
                text="Подключите LibreLinkUp — график появится здесь",
                fill=MUTED,
                font=("Segoe UI", 10),
            )
            return

        values = [reading.in_unit(self.settings.unit) for reading in self.latest_history]
        minimum = min(values)
        maximum = max(values)
        spread = max(maximum - minimum, 1.0 if self.settings.unit == "mmol/L" else 18.0)
        y_min = max(0, minimum - spread * 0.22)
        y_max = maximum + spread * 0.22
        y_span = max(y_max - y_min, 1.0)

        for step in range(5):
            ratio = step / 4
            y = bottom - ratio * (bottom - top)
            value = y_min + ratio * y_span
            label = self._format_value(value, self.settings.unit)
            canvas.create_line(left, y, right, y, fill=BORDER, dash=(2, 4))
            canvas.create_text(
                left - 11,
                y,
                text=label,
                fill=MUTED,
                anchor="e",
                font=("Segoe UI", 8),
            )

        times = [reading.timestamp.timestamp() for reading in self.latest_history]
        x_min, x_max = min(times), max(times)
        x_span = max(x_max - x_min, 1)
        points: list[float] = []
        for reading, value, timestamp in zip(self.latest_history, values, times):
            x = left + (timestamp - x_min) / x_span * (right - left)
            y = bottom - (value - y_min) / y_span * (bottom - top)
            points.extend((x, y))
        if len(points) >= 4:
            canvas.create_line(*points, fill=ACCENT, width=2.5, smooth=True)
            canvas.create_oval(points[-2] - 4, points[-1] - 4, points[-2] + 4, points[-1] + 4, fill=ACCENT, outline=CARD)

        for ratio, label in ((0, self._format_time(self.latest_history[0].timestamp)), (1, self._format_time(self.latest_history[-1].timestamp))):
            x = left + ratio * (right - left)
            canvas.create_text(
                x,
                height - 9,
                text=label,
                fill=MUTED,
                anchor="center",
                font=("Segoe UI", 8),
            )

    def _check_alert(self, reading: Reading) -> None:
        state = None
        if self.settings.low_threshold_mg_dl is not None and reading.value_mg_dl < self.settings.low_threshold_mg_dl:
            state = "low"
        elif self.settings.high_threshold_mg_dl is not None and reading.value_mg_dl > self.settings.high_threshold_mg_dl:
            state = "high"
        if state and state != self.last_alert_state:
            title = "Ниже заданного порога" if state == "low" else "Выше заданного порога"
            message = "Проверьте актуальные данные и штатные уведомления Libre."
            if not show_alert(title, message):
                try:
                    self.root.bell()
                except tk.TclError:
                    pass
        self.last_alert_state = state

    def _start_poll_timer(self) -> None:
        if self.poll_after_id:
            try:
                self.root.after_cancel(self.poll_after_id)
            except tk.TclError:
                pass
            self.poll_after_id = None
        if self.service.is_connected and not self._closing:
            delay = max(1, self.settings.poll_interval_minutes) * 60_000
            self.poll_after_id = self.root.after(delay, self._poll)

    def _poll(self) -> None:
        self.poll_after_id = None
        if self.service.is_connected and not self.busy:
            self._submit("refresh", self.service.refresh)

    def _set_status(self, text: str, *, warning: bool, pending: bool = False) -> None:
        if not hasattr(self, "connection_status"):
            return
        color = AMBER if warning or pending else ACCENT if self.service.is_connected else MUTED
        self.connection_status.configure(text=text, fg=color)
        self.status_dot.configure(fg=color)

    def _parse_threshold(self, raw: str) -> float | None:
        raw = raw.strip().replace(",", ".")
        if not raw:
            return None
        value = float(raw)
        if value <= 0:
            raise ValueError("Порог должен быть положительным числом или пустым.")
        return value

    def _display_to_mg_dl(self, value: float | None) -> float | None:
        if value is None:
            return None
        return value / MMOL_PER_MGDL if self.unit_var.get() == "mmol/L" else value

    def _threshold_display(self, value_mg_dl: float | None) -> str:
        if value_mg_dl is None:
            return ""
        value = value_mg_dl * MMOL_PER_MGDL if self.settings.unit == "mmol/L" else value_mg_dl
        return self._format_value(value, self.settings.unit)

    @staticmethod
    def _format_value(value: float, unit: str) -> str:
        return f"{value:.1f}" if unit == "mmol/L" else f"{value:.0f}"

    @staticmethod
    def _format_time(value: datetime) -> str:
        local = value.astimezone() if value.tzinfo else value
        return local.strftime("%d.%m.%Y %H:%M")

    @staticmethod
    def _region_label(region: str) -> str:
        label = next((name for name, code in REGION_LABELS.items() if code == region), None)
        return label or REGION_LABELS["EU2 — Европа 2"]

    def _has_saved_password(self) -> bool:
        return bool(self.settings.email and self._get_saved_password(self.settings.email))

    @staticmethod
    def _get_saved_password(email: str) -> str | None:
        if keyring is None or not email:
            return None
        try:
            return keyring.get_password(KEYRING_SERVICE, email)
        except Exception:
            return None

    @staticmethod
    def _delete_saved_password(email: str) -> None:
        if keyring is None or not email:
            return
        try:
            keyring.delete_password(KEYRING_SERVICE, email)
        except Exception:
            pass

    def _close(self) -> None:
        self._closing = True
        if self.poll_after_id:
            try:
                self.root.after_cancel(self.poll_after_id)
            except tk.TclError:
                pass
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()


def run() -> None:
    root = tk.Tk()
    LibreAlarmApp(root)
    root.mainloop()
