"""Layout `inspector`: the video and a panel that follows the state.

The top part (map choice and view toggles) stays. Below it one page shows: live,
snapshot, selected base (with its wounds), selected token (image, rings,
distance), or selected hatchway or breach point. The name fix is a list in the panel, with the crop
of the base and the scores, so the shell popup is off here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QLabel, QStackedWidget, QToolButton, QVBoxLayout, QWidget

from ...live import ACTIONS, Action
from ..parts import CandidateList, CopyList, DebugView, LightControl, MapPicker, OpeningControl, OperativeList, VideoWidget, WoundsControl, action_control, aim_texts, distance_label, light_title, locating, model_text, panel_side, ring_controls, show_action_state, show_reference, token_title

if TYPE_CHECKING:
    from . import Shell

ACTION_BY_ID = {a.id: a for a in ACTIONS}
PANEL_WIDTH = 340
CROP_HEIGHT = 220
OPENING_NAMES = {"hatchway": "Hatchway", "breach": "Breach point"}


def page_for(state: dict[str, Any]) -> str:
    """The base page also in the live video: the bases of the last snapshot stay there."""
    if locating(state):
        return "adding"
    if state["selected"] is not None:
        return "selected"
    if state["selected_opening"] is not None:
        return "opening"
    if state["selected_light"] is not None:
        return "light"
    if state["selected_token"] is not None:
        return "token"
    return "live" if state["mode"] == "live" else "snapshot"


def summary_text(state: dict[str, Any]) -> str:
    if state["snapshot_ok"] is False:
        return "Snapshot failed"
    bases = state["bases"]
    if not state["naming"]:
        return f"{len(bases)} bases"
    named = sum(b["label"] is not None for b in bases)
    return f"{named}/{len(bases)} named, {state['unconfirmed']} not confirmed"


class InspectorLayout:
    name: ClassVar[str] = "inspector"
    name_popup: ClassVar[bool] = False

    def __init__(self) -> None:
        self.controls: list[tuple[Action, QAbstractButton]] = []  # one action can be on two pages
        self.pages: dict[str, QWidget] = {}

    def build(self, shell: Shell, options: dict[str, Any]) -> QWidget:
        side = panel_side(options)
        debug_open = options.get("debug_open", False)
        if not isinstance(debug_open, bool):
            raise ValueError(f"debug_open must be true or false, not {debug_open!r}")
        self.shell = shell
        root = QWidget()
        row = QHBoxLayout(root)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(shell.new_video(), 1)
        row.insertWidget(0 if side == "left" else 1, self._panel(debug_open), 0)
        return root

    def _panel(self, debug_open: bool) -> QWidget:
        panel = QWidget()
        panel.setFixedWidth(PANEL_WIDTH)
        column = QVBoxLayout(panel)
        self.map_picker = MapPicker(self.shell.dispatch)
        column.addWidget(self.map_picker)
        self._add_controls(column, "view.top_down", "view.grid", "view.terrain", "view.zones", "view.keys", "view.light", "view.marks", "measure.walls")
        modes = QHBoxLayout()  # what the video shows
        column.addLayout(modes)
        self._add_controls(modes, "view.live", "view.snapshot", "view.minimap")
        self.stack = QStackedWidget()
        for name, make in (("live", self._live_page), ("snapshot", self._snapshot_page), ("adding", self._adding_page), ("selected", self._selected_page), ("opening", self._opening_page), ("light", self._light_page), ("token", self._token_page)):
            self.pages[name] = page = QWidget()
            make(QVBoxLayout(page))
            self.stack.addWidget(page)
        column.addWidget(self.stack, 1)
        self.debug_toggle = QToolButton()
        self.debug_toggle.setText("Debug")
        self.debug_toggle.setCheckable(True)
        self.debug_toggle.setChecked(debug_open)
        self.debug_toggle.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.debug = DebugView()
        self.debug.setVisible(debug_open)
        self.debug_toggle.toggled.connect(self.debug.setVisible)
        column.addWidget(self.debug_toggle)
        column.addWidget(self.debug)
        return panel

    def _add_controls(self, column: QVBoxLayout, *action_ids: str) -> None:
        for action_id in action_ids:
            action = ACTION_BY_ID[action_id]
            control = action_control(action, self.shell.dispatch)
            column.addWidget(control)
            self.controls.append((action, control))

    def _live_page(self, column: QVBoxLayout) -> None:
        self._add_controls(column, "snapshot.name", "token.locate")
        self.reference_label = QLabel()
        column.addWidget(self.reference_label)
        self._add_controls(column, "reference.take", "reference.clear", "reference.align", "reference.light", "frame.save", "state.save")
        column.addStretch(1)

    def _snapshot_page(self, column: QVBoxLayout) -> None:
        self.summary = QLabel()
        column.addWidget(self.summary)
        self.operatives = OperativeList(self.shell.dispatch)
        column.addWidget(self.operatives, 1)
        self._add_controls(column, "base.add", "token.locate", "names.accept", "names.reject", "names.undo", "snapshot.name", "frame.save")

    def _adding_page(self, column: QVBoxLayout) -> None:
        self.aim_title = QLabel()
        column.addWidget(self.aim_title)
        self.aim_hint = QLabel()
        self.aim_hint.setWordWrap(True)
        column.addWidget(self.aim_hint)
        self.aim_crop = VideoWidget()
        self.aim_crop.setMinimumSize(100, 100)
        self.aim_crop.setFixedHeight(CROP_HEIGHT)
        column.addWidget(self.aim_crop)
        column.addStretch(1)

    def _selected_page(self, column: QVBoxLayout) -> None:
        self.base_title = QLabel()
        column.addWidget(self.base_title)
        self.model = QLabel()  # the model (counts_as variant), in italics
        font = self.model.font()
        font.setItalic(True)
        self.model.setFont(font)
        column.addWidget(self.model)
        self.crop = VideoWidget()
        self.crop.setMinimumSize(100, 100)
        self.crop.setFixedHeight(CROP_HEIGHT)
        column.addWidget(self.crop)
        self.wounds = WoundsControl(self.shell.dispatch)
        column.addWidget(self.wounds)
        grid, rings = ring_controls(self.shell.dispatch)
        column.addWidget(grid)
        self.controls.extend(rings)
        move_row = QHBoxLayout()
        column.addLayout(move_row)
        self._add_controls(move_row, "measure.move")
        move_row.addSpacing(16)
        self._add_controls(move_row, "measure.avoid_melee")
        self.distance = QLabel()
        self.distance.setWordWrap(True)
        column.addWidget(self.distance)
        self.candidates = CandidateList(self.shell.dispatch)
        column.addWidget(self.candidates, 1)
        self.copies_title = QLabel("Change ID")
        column.addWidget(self.copies_title)
        self.copies = CopyList(self.shell.dispatch)  # only for a type with more than one copy in play
        column.addWidget(self.copies, 0)
        self._add_controls(column, "base.remove")

    def _opening_page(self, column: QVBoxLayout) -> None:
        self.opening_title = QLabel()
        column.addWidget(self.opening_title)
        self.opening = OpeningControl(self.shell.dispatch)
        column.addWidget(self.opening)
        self._add_controls(column, "base.deselect")
        column.addStretch(1)

    def _light_page(self, column: QVBoxLayout) -> None:
        row = QHBoxLayout()
        self.light_title = QLabel()
        row.addWidget(self.light_title, 0)
        row.addStretch(1)
        column.addLayout(row)
        self.light = LightControl(self.shell.dispatch, CROP_HEIGHT, title_row=row)
        column.addWidget(self.light)
        self._add_controls(column, "base.deselect")
        column.addStretch(1)

    def _token_page(self, column: QVBoxLayout) -> None:
        self.token_title = QLabel()
        column.addWidget(self.token_title)
        self.token_crop = VideoWidget()
        self.token_crop.setMinimumSize(100, 100)
        self.token_crop.setFixedHeight(CROP_HEIGHT)
        column.addWidget(self.token_crop)
        grid, rings = ring_controls(self.shell.dispatch)
        column.addWidget(grid)
        self.controls.extend(rings)
        self.token_distance = QLabel()
        self.token_distance.setWordWrap(True)
        column.addWidget(self.token_distance)
        self._add_controls(column, "token.remove", "base.deselect")
        column.addStretch(1)

    def on_state(self, state: dict[str, Any]) -> None:
        for action, control in self.controls:
            show_action_state(control, action, state)
        self.map_picker.show_state(state)
        self.debug.show_state(state)
        page = page_for(state)
        self.stack.setCurrentWidget(self.pages[page])
        if page == "live":
            show_reference(self.reference_label, state)
        elif page == "snapshot":
            self.summary.setText(summary_text(state))
            self.operatives.show_state(state)
        elif page == "adding":
            title, hint = aim_texts(state)
            self.aim_title.setText(title)
            self.aim_hint.setText(hint)
            self.aim_crop.set_image(self.shell.selected_crop())
        elif page == "opening":
            self.opening_title.setText(OPENING_NAMES.get(state["selected_opening"]["kind"], state["selected_opening"]["kind"]))
            self.opening.show_state(state)
        elif page == "light":
            self.light_title.setText(light_title(state))
            self.light.show_state(state, self.shell.selected_crop())
        elif page == "token":
            self.token_title.setText(token_title(state))
            crop = self.shell.selected_crop()
            self.token_crop.setVisible(crop is not None)
            self.token_crop.set_image(crop)
            distance = state["distance"]
            self.token_distance.setText("Right click a base or a token to measure to." if distance is None else distance_label(distance))
        else:
            base = state["bases"][state["selected"]]
            self.base_title.setText(f"{base['diameter_mm']:g} mm base")
            crop = self.shell.selected_crop()
            self.crop.setVisible(crop is not None)
            self.crop.set_image(crop)
            self.wounds.show_state(state)
            distance = state["distance"]
            self.distance.setText("Right click a base or a token to measure to." if distance is None else distance_label(distance))
            self.distance.setVisible(not state["movement"])
            self.candidates.show_state(state)
            self.copies.show_state(state)
            self.copies.setVisible(bool(state["copy_choices"]))
            self.copies_title.setVisible(bool(state["copy_choices"]))
            model = model_text(state)
            self.model.setText(model)
            self.model.setVisible(bool(model))
