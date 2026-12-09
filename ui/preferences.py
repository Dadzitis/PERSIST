from ui.themes import THEMES

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QFormLayout, QComboBox, QLabel,
    QDialogButtonBox, QCheckBox
)


class PreferencesDialog(QDialog):
    def __init__(self, current_theme, debug_console_enabled=False,
                 additional_hardware_enabled=False, parent=None):
        super().__init__(parent)
        self.setWindowTitle("PERSIST Preferences")
        self.setModal(True)
        self.setMinimumWidth(340)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.theme_choice = QComboBox()
        self.theme_choice.addItems(list(THEMES.keys()))
        self.theme_choice.setCurrentText(current_theme)
        form.addRow("Application theme", self.theme_choice)
        layout.addLayout(form)

        self.debug_console_choice = QCheckBox("Enable debug console")
        self.debug_console_choice.setChecked(debug_console_enabled)
        layout.addWidget(self.debug_console_choice)

        self.additional_hardware_choice = QCheckBox(
            "Enable additional hardware connections"
        )
        self.additional_hardware_choice.setChecked(additional_hardware_enabled)
        layout.addWidget(self.additional_hardware_choice)

        note = QLabel(
            "Choose an editor-inspired colour scheme. Light+ and Quiet Light "
            "use softer backgrounds to reduce glare."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: palette(mid); font-size: 10px;")
        layout.addWidget(note)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Apply |
            QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(
            self.accept
        )
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def selected_theme(self):
        return self.theme_choice.currentText()

    def debug_console_enabled(self):
        return self.debug_console_choice.isChecked()

    def additional_hardware_enabled(self):
        return self.additional_hardware_choice.isChecked()
