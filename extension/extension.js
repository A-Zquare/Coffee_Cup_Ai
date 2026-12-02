import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

const DESKTOP_ID = 'io.github.coffe-cup-ai.desktop';
const SOCKET_NAME = 'coffe-cup-ai.sock';
const ICON_SVG = '/usr/share/icons/hicolor/scalable/apps/io.github.coffe-cup-ai.svg';

const AssistantPanelButton = GObject.registerClass(
    class AssistantPanelButton extends PanelMenu.Button {
        _init(extension) {
            super._init(0.0, 'Coffee AI', false);
            this._extension = extension;

            const box = new St.BoxLayout({style_class: 'panel-status-menu-box'});
            const iconProps = GLib.file_test(ICON_SVG, GLib.FileTest.EXISTS)
                ? {gicon: Gio.icon_new_for_string(ICON_SVG), icon_size: 22}
                : {icon_name: 'io.github.coffe-cup-ai', style_class: 'system-status-icon', icon_size: 22};
            box.add_child(new St.Icon(iconProps));
            this.add_child(box);

            this.accessible_name = 'Mini AI Assistant — Open New, Recent, Old, Search Panel';
            if (typeof this.set_tooltip_text === 'function')
                this.set_tooltip_text('Mini AI Assistant');

            this._buildRightClickMenu();
        }

        _buildRightClickMenu() {
            for (const [label, cmd, live] of [['Open Assistant', 'toggle', false], ['New Conversation', 'new_conversation', false], ['Quit Assistant', 'quit', true]]) {
                const item = new PopupMenu.PopupMenuItem(label);
                item.connect('activate', () => (live ? this._extension.sendIfRunning(cmd) : this._extension.triggerAssistant(cmd)));
                this.menu.addMenuItem(item);
            }
        }

        vfunc_event(event) {
            const t = event.type();
            if (t === Clutter.EventType.TOUCH_BEGIN || (t === Clutter.EventType.BUTTON_PRESS && event.get_button() === 1)) {
                this.menu.close();
                this._extension.triggerAssistant('toggle');
                return Clutter.EVENT_STOP;
            }
            if (t === Clutter.EventType.BUTTON_PRESS && event.get_button() === 3) {
                this.menu.toggle();
                return Clutter.EVENT_STOP;
            }
            return super.vfunc_event(event);
        }
    }
);

export default class MiniAIPanelExtension extends Extension {
    enable() {
        this._indicator = new AssistantPanelButton(this);
        Main.panel.addToStatusArea(
            this.uuid,
            this._indicator,
            this._rightBoxPosition(),
            'right'
        );
        this._timers = new Set();
        this._windowCreatedId = global.display.connect('window-created', (_d, win) => {
            this._anchorIfAssistant(win, false);
        });
        this._windowMapId = global.window_manager.connect('map', (_wm, actor) => {
            if (actor?.meta_window)
                this._anchorIfAssistant(actor.meta_window, true);
        });
        this._focusWindowId = global.display.connect('notify::focus-window', () => {
            this._anchorIfAssistant(global.display.focus_window, false);
        });
        this._panelMenuSignals = [];
        for (const key of ['quickSettings', 'aggregateMenu', 'dateMenu']) {
            const menu = Main.panel.statusArea[key]?.menu;
            if (menu) {
                const id = menu.connect('open-state-changed', (_m, open) => {
                    if (open)
                        this.sendIfRunning('hide');
                });
                this._panelMenuSignals.push([menu, id]);
            }
        }
    }

    _anchorIfAssistant(win, animate = false) {
        if (!win)
            return;
        const wmClass = (win.get_wm_class() || '').toLowerCase();
        const title = (win.get_title() || '').toLowerCase();
        if (!wmClass.includes('coffe-cup-ai') && !wmClass.includes('coffee') && !title.includes('coffee'))
            return;
        let alive = true;
        let attempts = 0;
        const initActor = animate ? win.get_compositor_private() : null;
        if (initActor)
            initActor.opacity = 0;
        const unmId = win.connect('unmanaged', () => { alive = false; });
        const place = () => {
            if (!alive || ++attempts > 15) {
                if (initActor) initActor.opacity = 255;
                return GLib.SOURCE_REMOVE;
            }
            try {
                const monitor = Main.layoutManager.primaryMonitor;
                if (!monitor)
                    return GLib.SOURCE_REMOVE;
                const rect = win.get_frame_rect();
                if (rect.width <= 0)
                    return GLib.SOURCE_CONTINUE;
                if (rect.width > 560) {
                    const a = win.get_compositor_private();
                    if (a) a.opacity = 255;
                    return GLib.SOURCE_REMOVE;
                }
                const panelHeight = Main.panel.height || 28;
                win.move_frame(false, monitor.x + monitor.width - rect.width - 4, monitor.y + panelHeight + 4);
                if (!win.above)
                    win.make_above();
                const actor = win.get_compositor_private();
                if (animate && actor) {
                    actor.remove_all_transitions();
                    actor.set_pivot_point(0.5, 0.0);
                    actor.scale_x = 0.96;
                    actor.scale_y = 0.86;
                    actor.translation_y = -18;
                    actor.opacity = 0;
                    actor.ease({
                        scale_x: 1.0,
                        scale_y: 1.0,
                        translation_y: 0,
                        opacity: 255,
                        duration: 170,
                        mode: Clutter.AnimationMode.EASE_OUT_QUAD,
                        onComplete: () => {
                            actor.set_pivot_point(0.0, 0.0);
                        },
                    });
                }
            } catch (_e) {
                return GLib.SOURCE_REMOVE;
            }
            if (unmId)
                win.disconnect(unmId);
            return GLib.SOURCE_REMOVE;
        };
        const tid = GLib.timeout_add(GLib.PRIORITY_HIGH, 16, () => {
            const cont = place();
            if (cont === GLib.SOURCE_REMOVE)
                this._timers.delete(tid);
            return cont;
        });
        this._timers.add(tid);
    }

    _rightBoxPosition() {
        const rightBox = Main.panel._rightBox;
        const anchor = Main.panel.statusArea.a11y?.container ?? Main.panel.statusArea.quickSettings?.container;
        if (!rightBox || !anchor)
            return 0;
        const idx = rightBox.get_children().indexOf(anchor);
        return idx >= 0 ? idx : 0;
    }

    disable() {
        for (const tid of this._timers || []) GLib.source_remove(tid);
        this._timers?.clear();
        if (this._windowCreatedId) global.display.disconnect(this._windowCreatedId);
        if (this._windowMapId) global.window_manager.disconnect(this._windowMapId);
        if (this._focusWindowId) global.display.disconnect(this._focusWindowId);
        this._windowCreatedId = this._windowMapId = this._focusWindowId = 0;
        for (const [menu, id] of this._panelMenuSignals || []) menu.disconnect(id);
        this._panelMenuSignals = [];
        this._indicator?.destroy();
        this._indicator = null;
    }

    sendIfRunning(command) {
        const sockPath = GLib.build_filenamev([GLib.get_user_runtime_dir(), SOCKET_NAME]);
        if (GLib.file_test(sockPath, GLib.FileTest.EXISTS)) {
            try {
                const conn = new Gio.SocketClient().connect(Gio.UnixSocketAddress.new(sockPath), null);
                conn.get_output_stream().write_all(`${JSON.stringify({type: command})}\n`, null);
                conn.close(null);
                return true;
            } catch (err) { console.error(`Coffee AI IPC send failed: ${err}`); }
        }
        try {
            const has = Gio.DBus.session.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                'NameHasOwner', new GLib.Variant('(s)', ['io.github.coffe-cup-ai']), new GLib.VariantType('(b)'), 0, 300, null);
            if (!has.deep_unpack()[0]) return false;
            Gio.DBus.session.call('io.github.coffe-cup-ai', '/io/github/coffe_cup_ai', 'org.gtk.Actions',
                'Activate', new GLib.Variant('(sava{sv})', [command, [], {}]), null, 0, 500, null, null);
            return true;
        } catch (_e) { return false; }
    }

    triggerAssistant(command) {
        const now = GLib.get_monotonic_time();
        if (command === 'toggle' && this._lastToggle && now - this._lastToggle < 250000) return;
        this._lastToggle = now;
        if (this.sendIfRunning(command)) return;
        try {
            const appInfo = Gio.DesktopAppInfo.new(DESKTOP_ID);
            if (appInfo) { appInfo.launch([], null); return; }
            const bin = GLib.find_program_in_path('coffe-cup-ai') || GLib.build_filenamev([GLib.get_home_dir(), '.local', 'bin', 'coffe-cup-ai']);
            Gio.Subprocess.new([bin], Gio.SubprocessFlags.NONE);
        } catch (err) { console.error(`Coffee AI launch failed: ${err}`); }
    }
}
