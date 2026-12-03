"""PERSIST application themes inspired by familiar editor colour schemes."""

THEMES = {
    "Dark+": {
        "window": "#1e1e1e",
        "panel": "#252526",
        "panel_alt": "#2d2d30",
        "input": "#3c3c3c",
        "border": "#454545",
        "text": "#d4d4d4",
        "muted": "#9da0a5",
        "accent": "#007acc",
        "accent_hover": "#168bd2",
        "selection": "#264f78",
        "plot": "#1e1e1e",
        "grid_alpha": 0.22,
        "current": "#4ec9b0",
        "average": "#dcdcaa",
        "status_bg": "#263b4d",
        "status_fg": "#d7eaf7",
    },
    "Light+": {
        # Warm, low-glare editor-like light theme; deliberately not pure white.
        "window": "#e9edf2",
        "panel": "#f1f3f6",
        "panel_alt": "#e2e7ed",
        "input": "#f7f8fa",
        "border": "#c5cdd6",
        "text": "#28313b",
        "muted": "#687583",
        "accent": "#176b9a",
        "accent_hover": "#0f5b87",
        "selection": "#c8dff0",
        "plot": "#f4f6f8",
        "grid_alpha": 0.18,
        "current": "#087f70",
        "average": "#b36b16",
        "status_bg": "#d8e7ef",
        "status_fg": "#24485e",
    },
    "Solarized Dark": {
        "window": "#002b36",
        "panel": "#073642",
        "panel_alt": "#0b3b48",
        "input": "#073642",
        "border": "#28545e",
        "text": "#eee8d5",
        "muted": "#93a1a1",
        "accent": "#268bd2",
        "accent_hover": "#3a9ce0",
        "selection": "#164b5a",
        "plot": "#002b36",
        "grid_alpha": 0.24,
        "current": "#2aa198",
        "average": "#b58900",
        "status_bg": "#164653",
        "status_fg": "#eee8d5",
    },
    "Monokai": {
        "window": "#272822",
        "panel": "#2e2f28",
        "panel_alt": "#3a3b32",
        "input": "#414239",
        "border": "#55564a",
        "text": "#f8f8f2",
        "muted": "#b5b5a8",
        "accent": "#a6e22e",
        "accent_hover": "#b8ef43",
        "selection": "#49483e",
        "plot": "#272822",
        "grid_alpha": 0.22,
        "current": "#66d9ef",
        "average": "#fd971f",
        "status_bg": "#414b2b",
        "status_fg": "#e6f5c8",
    },
    "Quiet Light": {
        "window": "#f0f1ed",
        "panel": "#f7f8f4",
        "panel_alt": "#e8ebe5",
        "input": "#fbfcf9",
        "border": "#cbd1c7",
        "text": "#333a32",
        "muted": "#737d70",
        "accent": "#407a52",
        "accent_hover": "#326743",
        "selection": "#d6e5d4",
        "plot": "#f7f8f4",
        "grid_alpha": 0.18,
        "current": "#287a65",
        "average": "#a45d20",
        "status_bg": "#dce9d9",
        "status_fg": "#31543a",
    },
}


def stylesheet_for(theme_name):
    c = THEMES.get(theme_name, THEMES["Dark+"])
    return f"""
        QWidget {{
            background-color: {c['window']};
            color: {c['text']};
            font-family: "Segoe UI", "Arial", sans-serif;
            font-size: 11pt;
        }}
        QMainWindow, QDialog {{ background-color: {c['window']}; }}
        QMenuBar {{
            background: {c['panel']};
            color: {c['text']};
            padding: 3px;
        }}
        QMenuBar::item:selected, QMenu::item:selected {{
            background: {c['selection']};
        }}
        QMenu {{
            background: {c['panel']};
            color: {c['text']};
            border: 1px solid {c['border']};
        }}
        QGroupBox {{
            background: {c['panel']};
            border: 1px solid {c['border']};
            border-radius: 8px;
            margin-top: 10px;
            padding: 6px;
            font-weight: 600;
        }}
        QGroupBox::title {{
            subcontrol-origin: margin;
            left: 10px;
            padding: 2px 6px;
        }}
        QLabel {{
            padding: 2px 7px;
        }}
        QLineEdit, QComboBox, QDoubleSpinBox {{
            background: {c['input']};
            color: {c['text']};
            border: 1px solid {c['border']};
            border-radius: 5px;
            padding: 3px 9px;
            min-height: 28px;
        }}
        QComboBox::drop-down {{
            width: 26px;
            border-left: 1px solid {c['border']};
        }}
        QComboBox QAbstractItemView {{
            padding: 4px;
            selection-background-color: {c['selection']};
        }}
        QComboBox QAbstractItemView::item {{
            min-height: 28px;
            padding: 5px 8px;
        }}
        QPushButton {{
            background: {c['panel_alt']};
            color: {c['text']};
            border: 1px solid {c['border']};
            border-radius: 6px;
            padding: 5px 12px;
            min-height: 32px;
            text-align: center;
        }}
        QPushButton:hover {{
            border-color: {c['accent']};
            background: {c['selection']};
        }}
        QPushButton:disabled {{ color: {c['muted']}; }}
        QCheckBox {{
            spacing: 9px;
            padding: 2px 7px;
            min-height: 24px;
        }}
        QTabWidget::pane {{
            border: 1px solid {c['border']};
            border-radius: 5px;
            background: {c['panel']};
        }}
        QTabBar::tab {{
            background: {c['panel_alt']};
            color: {c['text']};
            border: 1px solid {c['border']};
            padding: 7px 14px;
            margin-right: 2px;
        }}
        QTabBar::tab:selected {{
            background: {c['panel']};
            border-bottom-color: {c['panel']};
        }}
        QProgressBar {{
            border: 1px solid {c['border']};
            border-radius: 4px;
            text-align: center;
            background: {c['input']};
            min-height: 24px;
        }}
        QProgressBar::chunk {{
            background: {c['current']};
            border-radius: 3px;
        }}
        QStatusBar {{ background: {c['panel']}; }}
        QToolTip {{
            background: {c['panel_alt']};
            color: {c['text']};
            border: 1px solid {c['border']};
        }}
    """


def apply_theme(app, graph, current_curve, average_curve, status_label, theme_name):
    c = THEMES.get(theme_name, THEMES["Dark+"])
    app.setStyleSheet(stylesheet_for(theme_name))
    graph.setBackground(c["plot"])
    graph.showGrid(x=True, y=True, alpha=c["grid_alpha"])
    import pyqtgraph as pg
    current_curve.setPen(pg.mkPen(c["current"], width=2))
    average_curve.setPen(pg.mkPen(c["average"], width=2))
    status_label.setStyleSheet(
        f"padding: 9px 12px; border-radius: 6px; "
        f"background: {c['status_bg']}; color: {c['status_fg']};"
    )
