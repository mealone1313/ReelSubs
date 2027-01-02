"""PySide6 desktop interface for ReelSubs."""

from __future__ import annotations

import os
import queue
import shutil
import subprocess
import threading
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Callable

import reelsubs_core
from setup_wizard import SetupWizardDialog
from PySide6.QtCore import (  # pyright: ignore[reportMissingImports]
    QEvent,
    QItemSelectionModel,
    QMimeData,
    QPoint,
    QRect,
    QSettings,
    QSize,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import (  # pyright: ignore[reportMissingImports]
    QCloseEvent,
    QColor,
    QDesktopServices,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QIcon,
    QMouseEvent,
    QPalette,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHeaderView,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListView,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QRubberBand,
    QTreeView,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)


def dropped_local_paths(mime_data: QMimeData) -> list[Path]:
    paths = []
    for url in mime_data.urls():
        if url.isLocalFile():
            local_file = url.toLocalFile()
            if local_file:
                paths.append(Path(local_file))
    return paths


def has_dropped_local_files(mime_data: QMimeData) -> bool:
    return any(url.isLocalFile() and url.toLocalFile() for url in mime_data.urls())


class MediaFileDialog(QFileDialog):
    THUMBNAIL_SIZES = (48, 64, 96, 128, 160)
    THUMBNAIL_LABELS = ("Smallest", "Small", "Medium", "Large", "Largest")
    THUMBNAIL_SETTING = "file-picker/thumbnail-size-index"
    MARQUEE_EDGE = 36
    MARQUEE_SCROLL_INTERVAL_MS = 35
    MARQUEE_MAX_SCROLL_STEP = 18

    def __init__(
        self,
        title: str,
        directory: str,
        name_filter: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent, title, directory, name_filter)
        self.setAcceptMode(QFileDialog.AcceptOpen)
        self.setFileMode(QFileDialog.ExistingFiles)
        self.setOption(QFileDialog.DontUseNativeDialog, True)
        self.setOption(QFileDialog.ReadOnly, True)
        colors = getattr(parent, "colors", reelsubs_core.LIGHT_COLORS)
        self._apply_theme(colors)

        self.file_view = next(
            (
                view
                for view in self.findChildren(QListView)
                if view.objectName() == "listView"
            ),
            None,
        )
        self._marquee_view = None
        self._marquee_press = None
        self._marquee_start = None
        self._marquee_initial_selection = []
        self._marquee_additive = False
        self._marquee = None
        self._marquee_cursor = None
        self._marquee_start_scroll = (0, 0)
        self._marquee_timer = QTimer(self)
        self._marquee_timer.setInterval(self.MARQUEE_SCROLL_INTERVAL_MS)
        self._marquee_timer.timeout.connect(self._autoscroll_marquee)
        for view in self._media_views():
            self._configure_file_view(view)
            viewport = view.viewport()
            viewport.installEventFilter(self)
        if self.file_view is not None:
            self._marquee = QRubberBand(
                QRubberBand.Rectangle, self.file_view.viewport()
            )

        toolbar = QWidget()
        toolbar.setObjectName("thumbnailToolbar")
        toolbar_layout = QHBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(8, 4, 8, 4)
        toolbar_layout.setSpacing(8)
        toolbar_layout.addWidget(QLabel("Thumbnail size"))

        self.thumbnail_decrease = QPushButton("−")
        self.thumbnail_decrease.setObjectName("thumbnailDecrease")
        self.thumbnail_decrease.setAccessibleName("Decrease thumbnail size")
        toolbar_layout.addWidget(self.thumbnail_decrease)

        self.thumbnail_size = QSlider(Qt.Horizontal)
        self.thumbnail_size.setObjectName("thumbnailSize")
        self.thumbnail_size.setRange(0, len(self.THUMBNAIL_SIZES) - 1)
        self.thumbnail_size.setPageStep(1)
        self.thumbnail_size.setTickInterval(1)
        self.thumbnail_size.setTickPosition(QSlider.TicksBelow)
        self.thumbnail_size.setAccessibleName("Thumbnail size")
        toolbar_layout.addWidget(self.thumbnail_size, 1)

        self.thumbnail_increase = QPushButton("+")
        self.thumbnail_increase.setObjectName("thumbnailIncrease")
        self.thumbnail_increase.setAccessibleName("Increase thumbnail size")
        toolbar_layout.addWidget(self.thumbnail_increase)

        self.thumbnail_size_label = QLabel()
        self.thumbnail_size_label.setMinimumWidth(72)
        toolbar_layout.addWidget(self.thumbnail_size_label)

        layout = self.layout()
        if isinstance(layout, QGridLayout):
            layout.addWidget(toolbar, layout.rowCount(), 0, 1, layout.columnCount())

        self.thumbnail_decrease.clicked.connect(
            lambda: self.thumbnail_size.setValue(self.thumbnail_size.value() - 1)
        )
        self.thumbnail_increase.clicked.connect(
            lambda: self.thumbnail_size.setValue(self.thumbnail_size.value() + 1)
        )
        self.thumbnail_size.valueChanged.connect(self._set_thumbnail_size)

        settings = QSettings("ReelSubs", "ReelSubs")
        stored_index = settings.value(self.THUMBNAIL_SETTING, 2)
        try:
            initial_index = int(stored_index)
        except (TypeError, ValueError):
            initial_index = 2
        self.thumbnail_size.setValue(
            max(0, min(initial_index, len(self.THUMBNAIL_SIZES) - 1))
        )
        self._set_thumbnail_size(self.thumbnail_size.value())

    def _apply_theme(self, colors: dict[str, str]) -> None:
        text = QColor(colors["text"])
        background = QColor(colors["background"])
        field = QColor(colors["field"])
        panel = QColor(colors["panel"])
        sidebar = QColor(colors["sidebar"])
        selection = QColor(colors["selection"])
        selected_text = QColor(colors["text_on_accent"])
        muted = QColor(colors["muted"])
        accent = QColor(colors["accent"])
        border = QColor(colors["border"])

        palette = self.palette()
        palette.setColor(QPalette.Window, background)
        palette.setColor(QPalette.Base, field)
        palette.setColor(QPalette.AlternateBase, panel)
        palette.setColor(QPalette.Text, text)
        palette.setColor(QPalette.WindowText, text)
        palette.setColor(QPalette.Button, sidebar)
        palette.setColor(QPalette.ButtonText, text)
        palette.setColor(QPalette.Highlight, selection)
        palette.setColor(QPalette.HighlightedText, selected_text)
        palette.setColor(QPalette.Link, accent)
        palette.setColor(QPalette.PlaceholderText, muted)
        palette.setColor(QPalette.Mid, border)
        palette.setColor(QPalette.Disabled, QPalette.Text, muted)
        palette.setColor(QPalette.Disabled, QPalette.ButtonText, muted)
        self.setPalette(palette)

        self.setStyleSheet(
            f"""
            QFileDialog {{
                background: {colors["background"]};
                color: {colors["text"]};
            }}
            QFileDialog QWidget {{
                color: {colors["text"]};
                font-family: "Liberation Sans";
            }}
            QFileDialog QLabel {{
                background: transparent;
                color: {colors["text"]};
            }}
            QFileDialog QFrame,
            QFileDialog QStackedWidget,
            QFileDialog QSplitter,
            QFileDialog QSplitter::handle {{
                background: {colors["background"]};
                border-color: {colors["border"]};
            }}
            QFileDialog QLineEdit,
            QFileDialog QComboBox {{
                background: {colors["field"]};
                border: 1px solid {colors["border"]};
                border-radius: 2px;
                color: {colors["text"]};
                padding: 6px;
                selection-background-color: {colors["selection"]};
                selection-color: {colors["text_on_accent"]};
            }}
            QFileDialog QAbstractItemView,
            QFileDialog QTableView,
            QFileDialog QTreeView,
            QFileDialog QListView {{
                background: {colors["field"]};
                alternate-background-color: {colors["panel"]};
                color: {colors["text"]};
                border: 1px solid {colors["border"]};
                outline: 0;
                selection-background-color: {colors["selection"]};
                selection-color: {colors["text_on_accent"]};
            }}
            QFileDialog QAbstractItemView::item,
            QFileDialog QListView::item,
            QFileDialog QTreeView::item {{
                color: {colors["text"]};
            }}
            QFileDialog QAbstractItemView::item:selected,
            QFileDialog QListView::item:selected,
            QFileDialog QTreeView::item:selected {{
                background: {colors["selection"]};
                color: {colors["text_on_accent"]};
            }}
            QFileDialog QComboBox QAbstractItemView,
            QFileDialog QComboBox QAbstractItemView::item {{
                background: {colors["field"]};
                color: {colors["text"]};
                selection-background-color: {colors["selection"]};
                selection-color: {colors["text_on_accent"]};
            }}
            QFileDialog QHeaderView,
            QFileDialog QHeaderView::section {{
                background: {colors["sidebar"]};
                color: {colors["text"]};
                border: 1px solid {colors["border"]};
                padding: 5px;
            }}
            QFileDialog QToolButton,
            QFileDialog QPushButton {{
                background: {colors["sidebar"]};
                border: 1px solid {colors["border"]};
                border-radius: 2px;
                color: {colors["text"]};
                padding: 5px 8px;
            }}
            QFileDialog QToolButton:hover,
            QFileDialog QPushButton:hover {{
                background: {colors["panel_accent"]};
            }}
            QFileDialog QToolButton:pressed,
            QFileDialog QPushButton:pressed {{
                background: {colors["selection"]};
                color: {colors["text_on_accent"]};
            }}
            QFileDialog QToolButton:disabled,
            QFileDialog QPushButton:disabled {{
                background: {colors["panel_accent"]};
                color: {colors["muted"]};
            }}
            QFileDialog QScrollBar {{
                background: {colors["field"]};
                border: 0;
            }}
            QFileDialog QScrollBar::handle {{
                background: {colors["border"]};
                min-width: 18px;
                min-height: 18px;
            }}
            QFileDialog QMenu {{
                background: {colors["panel"]};
                color: {colors["text"]};
                border: 1px solid {colors["border"]};
            }}
            QFileDialog QMenu::item:selected {{
                background: {colors["selection"]};
                color: {colors["text_on_accent"]};
            }}
            QFileDialog QWidget#thumbnailToolbar {{
                background: {colors["sidebar"]};
                border: 1px solid {colors["border"]};
            }}
            QFileDialog QPushButton#thumbnailDecrease,
            QFileDialog QPushButton#thumbnailIncrease {{
                min-width: 28px;
                max-width: 28px;
                padding: 4px;
            }}
            QFileDialog QSlider::groove:horizontal {{
                background: {colors["field"]};
                border: 1px solid {colors["border"]};
                height: 4px;
            }}
            QFileDialog QSlider::handle:horizontal {{
                background: {colors["accent"]};
                border: 1px solid {colors["accent"]};
                border-radius: 7px;
                margin: -6px 0;
                width: 14px;
            }}
            """
        )

    def _media_views(self) -> list[QListView | QTreeView]:
        views = [
            *self.findChildren(QListView),
            *self.findChildren(QTreeView),
        ]
        return [
            view for view in views if view.objectName() in ("listView", "treeView")
        ]

    def _configure_file_view(self, view: QListView | QTreeView) -> None:
        if isinstance(view, QListView):
            view.setViewMode(QListView.IconMode)
            view.setFlow(QListView.LeftToRight)
            view.setWrapping(True)
            view.setResizeMode(QListView.Adjust)
            view.setMovement(QListView.Static)
            view.setWordWrap(True)
            view.setTextElideMode(Qt.ElideMiddle)
            view.setSelectionBehavior(QAbstractItemView.SelectItems)
            view.setSpacing(8)
            view.setSelectionRectVisible(True)
        else:
            view.setSelectionBehavior(QAbstractItemView.SelectRows)
        view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        view.setDragEnabled(False)
        view.setDragDropMode(QAbstractItemView.NoDragDrop)

    def _view_for_viewport(self, viewport: QWidget) -> QListView | QTreeView | None:
        return next(
            (view for view in self._media_views() if view.viewport() is viewport),
            None,
        )

    def eventFilter(self, watched: Any, event: QEvent) -> bool:
        view = self._view_for_viewport(watched)
        if view is None:
            return super().eventFilter(watched, event)

        event_type = event.type()
        if event_type == QEvent.MouseButtonPress:
            mouse_event = event
            assert isinstance(mouse_event, QMouseEvent)
            if mouse_event.button() == Qt.LeftButton:
                self._marquee_view = view
                self._marquee_press = mouse_event.position().toPoint()
                self._marquee_cursor = self._marquee_press
                self._marquee_start_scroll = self._scroll_position()
                self._marquee_initial_selection = list(
                    view.selectionModel().selectedIndexes()
                )
                self._marquee_additive = bool(
                    mouse_event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier)
                )
                if not view.indexAt(self._marquee_press).isValid():
                    self._begin_marquee()
            return super().eventFilter(watched, event)

        if event_type == QEvent.MouseMove and self._marquee_view is not None:
            mouse_event = event
            assert isinstance(mouse_event, QMouseEvent)
            self._marquee_cursor = mouse_event.position().toPoint()
            if self._marquee_start is None:
                assert self._marquee_press is not None
                if (self._marquee_cursor - self._marquee_press).manhattanLength() < 5:
                    return super().eventFilter(watched, event)
                self._begin_marquee()
            rectangle = self._marquee_rectangle()
            assert self._marquee is not None
            self._marquee.setGeometry(rectangle)
            self._marquee.show()
            self._select_rectangle(rectangle)
            return True

        if (
            event_type == QEvent.MouseButtonRelease
            and self._marquee_view is not None
        ):
            mouse_event = event
            assert isinstance(mouse_event, QMouseEvent)
            if (
                mouse_event.button() == Qt.LeftButton
                and self._marquee_start is not None
            ):
                self._select_rectangle(
                    self._marquee_rectangle(mouse_event.position().toPoint())
                )
                self._marquee_timer.stop()
                self._marquee_view = None
                self._marquee_press = None
                self._marquee_start = None
                self._marquee_cursor = None
                self._marquee_initial_selection = []
                assert self._marquee is not None
                self._marquee.hide()
                return True
            self._marquee_timer.stop()
            self._marquee_view = None
            self._marquee_press = None
            self._marquee_start = None
            self._marquee_cursor = None
            self._marquee_initial_selection = []

        return super().eventFilter(watched, event)

    def _begin_marquee(self) -> None:
        assert self._marquee_view is not None
        assert self._marquee_press is not None
        self._marquee_start = self._marquee_press
        self._marquee_timer.start()
        if self._marquee is not None:
            self._marquee.setParent(self._marquee_view.viewport())
            self._marquee.hide()

    def _scroll_position(self) -> tuple[int, int]:
        view = self._marquee_view or self.file_view
        assert view is not None
        return (
            view.horizontalScrollBar().value(),
            view.verticalScrollBar().value(),
        )

    def _marquee_rectangle(self, cursor: QPoint | None = None) -> QRect:
        assert self._marquee_start is not None
        if cursor is None:
            cursor = self._marquee_cursor
        assert cursor is not None
        current_x, current_y = self._scroll_position()
        start_x, start_y = self._marquee_start_scroll
        start = self._marquee_start + QPoint(
            start_x - current_x,
            start_y - current_y,
        )
        return QRect(start, cursor).normalized()

    @staticmethod
    def _marquee_scroll_step(position: int, extent: int) -> int:
        edge = MediaFileDialog.MARQUEE_EDGE
        if position < edge:
            distance = max(0, position)
            return -max(
                1,
                round(
                    3
                    + (edge - distance)
                    / edge
                    * (MediaFileDialog.MARQUEE_MAX_SCROLL_STEP - 3)
                ),
            )
        if position > extent - edge:
            distance = min(edge, extent - position)
            return max(
                1,
                round(
                    3
                    + (edge - distance)
                    / edge
                    * (MediaFileDialog.MARQUEE_MAX_SCROLL_STEP - 3)
                ),
            )
        return 0

    def _autoscroll_marquee(self) -> None:
        if (
            self.file_view is None
            or self._marquee_view is None
            or self._marquee_start is None
            or self._marquee_cursor is None
        ):
            self._marquee_timer.stop()
            return

        view = self._marquee_view
        viewport = view.viewport()
        horizontal = view.horizontalScrollBar()
        vertical = view.verticalScrollBar()
        horizontal_step = self._marquee_scroll_step(
            self._marquee_cursor.x(), viewport.width()
        )
        vertical_step = self._marquee_scroll_step(
            self._marquee_cursor.y(), viewport.height()
        )
        previous = self._scroll_position()
        if horizontal_step:
            horizontal.setValue(horizontal.value() + horizontal_step)
        if vertical_step:
            vertical.setValue(vertical.value() + vertical_step)

        if previous != self._scroll_position():
            rectangle = self._marquee_rectangle()
            assert self._marquee is not None
            self._marquee.setGeometry(rectangle)
            self._marquee.show()
            self._select_rectangle(rectangle)

    def _select_rectangle(self, rectangle: QRect) -> None:
        view = self._marquee_view or self.file_view
        assert view is not None
        selection_model = view.selectionModel()
        selection_model.clearSelection()
        flags = QItemSelectionModel.Select | QItemSelectionModel.Rows
        if self._marquee_additive:
            for index in self._marquee_initial_selection:
                selection_model.select(index, flags)

        model = view.model()
        root_index = view.rootIndex()
        for row in range(model.rowCount(root_index)):
            index = model.index(row, 0, root_index)
            if view.visualRect(index).intersects(rectangle):
                selection_model.select(index, flags)

    def _set_thumbnail_size(self, index: int) -> None:
        index = max(0, min(index, len(self.THUMBNAIL_SIZES) - 1))
        pixels = self.THUMBNAIL_SIZES[index]
        if self.file_view is not None:
            self.file_view.setIconSize(QSize(pixels, pixels))
            self.file_view.setGridSize(QSize(pixels + 44, pixels + 62))
            self.file_view.viewport().update()
        self.thumbnail_size_label.setText(self.THUMBNAIL_LABELS[index])
        self.thumbnail_decrease.setEnabled(index > 0)
        self.thumbnail_increase.setEnabled(index < len(self.THUMBNAIL_SIZES) - 1)
        QSettings("ReelSubs", "ReelSubs").setValue(
            self.THUMBNAIL_SETTING, index
        )


class DropQueue(QFrame):
    def __init__(
        self, on_drop: Callable[[Iterable[Path]], None], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.on_drop = on_drop
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if has_dropped_local_files(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if has_dropped_local_files(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = dropped_local_paths(event.mimeData())
        if not paths:
            event.ignore()
            return
        self.on_drop(paths)
        event.acceptProposedAction()


class MediaQueue(QTreeWidget):
    def __init__(
        self, on_drop: Callable[[Iterable[Path]], None], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.on_drop = on_drop
        self.setColumnCount(2)
        self.setHeaderHidden(True)
        self.setRootIsDecorated(False)
        self.setSelectionMode(QTreeWidget.ExtendedSelection)
        self.setAlternatingRowColors(False)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DropOnly)
        self.setDefaultDropAction(Qt.CopyAction)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.Fixed)
        self.header().resizeSection(1, 105)

    def insert(self, index: Any, text: str) -> QTreeWidgetItem:
        del index
        item = QTreeWidgetItem([text, "READY"])
        self.addTopLevelItem(item)
        return item

    def size(self) -> int:
        return self.topLevelItemCount()

    def curselection(self) -> tuple[int, ...]:
        selected = {id(item) for item in self.selectedItems()}
        return tuple(
            index
            for index in range(self.topLevelItemCount())
            if id(self.topLevelItem(index)) in selected
        )

    def selection_set(self, index: int) -> None:
        item = self.topLevelItem(index)
        if item is not None:
            self.setCurrentItem(item)

    def delete(self, first: Any, last: Any | None = None) -> None:
        if last == "end":
            self.clear()
            return
        index = int(first)
        self.takeTopLevelItem(index)

    def get(self, index: int) -> str:
        return self.topLevelItem(index).text(0)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if has_dropped_local_files(event.mimeData()):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if has_dropped_local_files(event.mimeData()):
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        paths = dropped_local_paths(event.mimeData())
        if paths:
            self.on_drop(paths)
            event.acceptProposedAction()
            return
        super().dropEvent(event)


class ReelSubsApp(QMainWindow):
    def __init__(self, parent: QWidget | None = None) -> None:

        super().__init__(parent)
        self.events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.cancel_event: threading.Event | None = None
        self.worker_thread: threading.Thread | None = None
        self.close_after_processing = False
        self.video_paths: list[Path] = []
        self.output_directory = ""
        self.colors = reelsubs_core.LIGHT_COLORS
        self.token_value = reelsubs_core.load_saved_token()
        self.model_access_value = reelsubs_core.is_model_access_accepted()
        self.drag_and_drop_enabled = True
        qt_app = QApplication.instance()
        if qt_app is not None:
            qt_app.setApplicationName("ReelSubs")
            qt_app.setApplicationVersion(reelsubs_core.__version__)
        self.setWindowTitle(f"ReelSubs {reelsubs_core.__version__}")
        self.setWindowIcon(QIcon(str(application_icon_path())))
        self.icon = self.windowIcon()
        self.setMinimumSize(1000, 700)
        self.resize(1210, 728)
        self.setAcceptDrops(True)
        self._build_ui()
        self._enable_external_file_drops()
        if qt_app is not None:
            qt_app.installEventFilter(self)
        self._refresh_reference_library_count()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._drain_events)
        self.timer.start(100)
        if (
            (
                os.environ.get("REELSUB_SETUP_WIZARD") == "1"
                or getattr(sys, "frozen", False)
            )
            and not reelsubs_core.setup_wizard_dismissed()
        ):
            QTimer.singleShot(0, self._show_setup_wizard)

    def _enable_external_file_drops(self) -> None:
        targets = [self, *self.findChildren(QWidget)]
        for target in targets:
            target.setAcceptDrops(True)
        if self.media_list.viewport() not in targets:
            self.media_list.viewport().setAcceptDrops(True)

    def eventFilter(self, watched: Any, event: QEvent) -> bool:
        event_type = event.type()
        if event_type not in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop):
            return super().eventFilter(watched, event)

        if not has_dropped_local_files(event.mimeData()):
            event.ignore()
            return True
        if event_type == QEvent.Drop:
            paths = dropped_local_paths(event.mimeData())
            if not paths:
                event.ignore()
                return True
            self._drop_media_files(paths)
        if event_type in (QEvent.DragEnter, QEvent.DragMove):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.setDropAction(Qt.CopyAction)
            event.accept()
        return True

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if has_dropped_local_files(event.mimeData()):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if has_dropped_local_files(event.mimeData()):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = dropped_local_paths(event.mimeData())
        if not paths:
            event.ignore()
            return
        self._drop_media_files(paths)
        event.setDropAction(Qt.CopyAction)
        event.accept()

    def _stylesheet(self) -> str:
        colors = self.colors
        return f"""
            QMainWindow, QWidget#shell, QWidget#content, QScrollArea, QScrollArea > QWidget {{
                background: {colors["background"]};
                color: {colors["text"]};
            }}
            QWidget {{
                color: {colors["text"]};
                font-family: "Liberation Sans";
                font-size: 12pt;
            }}
            QFrame#card, QFrame#panel, QDialog, QWidget#dialogContent {{
                background: {colors["panel"]};
                border: 1px solid {colors["border"]};
            }}
            QFrame#card {{
                border-radius: 4px;
            }}
            QFrame#brand {{
                background: {colors["sidebar"]};
                border: 1px solid {colors["primary"]};
            }}
            QLabel#brandMark {{
                color: {colors["terracotta"]};
                font-size: 19pt;
                font-weight: bold;
                padding: 14px 18px;
            }}
            QLabel#title {{
                color: {colors["text"]};
                font-size: 22pt;
                font-weight: bold;
            }}
            QLabel#section {{
                color: {colors["terracotta"]};
                font-size: 11pt;
                font-weight: bold;
            }}
            QLabel#hint, QLabel#tagline {{
                color: {colors["muted"]};
            }}
            QLabel#subtitle {{
                color: {colors["terracotta"]};
            }}
            QLineEdit, QComboBox, QTreeWidget, QPlainTextEdit {{
                background: {colors["field"]};
                border: 1px solid {colors["border"]};
                border-radius: 2px;
                color: {colors["text"]};
                padding: 8px;
                selection-background-color: {colors["selection"]};
                selection-color: {colors["text"]};
            }}
            QListView#listView {{
                background: {colors["field"]};
                color: {colors["text"]};
                border: 1px solid {colors["border"]};
                outline: 0;
                selection-background-color: {colors["selection"]};
                selection-color: {colors["text"]};
            }}
            QListView#listView::item:selected {{
                background: {colors["selection"]};
                color: {colors["text"]};
            }}
            QComboBox::drop-down {{
                border: 0;
            }}
            QWidget#thumbnailToolbar {{
                background: {colors["sidebar"]};
                border: 1px solid {colors["border"]};
            }}
            QPushButton#thumbnailDecrease, QPushButton#thumbnailIncrease {{
                min-width: 28px;
                max-width: 28px;
                padding: 4px;
            }}
            QSlider::groove:horizontal {{
                background: {colors["field"]};
                border: 1px solid {colors["border"]};
                height: 4px;
            }}
            QSlider::handle:horizontal {{
                background: {colors["accent"]};
                border: 1px solid {colors["accent"]};
                border-radius: 7px;
                margin: -6px 0;
                width: 14px;
            }}
            QCheckBox {{
                color: {colors["text"]};
                spacing: 8px;
            }}
            QCheckBox::indicator {{
                width: 16px;
                height: 16px;
                border: 1px solid {colors["terracotta"]};
                background: {colors["field"]};
            }}
            QCheckBox::indicator:checked {{
                background: {colors["terracotta"]};
            }}
            QPushButton {{
                background: {colors["sidebar"]};
                border: 1px solid {colors["border"]};
                border-radius: 2px;
                color: {colors["text"]};
                font-weight: bold;
                padding: 9px 15px;
            }}
            QPushButton:hover {{
                background: {colors["panel_accent"]};
            }}
            QPushButton#addFiles {{
                color: {colors["accent"]};
            }}
            QPushButton:disabled {{
                background: {colors["panel_accent"]};
                color: {colors["disabled"]};
            }}
            QPushButton#accent {{
                background: {colors["primary"]};
                border-color: {colors["primary"]};
                color: {colors["text_on_accent"]};
                padding: 10px 22px;
            }}
            QPushButton#accent:hover {{
                background: {colors["primary_hover"]};
            }}
            QTreeWidget::item {{
                height: 28px;
                padding: 3px;
            }}
            QTreeWidget::item:selected {{
                background: {colors["selection"]};
                color: {colors["text"]};
            }}
            QPlainTextEdit {{
                font-family: "Liberation Mono";
                padding: 10px;
            }}
            QProgressBar {{
                background: {colors["sidebar"]};
                border: 1px solid {colors["border"]};
                border-radius: 2px;
                min-height: 18px;
            }}
            QProgressBar::chunk {{
                background: {colors["amber"]};
            }}
            QScrollBar:vertical {{
                background: {colors["field"]};
                width: 12px;
            }}
            QScrollBar::handle:vertical {{
                background: {colors["border"]};
                min-height: 24px;
            }}
        """

    def _configure_theme(self) -> None:
        self.setStyleSheet(self._stylesheet())

    def _show_setup_wizard(self) -> None:
        dialog = SetupWizardDialog(
            self.token.text(),
            reelsubs_core.is_model_access_accepted(),
            self,
            mode=self.mode_combo.currentText().strip().lower(),
        )
        dialog.exec()
        self.token.setText(dialog.token_value)
        self.model_access_accepted.blockSignals(True)
        self.model_access_accepted.setChecked(
            reelsubs_core.is_model_access_accepted()
        )
        self.model_access_accepted.blockSignals(False)

    @staticmethod
    def _label(
        text: str,
        *,
        object_name: str | None = None,
        word_wrap: bool = False,
        parent: QWidget | None = None,
    ) -> QLabel:
        label = QLabel(text, parent)
        if object_name:
            label.setObjectName(object_name)
        label.setWordWrap(word_wrap)
        return label

    @staticmethod
    def _card() -> QFrame:
        frame = QFrame()
        frame.setObjectName("card")
        frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        return frame

    def _build_ui(self) -> None:
        shell = QWidget()
        shell.setObjectName("shell")
        self.setCentralWidget(shell)
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        shell_layout.addWidget(scroll)
        self.content_scroll = scroll

        content = QWidget()
        content.setObjectName("content")
        scroll.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(15)
        brand = QFrame()
        brand.setObjectName("brand")
        brand_layout = QVBoxLayout(brand)
        brand_layout.addWidget(self._label("R•", object_name="brandMark"))
        header.addWidget(brand, 0, Qt.AlignVCenter)

        heading = QVBoxLayout()
        heading.addWidget(
            self._label("SPEAKER-LABELED SUBTITLES", object_name="subtitle")
        )
        heading.addWidget(self._label("ReelSubs", object_name="title"))
        heading.addWidget(
            self._label(
                "Transcribe, identify speakers, and prepare polished English subtitles.",
                object_name="tagline",
                word_wrap=True,
            )
        )
        header.addLayout(heading, 1)
        layout.addLayout(header)

        self.queue_content = DropQueue(self._drop_media_files)
        self.queue_content.setObjectName("card")
        queue_layout = QVBoxLayout(self.queue_content)
        queue_layout.setContentsMargins(12, 12, 12, 12)
        queue_layout.setSpacing(6)
        queue_header = QHBoxLayout()
        queue_header.addWidget(
            self._label("01 / MEDIA QUEUE", object_name="section")
        )
        queue_header.addStretch()
        queue_header.addWidget(
            self._label(
                "Drop video or audio files anywhere in this section",
                object_name="hint",
            )
        )
        queue_layout.addLayout(queue_header)

        queue_actions = QHBoxLayout()
        add_button = QPushButton("+ Add files")
        add_button.setObjectName("addFiles")
        add_button.clicked.connect(self._choose_input)
        remove_button = QPushButton("Remove selected")
        remove_button.clicked.connect(self._remove_selected)
        clear_button = QPushButton("Clear list")
        clear_button.clicked.connect(self._clear_list)
        for button in (add_button, remove_button, clear_button):
            queue_actions.addWidget(button)
        queue_actions.addStretch()
        queue_layout.addLayout(queue_actions)

        self.media_list = MediaQueue(self._drop_media_files)
        self.media_list.setMinimumHeight(70)
        queue_layout.addWidget(self.media_list, 1)
        layout.addWidget(self.queue_content, 1)

        settings = self._card()
        settings_layout = QGridLayout(settings)
        settings_layout.setContentsMargins(12, 12, 12, 12)
        settings_layout.addWidget(
            self._label("02 / SUBTITLE SETTINGS", object_name="section"),
            0,
            0,
            1,
            4,
        )
        settings_layout.addWidget(
            self._label(
                "Approved final SRT files are always saved beside the source media.",
                object_name="hint",
            ),
            1,
            0,
            1,
            4,
        )
        settings_layout.addWidget(QLabel("Processing profile"), 2, 0)
        self.profile_combo = QComboBox()
        self.profile_combo.addItems(("quality", "balanced", "fast"))
        self.profile_combo.setCurrentText("balanced")
        settings_layout.addWidget(self.profile_combo, 2, 1)
        settings_layout.addWidget(
            self._label(
                "Quality = slower; Fast = skips polish stage.", object_name="hint"
            ),
            3,
            0,
            1,
            2,
        )
        self.parallel_queue_mode = QCheckBox(
            "Enable 2-worker parallel queue mode (experimental)"
        )
        settings_layout.addWidget(self.parallel_queue_mode, 4, 0, 1, 2)
        settings_layout.addWidget(QLabel("Output mode"), 5, 0)
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(("full", "english", "source"))
        self.mode_combo.setCurrentText("full")
        self.mode_combo.currentTextChanged.connect(self._refresh_mode_requirements)
        settings_layout.addWidget(self.mode_combo, 5, 1)
        settings_layout.addWidget(
            self._label(
                "Full: speaker-labeled English. English: no speakers. "
                "Source: detected language, no speakers or Qwen.",
                object_name="hint",
            ),
            6,
            0,
            1,
            2,
        )

        settings_layout.addWidget(
            QLabel("Exact speakers (0 = automatic)"), 7, 0
        )
        self.exact_speakers = QSpinBox()
        self.exact_speakers.setRange(0, 100)
        self.exact_speakers.setSpecialValueText("automatic")
        self.exact_speakers.valueChanged.connect(
            self._refresh_speaker_constraints
        )
        settings_layout.addWidget(self.exact_speakers, 7, 1)
        settings_layout.addWidget(QLabel("Speaker range (min / max)"), 7, 2)
        speaker_range = QHBoxLayout()
        self.min_speakers = QSpinBox()
        self.min_speakers.setRange(0, 100)
        self.min_speakers.setSpecialValueText("auto")
        self.max_speakers = QSpinBox()
        self.max_speakers.setRange(0, 100)
        self.max_speakers.setSpecialValueText("auto")
        speaker_range.addWidget(self.min_speakers)
        speaker_range.addWidget(self.max_speakers)
        settings_layout.addLayout(speaker_range, 7, 3)

        settings_layout.addWidget(QLabel("Clustering threshold"), 8, 0)
        self.diarization_threshold = QDoubleSpinBox()
        self.diarization_threshold.setRange(0.0, 2.0)
        self.diarization_threshold.setDecimals(6)
        self.diarization_threshold.setSingleStep(0.001)
        self.diarization_threshold.setValue(0.704565)
        settings_layout.addWidget(self.diarization_threshold, 8, 1)
        settings_layout.addWidget(QLabel("Minimum cluster size"), 8, 2)
        self.diarization_cluster_size = QSpinBox()
        self.diarization_cluster_size.setRange(1, 20)
        self.diarization_cluster_size.setValue(12)
        settings_layout.addWidget(self.diarization_cluster_size, 8, 3)

        settings_layout.addWidget(QLabel("Fill short speaker gaps (seconds)"), 9, 0)
        self.diarization_min_duration_off = QDoubleSpinBox()
        self.diarization_min_duration_off.setRange(0.0, 5.0)
        self.diarization_min_duration_off.setDecimals(2)
        self.diarization_min_duration_off.setSingleStep(0.05)
        settings_layout.addWidget(self.diarization_min_duration_off, 9, 1)
        settings_layout.addWidget(QLabel("Clustering method"), 9, 2)
        self.diarization_method = QComboBox()
        self.diarization_method.addItems(
            ("average", "centroid", "complete", "median", "single", "ward", "weighted")
        )
        self.diarization_method.setCurrentText("centroid")
        settings_layout.addWidget(self.diarization_method, 9, 3)

        settings_layout.addWidget(QLabel("Hugging Face token"), 2, 2)
        self.token = QLineEdit(self.token_value)
        self.token.setEchoMode(QLineEdit.Password)
        settings_layout.addWidget(self.token, 2, 3)
        settings_layout.addWidget(
            self._label("Human-verified reference SRT library", object_name="section"),
            3,
            2,
            1,
            2,
        )
        self.reference_library_count = QLabel()
        self.reference_library_count.setObjectName("hint")
        settings_layout.addWidget(self.reference_library_count, 4, 2, 1, 2)
        reference_actions = QHBoxLayout()
        import_reference = QPushButton("Import source + English SRT…")
        import_reference.clicked.connect(self._import_reference_entry)
        open_library = QPushButton("Open library folder…")
        open_library.clicked.connect(self._open_reference_library)
        reference_actions.addWidget(import_reference)
        reference_actions.addWidget(open_library)
        reference_actions.addStretch()
        settings_layout.addLayout(reference_actions, 5, 2, 1, 2)

        self.model_access_accepted = QCheckBox(
            "I have accepted the pyannote model conditions on Hugging Face"
        )
        self.model_access_accepted.setChecked(self.model_access_value)
        self.model_access_accepted.toggled.connect(self._save_model_access_acceptance)
        self.model_access_accepted_label_row = 10
        settings_layout.addWidget(
            self.model_access_accepted, self.model_access_accepted_label_row, 0, 1, 2
        )
        settings_layout.addWidget(
            self._label(
                "WhisperX large-v3 transcription; output mode controls translation "
                "and speaker labels.",
                object_name="hint",
            ),
            11,
            0,
            1,
            4,
        )
        settings_layout.setColumnStretch(1, 1)
        settings_layout.setColumnStretch(3, 1)
        layout.addWidget(settings)
        self._refresh_mode_requirements()

        activity = self._card()
        activity_layout = QVBoxLayout(activity)
        activity_layout.setContentsMargins(12, 12, 12, 12)
        activity_header = QHBoxLayout()
        activity_header.addWidget(
            self._label("03 / ACTIVITY", object_name="section")
        )
        activity_header.addStretch(1)
        self.cancel_button = QPushButton("Cancel queue")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(
            lambda _checked=False: self._cancel_processing()
        )
        activity_header.addWidget(self.cancel_button)
        activity_layout.addLayout(activity_header)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(80)
        activity_layout.addWidget(self.log, 1)
        layout.addWidget(activity, 2)

        footer = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.start_button = QPushButton("▶ Process media queue")
        self.start_button.setObjectName("accent")
        self.start_button.clicked.connect(lambda _checked=False: self._start())
        self.folder_button = QPushButton("Process MP4 folder…")
        self.folder_button.clicked.connect(self._choose_folder)
        self.setup_button = QPushButton("Setup / model downloads…")
        self.setup_button.clicked.connect(self._show_setup_wizard)
        self.diagnostics_button = QPushButton("Open diagnostics…")
        self.diagnostics_button.clicked.connect(self._open_diagnostics)
        footer.addWidget(self.progress, 1)
        footer.addWidget(self.start_button)
        footer.addWidget(self.folder_button)
        footer.addWidget(self.setup_button)
        footer.addWidget(self.diagnostics_button)
        self.dark_mode_toggle = QCheckBox("Electric mode")
        footer.addWidget(self.dark_mode_toggle)
        self.dark_mode_toggle.toggled.connect(self._toggle_dark_mode)
        layout.addLayout(footer)
        self._configure_theme()

    def _toggle_dark_mode(self, enabled: bool) -> None:

        self.colors = reelsubs_core.DARK_COLORS if enabled else reelsubs_core.LIGHT_COLORS
        self._configure_theme()

    def _refresh_mode_requirements(self) -> None:
        full_mode = self.mode_combo.currentText().strip().lower() == "full"
        self.token.setEnabled(full_mode)
        self.model_access_accepted.setEnabled(full_mode)
        for name in (
            "exact_speakers",
            "min_speakers",
            "max_speakers",
            "diarization_threshold",
            "diarization_cluster_size",
            "diarization_min_duration_off",
            "diarization_method",
        ):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.setEnabled(full_mode)
        self._refresh_speaker_constraints()

    def _refresh_speaker_constraints(self) -> None:
        exact = getattr(self, "exact_speakers", None)
        full_mode = (
            getattr(self, "mode_combo", None) is not None
            and self.mode_combo.currentText().strip().lower() == "full"
        )
        exact_count = exact.value() if exact is not None else 0
        range_enabled = full_mode and exact_count == 0
        for name in ("min_speakers", "max_speakers"):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.setEnabled(range_enabled)

    def _selected_diarization_settings(self) -> dict[str, Any]:
        defaults = {
            "num_speakers": None,
            "min_speakers": None,
            "max_speakers": None,
            "clustering_threshold": 0.704565,
            "clustering_min_cluster_size": 12,
            "clustering_method": "centroid",
            "min_duration_off": 0.0,
        }

        def optional_count(name: str) -> int | None:
            widget = getattr(self, name, None)
            value = widget.value() if widget is not None else 0
            return value or None

        threshold = getattr(self, "diarization_threshold", None)
        cluster_size = getattr(self, "diarization_cluster_size", None)
        duration = getattr(self, "diarization_min_duration_off", None)
        method = getattr(self, "diarization_method", None)
        exact_count = optional_count("exact_speakers")
        return {
            "num_speakers": exact_count,
            "min_speakers": (
                None if exact_count is not None else optional_count("min_speakers")
            ),
            "max_speakers": (
                None if exact_count is not None else optional_count("max_speakers")
            ),
            "clustering_threshold": (
                threshold.value() if threshold is not None else defaults["clustering_threshold"]
            ),
            "clustering_min_cluster_size": (
                cluster_size.value()
                if cluster_size is not None
                else defaults["clustering_min_cluster_size"]
            ),
            "clustering_method": (
                method.currentText() if method is not None else defaults["clustering_method"]
            ),
            "min_duration_off": (
                duration.value() if duration is not None else defaults["min_duration_off"]
            ),
        }

    def _choose_input(self) -> None:
        self._add_media_paths(self._choose_media_files())

    def _add_media_paths(self, paths: Iterable[str | Path]) -> list[Path]:
        added = []
        for raw_path in paths:
            path = Path(raw_path).expanduser()
            if path not in self.video_paths:
                self.video_paths.append(path)
                self.media_list.insert("end", str(path))
                added.append(path)
        return added

    def _drop_media_files(self, paths: Iterable[str | Path]) -> None:

        normalized = [Path(path).expanduser() for path in paths]
        accepted = [
            path
            for path in normalized
            if path.is_file() and path.suffix.lower() in reelsubs_core.MEDIA_EXTENSIONS
        ]
        rejected = [path for path in normalized if path not in accepted]
        added = self._add_media_paths(accepted)
        if rejected:
            QMessageBox.warning(
                self,
                "Unsupported files skipped",
                "Only existing video or audio files with supported extensions "
                "can be added.\n\nSkipped:\n"
                + "\n".join(str(path) for path in rejected),
            )
        if added:
            self._write_log(
                f"Added {len(added)} media file{'s' if len(added) != 1 else ''} "
                "from drag and drop."
            )

    def _choose_media_files(self) -> tuple[str, ...]:

        extensions = " ".join(f"*{suffix}" for suffix in sorted(reelsubs_core.MEDIA_EXTENSIONS))
        dialog = MediaFileDialog(
            "Add media files",
            str(Path.home()),
            f"Media files ({extensions});;All files (*)",
            self,
        )
        if dialog.exec() != QDialog.Accepted:
            return ()
        return tuple(dialog.selectedFiles())

    def _remove_selected(self) -> None:
        selected = self.media_list.curselection()
        for index in reversed(selected):
            self.media_list.delete(index)
            del self.video_paths[index]

    def _clear_list(self) -> None:
        self.video_paths.clear()
        self.media_list.delete(0, "end")

    def _choose_output(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self, "Choose a folder for the generated SRT files", str(Path.home())
        )
        if selected:
            self.output_directory = selected

    def _choose_folder(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self, "Choose a folder of MP4 files", str(Path.home())
        )
        if selected:
            self.process_folder(Path(selected))

    def _refresh_reference_library_count(self) -> None:

        count = len(reelsubs_core.reference_library_entries())
        self.reference_library_count.setText(
            f"{count} saved reference{'s' if count != 1 else ''} "
            "(source.srt, english.srt, audio.wav)"
        )

    def _import_reference_entry(self) -> None:

        source, _ = QFileDialog.getOpenFileName(
            self,
            "Choose the verified source-language SRT",
            str(Path.home()),
            "SRT subtitles (*.srt)",
        )
        if not source:
            return
        english, _ = QFileDialog.getOpenFileName(
            self,
            "Choose the matching verified English SRT",
            str(Path.home()),
            "SRT subtitles (*.srt)",
        )
        if not english:
            return
        audio, _ = QFileDialog.getOpenFileName(
            self,
            "Choose the matching WAV used for the subtitles",
            str(Path.home()),
            "WAV audio (*.wav)",
        )
        if not audio:
            return
        label, accepted = QInputDialog.getText(
            self,
            "Reference name",
            "Name this verified sample, including the source language:\n"
            "(for example: Spanish - Interview 01)",
        )
        if not accepted or not label:
            return
        try:
            destination = reelsubs_core.import_reference_entry(
                Path(source), Path(english), Path(audio), label
            )
        except (OSError, UnicodeError, ValueError) as error:
            QMessageBox.critical(self, "Could not import reference", str(error))
            return
        self._refresh_reference_library_count()
        self._write_log(f"Saved reference SRT library entry: {destination.name}")
        QMessageBox.information(
            self,
            "Reference imported",
            f"Saved '{destination.name}' with source.srt, english.srt, and audio.wav.",
        )

    def _open_reference_library(self) -> None:

        library = reelsubs_core.reference_library_directory()
        try:
            library.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(library))):
                raise OSError("The desktop folder opener rejected the request.")
        except OSError as error:
            QMessageBox.critical(
                self,
                "Could not open reference library",
                f"Open this folder manually:\n{library}\n\n{error}",
            )

    def _open_diagnostics(self) -> None:
        directory = reelsubs_core.diagnostics_directory()
        try:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            directory.chmod(0o700)
            reelsubs_core.cleanup_diagnostic_bundles(directory)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory))):
                raise OSError("The desktop folder opener rejected the request.")
        except OSError as error:
            QMessageBox.critical(
                self,
                "Could not open diagnostics",
                f"Open this folder manually:\n{directory}\n\n{error}",
            )

    def process_folder(self, folder: Path) -> None:
        if not folder.is_dir():
            QMessageBox.critical(self, "Folder not found", f"Folder not found: {folder}")
            return
        videos = sorted(video for video in folder.glob("*.mp4") if video.is_file())
        if not videos:
            QMessageBox.critical(
                self, "No MP4 files", f"No MP4 files found in {folder}."
            )
            return
        self._start(videos, beside_media=True)

    def _save_model_access_acceptance(self, accepted: bool) -> None:

        try:
            reelsubs_core.save_model_access_acceptance(accepted)
        except OSError as error:
            QMessageBox.critical(
                self,
                "Could not save model access status",
                f"Unable to update the local acceptance record: {error}",
            )
            self.model_access_accepted.blockSignals(True)
            self.model_access_accepted.setChecked(reelsubs_core.is_model_access_accepted())
            self.model_access_accepted.blockSignals(False)

    def _show_srt_approval_dialog(
        self,
        output: Path,
        source: Path,
        candidate: Path,
        cancel_event: threading.Event | None = None,
    ) -> bool:

        dialog = QDialog(self)
        dialog.setWindowTitle("Verify subtitles before approval")
        dialog.resize(1100, 700)
        dialog.setMinimumSize(800, 500)
        dialog.setModal(True)
        approved = {"value": False}

        layout = QVBoxLayout(dialog)
        content = QWidget()
        content.setObjectName("dialogContent")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(18, 18, 18, 18)
        content_layout.addWidget(
            self._label("Verify both SRT files before approval", object_name="section")
        )
        content_layout.addWidget(
            self._label(f"Final destination: {output}", word_wrap=True)
        )
        previews = QHBoxLayout()
        editors: list[tuple[QPlainTextEdit, Path]] = []

        def subtitle_editor(heading: str, path: Path) -> None:
            column = QVBoxLayout()
            column.addWidget(QLabel(heading))
            editor = QPlainTextEdit()
            editor.setReadOnly(True)
            editor.setPlainText(path.read_text(encoding="utf-8-sig"))
            editors.append((editor, path))
            column.addWidget(editor, 1)
            open_button = QPushButton("Open in text editor")
            open_button.clicked.connect(lambda: self._open_srt_for_verification(path))
            column.addWidget(open_button)
            previews.addLayout(column, 1)

        subtitle_editor(
            f"Source SRT (read-only preview): {source.name}", source
        )
        subtitle_editor(
            f"Final SRT (review and edit externally): {candidate.name}", candidate
        )
        content_layout.addLayout(previews, 1)

        def refresh_previews() -> bool:
            try:
                for editor, path in editors:
                    editor.setPlainText(path.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeError) as error:
                QMessageBox.critical(dialog, "Could not reload SRT files", str(error))
                return False
            return True

        actions = QHBoxLayout()
        reload_button = QPushButton("Reload previews")
        reload_button.clicked.connect(refresh_previews)
        verify_button = QPushButton("Subtitles verified — continue")
        verify_button.setObjectName("accent")
        discard_button = QPushButton("Discard")
        cancel_queue_button = QPushButton("Cancel queue")

        def ask_for_approval() -> None:
            if not refresh_previews():
                return
            try:
                files = (
                    ("source SRT", source.read_text(encoding="utf-8-sig")),
                    ("final SRT", candidate.read_text(encoding="utf-8-sig")),
                )
            except (OSError, UnicodeError) as error:
                QMessageBox.critical(dialog, "Could not reload SRT files", str(error))
                return
            for description, text in files:
                valid, reason = reelsubs_core.validate_srt(text)
                if not valid:
                    QMessageBox.critical(
                        dialog,
                        "Invalid SRT",
                        f"The {description} is invalid: {reason}",
                    )
                    return
            response = QMessageBox.question(
                dialog,
                "Approve verified subtitles?",
                "Have you verified the content and edits in both files, "
                "and do you approve the final SRT for saving?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if response == QMessageBox.Yes:
                approved["value"] = True
                dialog.accept()

        verify_button.clicked.connect(ask_for_approval)
        discard_button.clicked.connect(dialog.reject)

        def cancel_queue() -> None:
            if cancel_event is not None:
                cancel_event.set()
            dialog.reject()

        cancel_queue_button.clicked.connect(cancel_queue)
        actions.addWidget(reload_button)
        actions.addWidget(verify_button)
        actions.addWidget(discard_button)
        actions.addWidget(cancel_queue_button)
        content_layout.addLayout(actions)
        layout.addWidget(content)
        dialog.exec()
        return approved["value"]

    def _open_srt_for_verification(self, path: Path) -> None:
        if not path.is_file():
            QMessageBox.critical(
                self,
                "SRT file not found",
                f"The review file no longer exists:\n{path}",
            )
            return
        if QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve()))):
            self._write_log(f"Opened {path.name} in the system text editor.")
            return
        try:
            if not shutil.which("xdg-open"):
                raise FileNotFoundError(
                    "No system file association was found for SRT files."
                )
            subprocess.Popen(["xdg-open", str(path)])
            self._write_log(f"Opened {path.name} in the system text editor.")
        except OSError as error:
            QMessageBox.critical(self, "Could not open SRT", str(error))

    def _review_srt_request(self, request: dict[str, Any]) -> None:

        try:
            cancel_event = request.get("cancel_event")
            if cancel_event is not None and cancel_event.is_set():
                return
            output = Path(request["output"])
            source = Path(request["source_srt"])
            candidate = Path(request["english_srt"])
            if cancel_event is None:
                approved = self._show_srt_approval_dialog(
                    output, source, candidate
                )
            else:
                approved = self._show_srt_approval_dialog(
                    output, source, candidate, cancel_event
                )
            request["approved"] = approved
            if not approved:
                if cancel_event is not None and cancel_event.is_set():
                    self._write_log(
                        "Queue cancellation requested during subtitle review."
                    )
                    return
                self._write_log(
                    f"Deletion approved for generated subtitles: {output}"
                )
                return

            update_library = (
                request.get("processing_mode", "full") != "source"
                and QMessageBox.question(
                    self,
                    "Update reference library?",
                    "Add the verified source-language SRT, English SRT, and matching "
                    "WAV to the reference library?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                ) == QMessageBox.Yes
            )
            if not update_library:
                self._write_log(
                    f"Approved subtitles without updating library: {output}"
                )
                return

            library = reelsubs_core.reference_library_directory()
            label = Path(request["video"]).stem
            counter = 2
            while (library / label).exists():
                label = f"{Path(request['video']).stem}-{counter}"
                counter += 1
            reelsubs_core.import_reference_entry(
                Path(request["source_srt"]),
                Path(request["english_srt"]),
                Path(request["audio_wav"]),
                label,
                library,
                speaker_labels=request.get("processing_mode", "full") == "full",
            )
            request["library_added"] = True
            self._refresh_reference_library_count()
            self._write_log(
                f"Added '{label}' to the reference library; the final SRT will "
                "be saved beside the source media."
            )
        except (OSError, UnicodeError, ValueError) as error:
            if request.get("approved"):
                QMessageBox.critical(
                    self,
                    "Could not update reference library",
                    f"{error}\n\nThe generated SRT will be kept at its final destination.",
                )
            else:
                QMessageBox.critical(
                    self,
                    "Could not review subtitles",
                    f"{error}\n\nThe generated SRT was not saved.",
                )
        finally:
            request["completed"].set()

    def _start(
        self, videos: list[Path] | None = None, *, beside_media: bool = False
    ) -> None:

        del beside_media
        videos = [
            video.expanduser()
            for video in (self.video_paths if videos is None else videos)
        ]
        token = self.token.text().strip()
        profile = self.profile_combo.currentText().strip().lower()
        mode = self.mode_combo.currentText().strip().lower()
        if not videos:
            QMessageBox.critical(self, "Add media", "Add at least one media file.")
            return
        missing_videos = [str(video) for video in videos if not video.is_file()]
        if missing_videos:
            QMessageBox.critical(
                self,
                "Media files not found",
                "These files are no longer available:\n" + "\n".join(missing_videos),
            )
            return
        try:
            outputs = reelsubs_core.subtitle_output_paths(videos)
        except ValueError as error:
            QMessageBox.critical(self, "Duplicate subtitle filenames", str(error))
            return
        if mode == "full" and not self.model_access_accepted.isChecked():
            QMessageBox.critical(
                self,
                "Model conditions not confirmed",
                "Accept the model conditions on Hugging Face, then check the "
                "confirmation box in ReelSubs.",
            )
            return
        if mode == "full" and not token:
            QMessageBox.critical(
                self,
                "Hugging Face token required",
                "Enter a Hugging Face token with access to the diarization model.",
            )
            return
        import standard_pipeline

        try:
            standard_pipeline.ffmpeg_executable()
        except RuntimeError as error:
            QMessageBox.critical(self, "FFmpeg not found", str(error))
            return

        workers = 2 if self.parallel_queue_mode.isChecked() else 1
        diarization = ReelSubsApp._selected_diarization_settings(self)
        try:
            diarization = standard_pipeline.diarization_settings(diarization)
        except ValueError as error:
            QMessageBox.critical(self, "Invalid diarization settings", str(error))
            return
        self.start_button.setEnabled(False)
        self.folder_button.setEnabled(False)
        self.cancel_event = threading.Event()
        cancel_button = getattr(self, "cancel_button", None)
        if cancel_button is not None:
            cancel_button.setText("Cancel queue")
            cancel_button.setEnabled(True)
        self.progress.setRange(0, 0)
        self._write_log(f"Starting processing for {len(videos)} media file(s)…")
        default_diarization = {
            "num_speakers": None,
            "min_speakers": None,
            "max_speakers": None,
            "clustering_threshold": 0.704565,
            "clustering_min_cluster_size": 12,
            "clustering_method": "centroid",
            "min_duration_off": 0.0,
        }
        worker_args: tuple[Any, ...] = (
            self,
            list(zip(videos, outputs)),
            token,
            profile,
            workers,
            mode,
        )
        if diarization != default_diarization:
            worker_args += (diarization,)
        self.worker_thread = threading.Thread(
            target=standard_pipeline.process_batch,
            args=worker_args,
            daemon=True,
        )
        self.worker_thread.start()

    def _cancel_processing(self) -> None:
        cancel_event = getattr(self, "cancel_event", None)
        if cancel_event is None or cancel_event.is_set():
            return
        cancel_event.set()
        cancel_button = getattr(self, "cancel_button", None)
        if cancel_button is not None:
            cancel_button.setText("Stopping…")
            cancel_button.setEnabled(False)
        self._write_log(
            "Cancellation requested. The active model step may finish before stopping."
        )

    def _write_log(self, text: str) -> None:
        self.log.appendPlainText(text)
        self.log.ensureCursorVisible()

    def _processing_active(self) -> bool:
        worker = getattr(self, "worker_thread", None)
        return (
            getattr(self, "cancel_event", None) is not None
            or (worker is not None and worker.is_alive())
        )

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self._processing_active():
            self.timer.stop()
            event.accept()
            super().closeEvent(event)
            return

        event.ignore()
        if getattr(self, "close_after_processing", False):
            return
        response = QMessageBox.question(
            self,
            "Processing is still active",
            "Cancel the active processing queue and wait for its worker "
            "processes to stop before closing ReelSubs?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if response != QMessageBox.Yes:
            self._write_log("Close cancelled; processing will continue.")
            return
        if not self._processing_active():
            self.timer.stop()
            event.accept()
            super().closeEvent(event)
            return
        self.close_after_processing = True
        self._cancel_processing()

    def _drain_events(self) -> None:
        try:
            while True:
                kind, message = self.events.get_nowait()
                if kind == "worker_stopped":
                    worker = getattr(self, "worker_thread", None)
                    if worker is not None and worker is not threading.current_thread():
                        worker.join()
                    self.worker_thread = None
                    self.cancel_event = None
                    self.progress.setRange(0, 1)
                    self.progress.setValue(0)
                    self.start_button.setEnabled(True)
                    self.folder_button.setEnabled(True)
                    cancel_button = getattr(self, "cancel_button", None)
                    if cancel_button is not None:
                        cancel_button.setText("Cancel queue")
                        cancel_button.setEnabled(False)
                    if getattr(self, "close_after_processing", False):
                        self.close_after_processing = False
                        self.close()
                    continue
                if kind == "review_srt":
                    message["cancel_event"] = getattr(self, "cancel_event", None)
                    self._review_srt_request(message)
                    continue
                self._write_log(str(message))
                if kind in ("done", "error", "cancelled"):
                    if kind == "done" and not getattr(
                        self, "close_after_processing", False
                    ):
                        QMessageBox.information(self, "Complete", str(message))
                    elif kind == "error" and not getattr(
                        self, "close_after_processing", False
                    ):
                        QMessageBox.critical(
                            self, "Processing failed", str(message)
                        )
        except queue.Empty:
            pass


def _write_version_to_windows_console(version: str) -> bool:
    import ctypes

    if not ctypes.windll.kernel32.AttachConsole(-1):
        return False
    try:
        with open("CONOUT$", "w", encoding="utf-8") as console:
            console.write(f"{version}\n")
        return True
    except OSError:
        return False


def _show_version() -> None:
    if (
        sys.platform == "win32"
        and getattr(sys, "frozen", False)
        and _write_version_to_windows_console(reelsubs_core.__version__)
    ):
        return
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        qt_app = QApplication.instance() or QApplication([sys.argv[0]])
        QMessageBox.information(
            None, "ReelSubs version", reelsubs_core.__version__
        )
        return
    print(reelsubs_core.__version__)


def main() -> None:
    if sys.argv[1:] == ["--version"]:
        _show_version()
        return
    if len(sys.argv) >= 3 and sys.argv[1] == "--reelsubs-worker":
        worker, *worker_arguments = sys.argv[2:]
        sys.argv = [worker, *worker_arguments]
        if worker == "whisperx":
            import builtins
            reelsubs_core.ensure_torchaudio_legacy_io()
            original_print = builtins.print

            def safe_print(*args: Any, **kwargs: Any) -> Any:
                if args and "Transcript:" in " ".join(map(str, args)):
                    return None
                return original_print(*args, **kwargs)

            builtins.print = safe_print
            from whisperx.__main__ import cli

            cli()
            return
        if worker == "demucs-download":
            from demucs.pretrained import get_model

            get_model("htdemucs")
            return
        if worker == "demucs":
            import torch
            from demucs.separate import main as demucs_main

            torch.backends.nnpack.set_flags(False)
            demucs_main()
            return
        raise RuntimeError(f"Unknown ReelSubs worker: {worker}")

    qt_app = QApplication.instance() or QApplication(sys.argv)
    qt_app.setApplicationName("ReelSubs")
    window = ReelSubsApp()
    window.show()
    return_code = qt_app.exec()
    raise SystemExit(return_code)


def application_icon_path() -> Path:
    appdir = os.environ.get("APPDIR")
    if appdir:
        bundled_icon = Path(appdir) / "icons" / "reelsubs.png"
        if bundled_icon.is_file():
            return bundled_icon
    return Path(__file__).parent / "icons" / "reelsubs.png"


if __name__ == "__main__":
    main()
