from __future__ import annotations

from collections.abc import Callable
from typing import ClassVar, override

from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Footer, Static, TextArea

from .git import GitError

TEXT_COLUMNS = 80
# Round border (2) and horizontal padding (2). The scrollbar, when shown, is
# added separately so the text area can stay exactly TEXT_COLUMNS wide.
EDITOR_CHROME_WIDTH = 4

CommitFunc = Callable[[str], object]


class CommitApp(App[bool]):
    """Edit an AI-generated commit message and commit it."""

    CSS = """
    Screen {
        align: center middle;
    }

    #dialog {
        width: auto;
        height: 1fr;
        padding: 1;
    }

    #message {
        width: 84;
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

    def __init__(self, message: str, commit: CommitFunc) -> None:
        super().__init__()
        self._message = message
        self._commit = commit

    @override
    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield TextArea(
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

    def _resize_editor(self) -> None:
        editor = self.query_one("#message", TextArea)
        editor.styles.width = (
            TEXT_COLUMNS
            + editor.gutter_width
            + EDITOR_CHROME_WIDTH
            + editor.scrollbar_size_vertical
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
