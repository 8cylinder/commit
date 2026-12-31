from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import ClassVar, override

from rich.segment import Segment
from rich.style import Style
from textual import events, on
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.strip import Strip
from textual.widget import Widget
from textual.widgets import Button, Footer, ListItem, ListView, Static, TextArea

from .git import GitError

TEXT_COLUMNS = 70
TEXT_MARGIN_COLUMNS = 1
# Round border (2) and horizontal padding (2). The scrollbar, when shown, is
# added separately so the text area can stay exactly TEXT_COLUMNS wide.
EDITOR_CHROME_WIDTH = 4
MIN_TEXT_COLUMNS = 20
MIN_FILES_WIDTH = 12
DIVIDER_WIDTH = 1

CommitFunc = Callable[[str], object]


class Divider(Widget):
    """A vertical divider that can be dragged left and right."""

    BLANK: ClassVar[bool] = True

    DEFAULT_CSS = """
    Divider {
        width: 1;
        height: 1fr;
        background: $primary;
    }

    Divider:hover {
        background: $accent;
    }
    """

    class Moved(Message):
        def __init__(self, delta_x: int) -> None:
            super().__init__()
            self.delta_x = delta_x

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self._dragging = False
        self._last_x = 0

    def on_mouse_down(self, event: events.MouseDown) -> None:
        if event.button != 1:
            return
        self._dragging = True
        self._last_x = event.screen_x
        self.capture_mouse()
        event.stop()

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if not self._dragging:
            return
        delta = event.screen_x - self._last_x
        if delta:
            self._last_x = event.screen_x
            self.post_message(self.Moved(delta))
        event.stop()

    def on_mouse_up(self, event: events.MouseUp) -> None:
        if not self._dragging:
            return
        self._dragging = False
        self.release_mouse()
        event.stop()


class FileList(ListView):
    """A read-only file list that cannot select or highlight items."""

    can_focus = False

    @override
    def validate_index(self, index: int | None) -> int | None:
        return None

    @override
    def _on_list_item__child_clicked(
        self, event: ListItem._ChildClicked
    ) -> None:
        event.stop()


class CommitTextArea(TextArea):
    """Commit message editor with a visual margin at TEXT_COLUMNS."""

    @override
    def render_line(self, y: int) -> Strip:
        strip = super().render_line(y)
        x = self.gutter_width + TEXT_COLUMNS - self.scroll_offset.x
        if 0 <= x < strip.cell_length:
            guide_style = Style(color="grey50", dim=True)
            guide = Strip([Segment("│", guide_style)], cell_length=1)
            strip = Strip.join(
                [
                    strip.crop(0, x),
                    guide,
                    strip.crop(x + 1, strip.cell_length),
                ]
            )
        return strip


class CommitApp(App[bool]):
    """Edit an AI-generated commit message and commit it."""

    CSS = """
    Screen {
        align: center middle;
    }

    #dialog {
        width: 1fr;
        height: 1fr;
        padding: 1;
    }

    #workspace {
        width: 1fr;
        height: 1fr;
    }

    #files {
        width: 1fr;
        height: 1fr;
        border: round $primary;
        padding: 0 1;
        overflow-y: auto;
        scrollbar-size-vertical: 1;
    }

    #files > ListItem {
        background: transparent;
    }

    #files > ListItem.-hovered,
    #files > ListItem.-highlight {
        background: transparent;
        color: $foreground;
    }

    #editor-pane {
        width: auto;
        height: 1fr;
    }

    #message {
        width: 76;
        height: 1fr;
        border: round $primary;
        padding: 0 1;
        overflow-y: auto;
        scrollbar-size-vertical: 1;
    }

    #message:focus {
        border: round $primary;
    }

    #error {
        color: $error;
        width: auto;
        height: auto;
    }

    #actions {
        width: auto;
        height: auto;
        align: center middle;
        padding-top: 1;
    }

    #actions Button {
        height: 1;
        min-height: 1;
        border: none;
        margin: 0 1;
    }
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+s", "commit", "Commit"),
        Binding("ctrl+q", "cancel", "Quit"),
        Binding("escape", "cancel", "Cancel"),
    ]

    def __init__(
        self,
        message: str,
        commit: CommitFunc,
        files: Sequence[tuple[str, str]] = (),
    ) -> None:
        super().__init__()
        self._message = message
        self._commit = commit
        self._files = tuple(files)
        self._text_columns = TEXT_COLUMNS

    @override
    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            with Horizontal(id="workspace"):
                with FileList(id="files"):
                    for status, path in self._files:
                        with ListItem():
                            yield Static(f"{status:<2}  {path}", markup=False)
                yield Divider(id="divider")
                with Vertical(id="editor-pane"):
                    yield CommitTextArea(
                        self._message,
                        show_line_numbers=True,
                        soft_wrap=False,
                        tab_behavior="focus",
                        id="message",
                    )
            yield Static("", id="error")
            with Horizontal(id="actions"):
                yield Button("Commit", variant="primary", id="commit")
                yield Button("Cancel", id="cancel")
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        editor = self.query_one("#message", TextArea)
        self.watch(
            editor,
            "show_vertical_scrollbar",
            self._on_vertical_scrollbar_changed,
            init=False,
        )
        editor.focus()
        editor.move_cursor(editor.document.end)
        self._resize_editor()

    def _on_vertical_scrollbar_changed(
        self, _old_value: bool, _new_value: bool
    ) -> None:
        self._resize_editor()

    @on(TextArea.Changed)
    def _on_message_changed(self, _event: TextArea.Changed) -> None:
        self.query_one("#error", Static).update("")
        self._resize_editor()

    @on(Divider.Moved)
    def _on_divider_moved(self, event: Divider.Moved) -> None:
        editor = self.query_one("#message", TextArea)
        columns = self._text_columns - event.delta_x
        max_columns = self._max_text_columns(editor)
        self._text_columns = max(MIN_TEXT_COLUMNS, min(columns, max_columns))
        self._resize_editor()

    def _editor_chrome_width(self, editor: TextArea) -> int:
        return (
            editor.gutter_width
            + EDITOR_CHROME_WIDTH
            + editor.scrollbar_size_vertical
            + TEXT_MARGIN_COLUMNS
        )

    def _max_text_columns(self, editor: TextArea) -> int:
        workspace = self.query_one("#workspace", Horizontal)
        available = (
            workspace.content_size.width
            - DIVIDER_WIDTH
            - MIN_FILES_WIDTH
            - self._editor_chrome_width(editor)
        )
        return max(MIN_TEXT_COLUMNS, available)

    def _resize_editor(self) -> None:
        editor = self.query_one("#message", TextArea)
        editor.styles.width = self._text_columns + self._editor_chrome_width(
            editor
        )

    def _show_error(self, message: str) -> None:
        self.query_one("#error", Static).update(message)

    def action_commit(self) -> None:
        editor = self.query_one("#message", TextArea)
        message = editor.text.strip()
        if not message:
            self._show_error("Commit message is empty.")
            return

        try:
            self._commit(message)
        except GitError as exc:
            self._show_error(str(exc))
            return

        self.exit(True)

    def action_cancel(self) -> None:
        self.exit(False)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "commit":
            self.action_commit()
        elif event.button.id == "cancel":
            self.action_cancel()
