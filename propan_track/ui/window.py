"""One adaptive window. User actions bind to what was visible at press time."""

from collections import Counter

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from propan_track.localization import _
from propan_track import APP_NAME
from propan_track.core.cards import CardOutputs
from propan_track.core.models import PlaybackState
from propan_track.core.search import build_search_query, build_search_url, copy_formats
from propan_track.rules.session import PresentedFrames, SessionPublication
from propan_track.ui import dialogs
from propan_track.ui.actions import Actions, copy_button, describe, name
from propan_track.ui.card import CardGroup, CardSurface, Spread
from propan_track.ui.geometry import ACTION_HEIGHT, COMPACT, ICON_GAP, INSET, WINDOW_MIN_HEIGHT, WINDOW_MIN_WIDTH
from propan_track.ui.render import Encoder

CSS = """
.spread .track-artist {font-size: 1.16em; font-weight: 550;}
.spread:not(.high-contrast) .track-artist {color: color-mix(in srgb, var(--window-fg-color) 82%, transparent);}
.spread:not(.high-contrast) .track-details {color: color-mix(in srgb, var(--window-fg-color) 72%, transparent);}
.spread label:focus-visible {outline-color: currentColor;}
.shortcut-page .dim-label, .about-page .dim-label {opacity: max(75%, var(--dim-opacity));}
.about-value {font-weight: 700;}
.about-page button.version-copied image {color: var(--success-color);}
.shortcut-settings {min-height: 0; padding: 0 12px;}
.shortcut-disable {min-height: 32px; padding: 2px 12px;}
.shortcut-capture {border: none; border-radius: 12px; background: color-mix(in srgb, currentColor 5%, transparent); box-shadow: inset 0 0 0 1px color-mix(in srgb, currentColor 10%, transparent);}
.shortcut-capture:focus {outline: 2px solid color-mix(in srgb, var(--accent-color) 60%, transparent); outline-offset: -2px;}
.shortcut-key {padding: 6px 12px; min-width: 1em; border-radius: 6px; box-shadow: inset 0 0 0 1px color-mix(in srgb, currentColor 12%, transparent), 0 1px 2px rgba(0, 0, 0, 0.08);}
.shortcut-capture .compact .shortcut-key {padding: 6px;}
.title-editor textview, .title-editor text {background-color: transparent;}
splitbutton.primary label {font-weight: 600;}
splitbutton.primary > button {padding: 4px 8px;}
splitbutton.primary.suggested-action {background-color: color-mix(in srgb, var(--accent-bg-color) 87%, black);}
splitbutton.primary > menubutton > button {min-width: 32px; padding: 0 2px;}
.source-name {font-weight: 650;}
"""
# Use small type increments so one extra pixel of window width cannot
# enlarge a whole paragraph by 10–20 percent at once.
TYPE_STEPS = 10
CSS += "".join(f".size-{i} .spread {{font-size: {100 + 3*i}%;}}\n"
               f".size-{i} splitbutton.primary label {{font-size: {100 + i}%;}}\n"
               f".size-{i} splitbutton.primary > menubutton > button {{min-width: {32 + i}px;}}\n"
               for i in range(1, TYPE_STEPS + 1))
FORMAT_LABELS = {"text_with_link": _("Text with link"), "copy_link": _("Copy link")}
STATUS = {
    PlaybackState.NO_SOURCE: _("No sources"),
    PlaybackState.PLAYING: _("Playing"),
    PlaybackState.PAUSED: _("Paused"),
    PlaybackState.STOPPED: _("Stopped"),
    PlaybackState.DISCONNECTED: _("Source closed"),
}


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, application, controller):
        super().__init__(application=application, title=APP_NAME, default_width=660,
                         default_height=WINDOW_MIN_HEIGHT, width_request=WINDOW_MIN_WIDTH,
                         height_request=WINDOW_MIN_HEIGHT)
        self.cancel = Gio.Cancellable()
        self._handlers = {}
        self._menu_actions = []
        self.controller = controller
        self.secondary_window = None
        self.shown = None
        self.startup_focus_until = 0
        self.presented = PresentedFrames()
        self.paint_clock = self.paint_handler = None
        self.presentation_feedback = False
        self.event_hook = None
        self.locks = set()
        self.selection_timers = {}
        self.toast = None
        self.saved_timer = self.saved_file = None
        self.outputs = CardOutputs(Encoder(self))
        self.saving = False
        provider = self._css = Gtk.CssProvider()
        provider.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(self.get_display(), provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        self.text = copy_button(_("Copy text"), _("Text formats, search and source"),
                                _("Copy text to the clipboard"))
        self.image = copy_button(_("Copy card"), _("Card and cover art"),
                                 _("Copy PNG image to the clipboard"), pending=True)
        self.text.add_css_class("suggested-action")
        self.actions = Actions(self.text, self.image)
        self.spread = Spread(self.actions)
        self.type_step = 0
        root = CardSurface(self.spread)
        root.painted = self.presented.painted
        self.set_content(root)
        # Let the first narrow configure reach _header(). Otherwise the old
        # wide title plus the fixed status can impose a transient native
        # minimum before the optional title has had a chance to disappear.
        self.brand = Gtk.Label(label=APP_NAME, css_classes=["title"], single_line_mode=True,
                               ellipsize=Pango.EllipsizeMode.END)
        header = Adw.HeaderBar(title_widget=self.brand, css_classes=["flat"])
        root.append(header)
        context = Gtk.Box(spacing=ICON_GAP)
        self.source_status = Gtk.Label(xalign=0, single_line_mode=True, css_classes=["source-name"])
        self.source = Gtk.Label(xalign=0, single_line_mode=True, ellipsize=Pango.EllipsizeMode.END,
                                css_classes=["source-name"])
        # Match the menu button's text origin. The title supplies the trailing gap.
        self.static_source = Gtk.Label(xalign=0, single_line_mode=True,
                                       ellipsize=Pango.EllipsizeMode.END, css_classes=["source-name"])
        self.static_status = Gtk.Label(xalign=0, single_line_mode=True, css_classes=["source-name"])
        self.static_context = Gtk.Box(spacing=ICON_GAP, margin_start=10, margin_top=5, margin_bottom=5)
        self.static_context.append(self.static_status)
        self.static_context.append(self.static_source)
        self.source_status.bind_property("label", self.static_status, "label", 0)
        self.source.bind_property("label", self.static_source, "label", 0)
        context.append(self.source_status)
        context.append(self.source)
        context.append(Gtk.Image(icon_name="pan-down-symbolic",
                                 accessible_role=Gtk.AccessibleRole.PRESENTATION))
        self.sources = Gtk.MenuButton(child=context, css_classes=["flat"])
        source_box = Gtk.Box()
        source_box.append(self.static_context)
        source_box.append(self.sources)
        self.source_area = Adw.Clamp(child=source_box, unit=Adw.LengthUnit.PX)
        header.pack_start(self.source_area)
        self.menu = Gtk.MenuButton(icon_name="open-menu-symbolic", tooltip_text=_("Main menu"))
        name(self.menu, _("Main menu"))
        header.pack_end(self.menu)
        self.compact_status = Gtk.Label(margin_start=COMPACT)
        header.pack_start(self.compact_status)
        self.back_label = Gtk.Label()
        self.back = Gtk.Button(child=self.back_label)
        name(self.back, _("Back to current track"))
        self.waiting = False
        header.pack_end(self.back)
        # A bottom toast can cover even the duration of an ordinary track.
        # Show successful writes next to the menu, outside the scroll area.
        self.notice = Gtk.Box(spacing=COMPACT)
        self.saved_label = Gtk.Label()
        self.open_button = Gtk.Button(child=Gtk.Label(label=_("Open")))
        name(self.open_button, _("Open saved PNG"))
        self._listen(self.open_button, "clicked", self._open_saved)
        self.notice.append(self.saved_label)
        self.notice.append(self.open_button)
        self.notice.set_visible(False)
        header.pack_end(self.notice)
        self.overlay = Adw.ToastOverlay()
        body = CardGroup(self.overlay, self.spread)
        root.append(body)
        # Observe the actual space below the header. Remapping the focused
        # menu during a breakpoint transition can select the first label.
        self.content_size = Gtk.WidgetPaintable.new(body)
        self._listen(self.content_size, "invalidate-size", self._layout)
        self.scale_handler = self.get_settings().connect("notify::gtk-xft-dpi", self._layout)
        # Keep an artist and at least one headline line above wrapped actions.
        self.scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                         min_content_height=144, propagate_natural_height=True,
                                         overflow=Gtk.Overflow.HIDDEN)
        self.overlay.set_child(self.scroll)
        # GtkViewport otherwise scrolls a tall label to its last line on
        # the first mouse press, moving the word before the second click.
        self.scroll.set_child(Gtk.Viewport(child=self.spread, scroll_to_focus=False))
        self._bind(self.back, self._return_live)
        self._bind(self.text, lambda c: self.copy(c.track.combined_display))
        self._bind(self.image, lambda c: self.output(c, False))
        self._menus()
        for label in self.spread.labels:
            self._selection(label)
        # A WindowHandle around the body would also toggle on the painted
        # cover. Bubble from inert targets only, below the native header.
        self.background = (body, self.actions, self.overlay, self.scroll,
                           self.scroll.get_child(), self.spread, self.spread.block)
        self.free_click = False
        blank = Gtk.GestureClick(button=Gdk.BUTTON_PRIMARY)
        self._listen(blank, "pressed", self._blank)
        self._listen(blank, "released", self._clicked)
        body.add_controller(blank)
        drag = Gtk.GestureDrag(button=Gdk.BUTTON_PRIMARY)
        self._listen(drag, "drag-begin", self._begin)
        self._listen(drag, "drag-update", self._move)
        body.add_controller(drag)
        keys = Gtk.EventControllerKey()
        self._listen(keys, "key-pressed", self._escape)
        self.add_controller(keys)
        # Resolve the last presented scene before GTK changes a target's active
        # state, opens a menu or starts its own selectable-label gesture.
        press = Gtk.GestureClick(button=1, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        self._listen(press, "pressed", lambda *_: self.freeze(press))
        for event in ("released", "unpaired-release"):
            self._listen(press, event, lambda *_: GLib.idle_add(self.release, press))
        self.add_controller(press)
        capture_keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)

        captured_code = None
        generation = 0

        def key_capture(_, key, code, state):
            nonlocal captured_code, generation
            self.startup_focus_until = 0
            if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space) or (
                    key in (Gdk.KEY_c, Gdk.KEY_C) and state & Gdk.ModifierType.CONTROL_MASK):
                captured_code = code
                generation += 1
                self.freeze(capture_keys)
            return False

        def release_key(expected):
            # A repeat or a new press can precede the previous release idle.
            if generation == expected and capture_keys in self.locks:
                self.release(capture_keys)

        def key_released(_, key, code, state):
            if code == captured_code and capture_keys in self.locks:
                GLib.idle_add(release_key, generation)

        def activity_changed(*_):
            # A different window may receive the matching key-up.
            if not self.is_active():
                release_key(generation)

        self._listen(capture_keys, "key-pressed", key_capture)
        self._listen(capture_keys, "key-released", key_released)
        self._listen(self, "notify::is-active", activity_changed)
        self.add_controller(capture_keys)
        self.session_frame = None
        self.session_timer = None
        self.publication = SessionPublication()
        controller.changed = self._session_changed
        self._listen(self, "unmap", self._unmap)
        self._listen(self, "map", self._map)
        self._listen(self, "close-request", self._close)
        self._listen(application, "window-removed", self._removed)
        self.refresh()

    def _listen(self, source, signal, callback):
        # GTK can own the native sender after its Python wrapper disappears.
        self._handlers.setdefault(source, []).append(source.connect(signal, callback))

    def _disconnect(self, source):
        for handler in self._handlers.pop(source):
            source.disconnect(handler)

    def _removed(self, app, window):
        # Gtk.Window.destroy() can bypass close-request, even before first map.
        if window is self:
            self._close()

    def _layout(self, *_):
        width, height = self.get_width(), self.get_height()
        if not width or not height:
            return
        sp = Adw.LengthUnit.to_px(Adw.LengthUnit.SP, 1, self.get_settings())
        step = max(0, min(TYPE_STEPS, round((width/sp - 900)/80), round((height/sp - 420)/50)))
        if step != self.type_step:
            if self.type_step:
                self.get_content().remove_css_class(f"size-{self.type_step}")
            if step:
                self.get_content().add_css_class(f"size-{step}")
                self.spread.add_css_class("roomy")
            else:
                self.spread.remove_css_class("roomy")
            for button in self.actions.buttons:
                button.set_size_request(-1, ACTION_HEIGHT + step)
            self.type_step = step
        self._header()

    def _header(self):
        width = self.get_width()
        sp = Adw.LengthUnit.to_px(Adw.LengthUnit.SP, 1, self.get_settings())
        held = self.waiting or bool(self.shown and self.shown.held)
        compact = width < (380 if held else 310)*sp
        # The mode and return action have priority. Offer the file in
        # exactly one place, leaving the usual save menu unchanged.
        saved = (self.saved_file is not None and width >= 380*sp
                 and (not held or width >= 520*sp))
        # Even in an inactive window, hiding the focus widget can select
        # the first label and freeze updates. Open can disappear on resize.
        focused = self.get_focus()
        if (not saved and focused is self.open_button) or (not held and focused is self.back):
            self.menu.grab_focus()
        self.notice.set_visible(saved)
        self.lookup_action("open-saved").set_enabled(self.saved_file is not None)
        if self.shown:
            self._update_options(self.shown)
        self.back.set_visible(held)
        threshold = 340*sp
        if threshold > WINDOW_MIN_WIDTH and not self.brand.get_visible():
            threshold += INSET
        self.brand.set_visible(width >= threshold and not (held or saved))
        # Leave the title centered even for an arbitrarily long player name.
        limit = width
        if self.brand.get_visible():
            title = self.brand.measure(Gtk.Orientation.HORIZONTAL, -1).natural
            limit = (width - title)//2 - 2*COMPACT
        self.source_area.set_maximum_size(limit)
        self.source_area.set_tightening_threshold(limit)
        self.back_label.set_text(_("Back") if compact else _("Back to current track"))
        self.compact_status.set_visible(compact and held)
        if held:
            self.compact_status.set_text(_("Selected") if self.waiting else
                                         _("Edited") if self.shown.edited else _("Held"))
        self.saved_label.set_text(_("Done") if compact else _("Saved"))
        show_source = not (compact and held) and (not saved or width >= 380*sp)
        self.source_area.set_visible(show_source)
        self.sources.set_visible(show_source and self.sources.get_can_target())
        self.static_context.set_visible(show_source and not self.sources.get_can_target())

    def _map(self, *_):
        if not self.event_hook:
            # Emission hooks run before GTK's own surface handler picks the
            # target. A widget capture controller is already too late when a
            # not-yet-presented replacement has moved that target.
            self.event_hook = GObject.add_emission_hook(Gdk.Surface, "event", self._before_native_event)
        clock = self.get_frame_clock()
        if clock is not self.paint_clock:
            if self.paint_clock:
                self.paint_clock.disconnect(self.paint_handler)
            self.paint_clock = clock
            self.presentation_feedback = False
            self.paint_handler = clock.connect("after-paint", self._confirm_presentation)
            self.presented.reset(self.shown)
        if self.outputs.closed:
            self.outputs = CardOutputs(Encoder(self))
        self.refresh()

    def _unmap(self, *_):
        self.startup_focus_until = 0
        for timer in self.selection_timers.values():
            GLib.source_remove(timer)
        self.selection_timers.clear()
        self.locks.difference_update(owner for owner in tuple(self.locks) if isinstance(owner, Gtk.EventController))
        self._cancel_session_update()
        if self.outputs.save:
            self.saving = False
            self.locks.discard("save")
        self.outputs.close()
        self.outputs.encoder.stop()
        if self.toast:
            self.toast.dismiss()
        self._hide_saved()

    def _close(self, *_):
        if self.cancel.is_cancelled():
            return False
        self.cancel.cancel()
        # The queue only knows about preparation. A chooser or a write
        # can still own this lock after the queue has delivered its bytes.
        self.saving = False
        self.locks.discard("save")
        if self.secondary_window:
            self.secondary_window.close()
        self.controller.changed = lambda: None
        self._unmap()
        # Stop layout and input callbacks before detaching widgets or
        # removing the actions that _header and _present still look up.
        for source in tuple(self._handlers):
            self._disconnect(source)
        self.content_size.set_widget(None)
        self.get_settings().disconnect(self.scale_handler)
        if self.paint_clock:
            self.paint_clock.disconnect(self.paint_handler)
            self.paint_clock = self.paint_handler = None
        if self.event_hook:
            GObject.remove_emission_hook(Gdk.Surface, "event", self.event_hook)
            self.event_hook = None
        for action in self._menu_actions:
            key = action.get_name()
            if self.lookup_action(key) is action:
                self.remove_action(key)
        self._menu_actions.clear()
        Gtk.StyleContext.remove_provider_for_display(self.get_display(), self._css)
        self._css = None
        self.get_content().detach()
        self.spread.detach()
        self.actions.detach()
        self.overlay.unparent()
        return False

    def freeze(self, owner):
        self.startup_focus_until = 0
        if timer := self.selection_timers.pop(owner, None):
            GLib.source_remove(timer)
        if not self.locks:
            self._capture_card()
        self.locks.add(owner)
        self._cancel_session_update()

    def release(self, owner):
        if timer := self.selection_timers.pop(owner, None):
            GLib.source_remove(timer)
        self.locks.discard(owner)
        self.refresh()

    def _bind(self, button, action):
        main = button.get_child().get_parent() if isinstance(button, Adw.SplitButton) else button

        def state(widget, previous):
            if widget.get_state_flags() & Gtk.StateFlags.ACTIVE:
                self.freeze(widget)
            elif previous & Gtk.StateFlags.ACTIVE:
                GLib.idle_add(self.release, widget)

        def clicked(_):
            try:
                action(self._capture_card())
            finally:
                GLib.idle_add(self.release, main)

        self._listen(main, "activate", self.freeze)
        if main is not button:
            self._listen(button, "activate", lambda *_: self.freeze(main))
        self._listen(main, "state-flags-changed", state)
        self._listen(main, "unmap", self.locks.discard)
        self._listen(button, "clicked", clicked)

    def _clear_selection(self):
        for label in self.spread.labels:
            if label.get_selection_bounds()[0]:
                label.select_region(0, 0)
        self.refresh()

    def _return_live(self, card):
        self._clear_selection()
        if card.held:
            self.controller.toggle_hold(card)

    def _escape(self, _, key, code, state):
        if key != Gdk.KEY_Escape or self.get_visible_dialog() or any(
                w.get_popover().get_visible() for w in (self.sources, self.menu, self.text, self.image)):
            return False
        if self.saving or self.outputs.pending or self.locks:
            return True
        if any(label.get_selection_bounds()[0] for label in self.spread.labels):
            self._clear_selection()
        elif self.shown.held:
            self._return_live(self.shown)
        else:
            self.close()
        return True

    def _surface_press(self, gesture, x, y):
        # Include insensitive controls in picking. A disabled split button
        # must not become a handle when its player disappears.
        target = gesture.get_widget().pick(x, y, Gtk.PickFlags.INSENSITIVE)
        if (target not in self.background or self.get_visible_dialog()
                or gesture.get_device().get_source() == Gdk.InputSource.TOUCHSCREEN
                or gesture.get_current_event_state() & (Gtk.accelerator_get_default_mod_mask()
                                                        | Gdk.ModifierType.BUTTON2_MASK
                                                        | Gdk.ModifierType.BUTTON3_MASK)):
            # A button can consume release after the press bubbled here.
            # Reset now or GTK treats the next blank click as unpaired.
            gesture.reset()
            return None
        return target

    def _blank(self, gesture, count, x, y):
        first = self.free_click
        self.free_click = False
        target = self._surface_press(gesture, x, y)
        if target is None:
            return
        pos = gesture.get_widget().translate_coordinates(self.spread, x, y)
        if target is self.spread and self.spread.over_cover(*pos):
            return
        self.free_click = count == 1 or (count == 2 and first)

    def _clicked(self, gesture, count, x, y):
        if not self.free_click:
            return
        if count == 1:
            self._clear_selection()
        elif count == 2 and not self.is_fullscreen():
            self.free_click = False
            action = self.get_settings().props.gtk_titlebar_double_click
            surface = self.get_surface()
            if action == "toggle-maximize" and self.get_resizable():
                if surface.titlebar_gesture(Gdk.TitlebarGesture.DOUBLE_CLICK):
                    return
                if self.is_maximized():
                    self.unmaximize()
                else:
                    self.maximize()
            elif action == "minimize":
                self.minimize()
            elif action == "lower":
                surface.lower()
            elif action == "menu":
                surface.show_window_menu(gesture.get_current_event())

    def _begin(self, drag, x, y):
        if self._surface_press(drag, x, y):
            self.press_time = drag.get_current_event_time()

    def _move(self, drag, dx, dy):
        if not self.drag_check_threshold(0, 0, int(dx), int(dy)):
            return
        active, x, y = drag.get_start_point()
        if active and drag.set_state(Gtk.EventSequenceState.CLAIMED):
            self.free_click = False
            x, y = drag.get_widget().translate_coordinates(self, x, y)
            sx, sy = self.get_surface_transform()
            self.get_surface().begin_move(drag.get_device(), drag.get_current_button(),
                                          x-sx, y-sy, self.press_time)
        drag.reset()

    def _selection(self, label):
        # Capture before GTK places the cursor. The label still owns the
        # actual selection gesture, keyboard navigation and Ctrl+C.
        press = Gtk.GestureClick(button=1, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        self._listen(press, "pressed", lambda *_: self.freeze(press))

        def released(event, *_):
            if event == "cancel":
                return  # GtkLabel claims the press; its release still arrives.
            if press in self.locks:
                if label.has_focus() and not label.get_selection_bounds()[0]:
                    # Keep the word under a possible second click in place.
                    # Focus departure or a real selection ends this grace early.
                    if press not in self.selection_timers:
                        def finish():
                            self.selection_timers.pop(press, None)
                            self.release(press)
                            return GLib.SOURCE_REMOVE
                        delay = self.get_settings().props.gtk_double_click_time
                        self.selection_timers[press] = GLib.timeout_add(delay, finish)
                else:
                    GLib.idle_add(self.release, press)

        # GtkLabel claims clicks on press and replaces its own gesture
        # when selection is re-enabled after an empty card.
        events = ("released", "cancel", "unpaired-release")

        watched = []

        def watch_selection(*_):
            # The label replaces its private gesture on selectable changes.
            # Keep only the current subscriptions, including during remaps.
            for gesture in watched:
                self._disconnect(gesture)
            watched.clear()
            if label.get_selectable():
                for gesture in label.observe_controllers():
                    if isinstance(gesture, Gtk.GestureClick) and gesture is not press:
                        watched.append(gesture)
                        for event in events:
                            self._listen(gesture, event, lambda *args, event=event: released(event, *args))

        self._listen(label, "notify::selectable", watch_selection)
        watch_selection()
        for event in events:
            self._listen(press, event, lambda *args, event=event: released(event, *args))
        label.add_controller(press)
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)

        def escape(_, key, code, state):
            if key == Gdk.KEY_Escape and label.get_selection_bounds()[0]:
                self._clear_selection()
                return True
            return False

        self._listen(keys, "key-pressed", escape)
        self._listen(keys, "key-released", lambda *_: GLib.idle_add(self.refresh))
        label.add_controller(keys)
        self._listen(label, "copy-clipboard", lambda *_: self._text_intent())

        def entered(_):
            # Keyboard focus reveals the field from its beginning. Pointer
            # focus must leave the line under the pointer exactly in place.
            if press not in self.locks:
                adj = self.scroll.get_vadjustment()
                ok, bounds = label.compute_bounds(self.spread)
                if ok:
                    top = bounds.get_y()
                    adj.clamp_page(top, top + min(bounds.get_height(), adj.get_page_size()))
            GLib.idle_add(self.refresh)

        focus = Gtk.EventControllerFocus()
        self._listen(focus, "enter", entered)
        self._listen(focus, "leave", lambda *_: GLib.idle_add(self.release, press))
        label.add_controller(focus)

    def _popup(self, widget):
        model = Gio.Menu()
        popup = Gtk.PopoverMenu.new_from_model(model)
        widget.set_popover(popup)

        def visible(*_):
            if popup.get_visible():
                if widget is not self.sources and (widget is not self.menu or self.shown.usable):
                    self.freeze(popup)
            else:
                GLib.idle_add(self._closed_menu, popup)

        self._listen(popup, "notify::visible", visible)
        return model

    def _closed_menu(self, popup):
        if not popup.get_visible():
            self.release(popup)
            if popup is self.menu.get_popover() and not self.cancel.is_cancelled():
                self._update_options(self.shown)

    def _menus(self):
        self.player_menu = self._popup(self.sources)
        # Sample duplicate-name details on opening. Never rebuild open rows
        # in response to background metadata or an owner replacement.
        self._listen(self.sources.get_popover(), "show", lambda *_: self._update_players(opening=True))
        self.options = self._popup(self.menu)
        self.formats = self._popup(self.text)
        self.edit_commands = self.text_commands = None
        self.edits = Gio.Menu()
        self.options.append_section(None, self.edits)
        app = Gio.Menu()
        app.append(_("Keyboard shortcut…"), "win.shortcut")
        app.append(_("About"), "win.about")
        app.append(_("Quit"), "app.quit")
        self.options.append_section(None, app)
        self.files = self._popup(self.image)
        self.card_files = Gio.Menu()
        self.card_files.append(_("Save card"), "win.save")
        self.art_files = Gio.Menu()
        self.art_files.append(_("Copy cover art"), "win.copy-art")
        self.art_files.append(_("Save cover art"), "win.save-art")
        self.player_action = Gio.SimpleAction.new_stateful("player", GLib.VariantType("s"),
                                                          GLib.Variant("s", ""))
        self._listen(self.player_action, "activate", self._choose_player)
        self.add_action(self.player_action)
        self._menu_actions.append(self.player_action)
        self.players = None

        def bind(key, callback, typed=False):
            action = Gio.SimpleAction.new(key, GLib.VariantType("s") if typed else None)
            self._listen(action, "activate", lambda _, arg: callback(self._capture_card(), arg.unpack() if arg else None))
            self.add_action(action)
            self._menu_actions.append(action)

        bind("format", lambda c, field: self.copy(copy_formats(c.track).get(field)), True)
        bind("save", lambda c, _: self.output(c, True))
        bind("copy-art", lambda c, _: self.output(c, False, artwork=True))
        bind("save-art", lambda c, _: self.output(c, True, artwork=True))
        bind("open-saved", lambda *_: self._open_saved(None))
        bind("hold", lambda c, _: self.controller.toggle_hold(c))
        bind("edit", lambda c, _: dialogs.edit(self, c))
        bind("reset", lambda c, _: self.controller.reset(c))
        bind("open", lambda c, _: dialogs.open_uri(self, c.track.http_source_uri))
        bind("search", lambda c, _: dialogs.open_uri(self, build_search_url(build_search_query(c.track))))
        bind("shortcut", lambda *_: dialogs.shortcut(self))
        bind("about", lambda *_: dialogs.about(self))

    def _choose_player(self, action, value):
        # A menu can outlive the owner of a well-known bus name.
        token = value.unpack()
        source_id = None
        if token:
            for player in self.controller.state.sources:
                if str(player.incarnation) == token:
                    source_id = player.source_id
                    break
            else:
                self.feedback(_("Source closed. Choose another source."))
                return
        self.controller.select(source_id)
        if self.session_timer or self.session_frame:
            self.refresh()

    @staticmethod
    def _item(menu, text, action, value):
        item = Gio.MenuItem.new(text, None)
        item.set_action_and_target_value(action, GLib.Variant("s", value))
        menu.append_item(item)

    def _update_players(self, *, opening=False):
        if not opening and self.sources.get_popover().get_visible():
            return
        state = self.controller.state
        sources = state.menu_sources
        counts = Counter(p.display_name for p in sources)
        current = (state.manual_source_id, [
            (p.incarnation, p.display_name, p.playback_state,
             (p.snapshot.title_display or p.snapshot.artists_display) if counts[p.display_name] > 1 else None)
            for p in sources
        ])
        if current == self.players:
            return
        self.players = current
        selected = str(state.selected.incarnation) if state.manual_source_id else ""
        self.player_action.set_state(GLib.Variant("s", selected))
        self.player_menu.remove_all()
        self._item(self.player_menu, _("Automatic"), "win.player", "")
        for incarnation, title, status, detail in current[1]:
            if counts[title] > 1:
                if len(title) > 17:
                    title = title[:16] + "…"
                title += f" {incarnation}"
                if detail:
                    title += " · " + detail
            title = " ".join(title.split())
            if len(title) > 29:
                title = title[:28] + "…"
            title = title.replace("_", "__")
            self._item(self.player_menu, f"{title} · {STATUS[status]}", "win.player", str(incarnation))

    def _update_options(self, card):
        # Never change commands underneath an open About/Quit menu.
        show_file = self.saved_file is not None and not self.notice.get_visible()
        commands = card.usable, card.held, card.edited, show_file
        if self.menu.get_popover().get_visible() or self.edit_commands == commands:
            return
        self.edit_commands = commands
        self.edits.remove_all()
        if card.usable:
            if not card.held:
                self.edits.append(_("Hold card"), "win.hold")
            self.edits.append(_("Edit details…"), "win.edit")
            if card.edited:
                self.edits.append(_("Reset edits"), "win.reset")

        if show_file:
            self.edits.append(_("Open saved PNG"), "win.open-saved")

    def _update_formats(self, card):
        # Items target field names. Their values come from the captured card.
        fields = tuple(copy_formats(card.track))
        commands = card.usable, fields, bool(card.track.http_source_uri)
        if self.text_commands == commands:
            return
        self.text_commands = commands
        self.formats.remove_all()
        if fields:
            formats = Gio.Menu()
            for field in fields:
                self._item(formats, FORMAT_LABELS[field], "win.format", field)
            self.formats.append_section(None, formats)
        if card.usable:
            links = Gio.Menu()
            if card.track.http_source_uri:
                links.append(_("Open source"), "win.open")
            links.append(_("Search in browser"), "win.search")
            self.formats.append_section(None, links)

    def _cancel_session_update(self):
        if self.session_frame:
            self.remove_tick_callback(self.session_frame)
            self.session_frame = None
        if self.session_timer:
            GLib.source_remove(self.session_timer)
        self.session_timer = None
        self.publication.cancel()

    def _session_changed(self):
        # A browser can publish pause, empty metadata, a temporary icon and
        # the next song separately. Sample the latest card once, never move
        # the deadline forward, and keep actions bound to the visible card.
        if self.session_frame and self.publication.deadline is not None:
            return  # An expired batch already owns the next GTK tick.
        card = self.controller.card
        previous_deadline = self.publication.deadline
        delay = self.publication.delay(self.shown, card, GLib.get_monotonic_time() // 1000,
                                       active=self.get_mapped() and not self.locks and not self.waiting)
        if delay:
            if self.session_frame:
                self.remove_tick_callback(self.session_frame)
                self.session_frame = None
            if self.session_timer and previous_deadline != self.publication.deadline:
                GLib.source_remove(self.session_timer)
                self.session_timer = None
            if not self.session_timer:
                self.session_timer = GLib.timeout_add(delay, self._flush_session)
        elif self.session_timer and self.publication.deadline is not None:
            GLib.source_remove(self.session_timer)
            self._flush_session()
        else:
            self.refresh()

    def _flush_session(self):
        self.session_timer = None
        self._queue_frame()

    def refresh(self):
        self._cancel_session_update()
        self._queue_frame()

    def _queue_frame(self):
        if self.locks or self.cancel.is_cancelled():
            return
        if self.get_mapped() and self.shown is not None:
            # Commit labels and their action identity together immediately
            # before GTK lays out/paints the next frame. Input before that
            # frame can still lock and capture the previously presented card.
            self.session_frame = self.add_tick_callback(self._present_frame)
            self.queue_draw()
        else:
            self._present()

    def _present_frame(self, widget, clock):
        self.session_frame = None
        self.publication.cancel()
        self._present()
        return GLib.SOURCE_REMOVE

    def _confirm_presentation(self, *_):
        clock = self.get_frame_clock()
        if not clock:
            return
        now = GLib.get_monotonic_time()
        completed = {}
        fallback = {}
        for frame, _ in self.presented.frames:
            timing = clock.get_timings(frame)
            if timing and timing.get_complete() and 0 < timing.get_presentation_time() <= now:
                completed[frame] = timing.get_presentation_time()
            elif timing and timing.get_complete() and not timing.get_presentation_time():
                fallback[frame] = timing.get_frame_time()
        self.presentation_feedback |= bool(completed)
        # Some backends expose draw completion only. Keep them functional,
        # without labelling this fallback as verified native presentation.
        if not self.presentation_feedback:
            completed.update(fallback)
        self.presented.confirm(completed)

    def visible_card(self):
        self._confirm_presentation()
        # Original fields/URLs and an artwork-pending flag can refine an
        # otherwise identical scene without producing native surface damage.
        equivalent = self.shown and self.presented.equivalent(
            self.shown, decorated=not self.spread.style.get_high_contrast(),
            artwork_visible=self.spread.art_bounds is not None)
        return self.shown if equivalent else self.presented.visible

    def _before_native_event(self, *args):
        surface = next((arg for arg in args if isinstance(arg, Gdk.Surface)), None)
        if surface is self.get_surface() and not self.locks and not self.cancel.is_cancelled():
            visible = self.visible_card()
            if visible is not None and visible != self.shown:
                self._present(visible)
                root = self.get_content()
                root.allocate(root.get_width(), root.get_height(), -1, None)
                GLib.idle_add(self.refresh)
        return True  # Retain the hook; GTK still receives the original event.

    def _capture_card(self):
        if not self.locks:
            visible = self.visible_card()
            if visible is not None and visible != self.shown:
                self._present(visible)
        return self.shown

    def _present(self, card=None):
        if self.locks or self.cancel.is_cancelled():
            return
        card = self.controller.card if card is None else card
        # Window focus survives switching applications. Moving keyboard focus
        # within this window or clearing the selection resumes live updates.
        focused = self.get_focus()
        selecting = focused in self.spread.labels and focused.get_selection_bounds()[0]
        waiting = bool(selecting and self.shown and not self.shown.held
                       and not card.held and self.shown != card)
        if waiting and not self.waiting:
            self._announce(_("Text selected. Press Escape to refresh the card."))
        self.waiting = waiting
        if waiting:
            card = self.shown
        self._update_players()
        manual, choices = self.players  # Keep the button while its menu is open.
        choose = not card.held and (len(choices) > 1 or manual is not None)
        self.sources.set_can_target(choose)
        if not self.shown or self.shown.track != card.track or self.shown.held != card.held:
            self._update_formats(card)
        if self.shown and self.shown.text_key != card.text_key:
            self.scroll.get_vadjustment().set_value(0)
            self.text.get_child().state("normal")
        if self.shown and self.shown.image_key != card.image_key and not self.outputs.pending:
            self.image.get_child().state("normal")
        self.shown = card
        if not self.get_mapped():
            self.presented.reset(card)
        source = " ".join((card.track.source_name or "").split())
        status = (_("Details edited") if card.edited else _("Card held")) if card.held else STATUS[card.status]
        if waiting:
            status = _("Text selected")
        description = (_("Clear the selection and show the latest details") if waiting else
                       _("Release the track details and cover art. Playback will not change."))
        summary = f"{source} · {status}" if source else status
        self.compact_status.set_tooltip_text(summary)
        describe(self.compact_status, source)
        self.back.set_tooltip_text(_("Back to current track · {source}\n{description}").format(
            source=source, description=description))
        describe(self.back, description)
        playing = not (waiting or card.held) and card.status == PlaybackState.PLAYING
        # A separate non-ellipsized status has priority over an arbitrary source
        # name. It is readable with reduced motion, high contrast or no artwork.
        self.source_status.set_text(status + (" ·" if source else ""))
        self.source.set_text(source)
        self.source.set_visible(bool(source))
        self.static_source.set_visible(bool(source))
        self.sources.set_tooltip_text(summary)
        self.static_source.set_tooltip_text(summary if source else None)
        describe(self.static_source, status if playing and source else _("Source"))
        describe(self.static_status, _("Source"))
        name(self.sources, _("Select source"))
        describe(self.sources, summary)
        self._header()
        # A disappearing title or disabled split button can leave GTK with
        # no keyboard target. Keep Tab and Escape usable through that change.
        if not card.usable and focused and (focused in self.spread.labels
                                             or focused.is_ancestor(self.actions)):
            self.menu.grab_focus()
        self.text.set_sensitive(card.usable)
        if card.usable and self.startup_focus_until:
            if (GLib.get_monotonic_time() < self.startup_focus_until
                    and (not focused or focused.is_ancestor(self.menu))):
                self.text.get_child().get_parent().grab_focus()
            self.startup_focus_until = 0
        self.image.set_sensitive(card.usable)
        has_art = card.can_export_artwork
        if self.files.get_n_items() != (2 if has_art else 1):
            self.files.remove_all()
            self.files.append_section(None, self.card_files)
            if has_art:
                self.files.append_section(None, self.art_files)
        for action in ("copy-art", "save-art"):
            self.lookup_action(action).set_enabled(has_art)
        for action in ("save", "search", "edit"):
            self.lookup_action(action).set_enabled(card.usable)
        self.lookup_action("hold").set_enabled(card.usable and not card.held)
        self.lookup_action("reset").set_enabled(card.edited)
        for action in ("format", "open"):
            self.lookup_action(action).set_enabled(card.usable and bool(card.track.http_source_uri))
        self.spread.display(card)

    def _announce(self, message):
        # GTK 4.18 may install its test backend when the accessibility bus
        # is missing. Announcing on a realized GtkTestATContext crashes GTK.
        context = self.get_at_context()
        if context and context.__gtype__.name != "GtkTestATContext":
            self.announce(message, Gtk.AccessibleAnnouncementPriority.MEDIUM)

    def feedback(self, message, timeout=8, saved_file=None):
        if self.cancel.is_cancelled() or not self.get_mapped():
            return
        if self.toast:
            self.toast.dismiss()
        if saved_file is None:
            self.toast = Adw.Toast(title=message, timeout=timeout)
            self.overlay.add_toast(self.toast)
            return
        self._hide_saved()
        self.saved_file = saved_file
        self._header()
        announcement = (_("{message}. Open it from the header bar.") if self.notice.get_visible() else
                        _("{message}. Open it from the main menu."))
        self._announce(announcement.format(message=message))
        self.saved_timer = GLib.timeout_add_seconds(timeout, self._expire_saved)

    def _expire_saved(self):
        if self.menu.get_popover().get_visible():
            return True
        if self.open_button.has_focus() or self.open_button.get_state_flags() & (
                Gtk.StateFlags.ACTIVE | Gtk.StateFlags.PRELIGHT):
            return True
        self._hide_saved()
        return False

    def _hide_saved(self):
        if self.saved_timer:
            GLib.source_remove(self.saved_timer)
            self.saved_timer = None
            self.saved_file = None
            if not self.cancel.is_cancelled():
                self._header()

    def _open_saved(self, button):
        target = self.saved_file
        self._hide_saved()
        if target:
            dialogs.open_file(self, target)

    def _text_intent(self):
        self.outputs.cancel_copy()
        if not self.outputs.pending and self.image.get_child().get_visible_child_name() == "busy":
            self.image.get_child().state("normal")

    def copy_plain_text(self, text):
        """Supersede pending clipboard images without touching an independent save."""
        self._text_intent()
        try:
            return self.get_clipboard().set_content(Gdk.ContentProvider.new_for_value(text))
        except GLib.Error:
            return False

    def copy(self, text):
        if not text:
            return
        if self.copy_plain_text(text):
            self.text.get_child().state("done")
            self._announce(_("Text copied"))
        else:
            self.feedback(_("Could not copy the text. Try again."))

    def output(self, card, save, *, artwork=False):
        if self.outputs.closed or not card.usable or (artwork and not card.can_export_artwork):
            return
        card = card.capture()
        if save:
            if self.saving:
                return
            self._hide_saved()
            self.saving = True
            self.freeze("save")
        self.image.get_child().state("busy")

        def ready(output):
            same = card.image_key == self.shown.image_key
            caption = self.image.get_child()
            if not self.outputs.pending and caption.get_visible_child_name() == "busy":
                caption.state("normal")
            if not output:
                if save:
                    self.saved()
                self.feedback(_("Could not prepare the cover art. Try again.") if artwork else
                              _("Could not prepare the card. Try again."))
            elif save:
                try:
                    dialogs.SaveDialog(self, card, output, artwork=artwork)
                except Exception:
                    self.saved()
                    raise
            elif dialogs.publish(self.get_clipboard(), output):
                if artwork:
                    if same:
                        caption.state("done")
                        self._announce(_("Cover art copied"))
                    else:
                        self.feedback(_("Copied the cover art from before the card update"))
                    return
                if not same:
                    if card.text_key == self.shown.text_key:
                        self.feedback(_("Copied the card with shortened text and the previous cover art")
                                      if output.abbreviated else _("Copied the card with the previous cover art"))
                    else:
                        self.feedback(_("Copied the previous track’s card with shortened text")
                                      if output.abbreviated else _("Copied the previous track’s card"))
                    return
                caption.state("done")
                if output.abbreviated:
                    self.feedback(_("Card copied with shortened text"))
                else:
                    self._announce(_("Card copied"))
            else:
                self.feedback(_("Could not copy the cover art. Try again.") if artwork else
                              _("Could not copy the card. Try again."))

        self.outputs.request(card, save, ready, artwork=artwork)

    def saved(self):
        self.saving = False
        self.release("save")
