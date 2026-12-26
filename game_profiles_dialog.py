#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""游戏关联对话框：设置哪个程序在前台时自动使用哪个预设。"""

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout,
    QHeaderView, QInputDialog, QLabel, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout
)

import silent_ui
from window_utils import list_windowed_programs


class GameProfilesDialog(QDialog):
    """编辑"程序 → 预设"的对应关系。

    修改只保存在对话框内，点击"确定"后由调用方通过 profiles() 和 only_show_in_games() 读取。
    """

    def __init__(self, profiles, only_show, presets, current_preset, translate, parent=None):
        super().__init__(parent)
        self.t = translate
        self._presets = list(presets)
        self._current_preset = current_preset

        self.setWindowTitle(self.t("game_profiles_title"))
        self.setModal(True)
        self.resize(460, 340)

        layout = QVBoxLayout(self)
        hint = QLabel(self.t("game_profiles_hint"))
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels([self.t("game_program"), self.t("game_preset")])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        layout.addWidget(self.table)

        button_row = QHBoxLayout()
        self.add_running_button = QPushButton(self.t("game_add_running"))
        self.add_running_button.clicked.connect(self._add_running_program)
        self.add_file_button = QPushButton(self.t("game_add_file"))
        self.add_file_button.clicked.connect(self._add_program_file)
        self.remove_button = QPushButton(self.t("game_remove"))
        self.remove_button.clicked.connect(self._remove_selected)
        for button in (self.add_running_button, self.add_file_button, self.remove_button):
            button_row.addWidget(button)
        button_row.addStretch()
        layout.addLayout(button_row)

        self.only_show_checkbox = QCheckBox(self.t("game_only_show"))
        self.only_show_checkbox.setToolTip(self.t("game_only_show_hint"))
        self.only_show_checkbox.setChecked(only_show)
        layout.addWidget(self.only_show_checkbox)

        buttons = QDialogButtonBox()
        buttons.addButton(self.t("ok"), QDialogButtonBox.AcceptRole)
        buttons.addButton(self.t("cancel"), QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        for exe, preset in sorted(profiles.items()):
            self.add_program(exe, preset)

    def _row_of(self, exe):
        for row in range(self.table.rowCount()):
            if self.table.item(row, 0).text() == exe:
                return row
        return -1

    def add_program(self, exe, preset=None):
        """添加一个程序（已存在时只选中它），默认关联当前预设。"""
        exe = exe.lower()
        row = self._row_of(exe)
        if row < 0:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(exe))
            combo = QComboBox()
            combo.addItems(self._presets)
            preset = preset or self._current_preset
            if combo.findText(preset) < 0:
                # 关联的预设已被删除或不在当前预设目录：仍显示原名，避免悄悄改成别的预设
                combo.addItem(preset)
            combo.setCurrentText(preset)
            self.table.setCellWidget(row, 1, combo)
        self.table.selectRow(row)

    def _add_running_program(self):
        programs = [(exe, title) for exe, title in list_windowed_programs() if self._row_of(exe) < 0]
        if not programs:
            silent_ui.information(self, self.windowTitle(), self.t("game_no_running"))
            return
        labels = [f"{exe}  —  {title[:50]}" for exe, title in programs]
        label, ok = QInputDialog.getItem(self, self.t("game_add_running"), self.t("game_pick_running"),
                                         labels, 0, False)
        if ok and label in labels:
            self.add_program(programs[labels.index(label)][0])

    def _add_program_file(self):
        path, _ = QFileDialog.getOpenFileName(self, self.t("game_add_file"), "", "Programs (*.exe)")
        if path:
            self.add_program(os.path.basename(path))

    def _remove_selected(self):
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Delete and self.table.hasFocus():
            self._remove_selected()
            return
        super().keyPressEvent(event)

    def profiles(self):
        """当前表格内容：{程序文件名: 预设名}。"""
        return {self.table.item(row, 0).text(): self.table.cellWidget(row, 1).currentText()
                for row in range(self.table.rowCount())}

    def only_show_in_games(self):
        return self.only_show_checkbox.isChecked()
