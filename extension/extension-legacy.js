/* exported init */
const {Clutter, Gio, GLib, GObject, St} = imports.gi;
const ByteArray = imports.byteArray;

const Main = imports.ui.main;
const PanelMenu = imports.ui.panelMenu;
const PopupMenu = imports.ui.popupMenu;
const ExtensionUtils = imports.misc.extensionUtils;

const DESKTOP_ID = 'io.github.coffe-cup-ai.desktop';
const SOCKET_NAME = 'coffe-cup-ai.sock';
const LOCK_NAME = 'coffe-cup-ai.lock';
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
            this._buildRightClickMenu();
        }

        _buildRightClickMenu() {
            const openItem = new PopupMenu.PopupMenuItem('Open Assistant');
            openItem.connect('activate', () => {
                this._extension.triggerAssistant('toggle');
            });
            this.menu.addMenuItem(openItem);

            const newItem = new PopupMenu.PopupMenuItem('New Conversation');
            newItem.connect('activate', () => {
                this._extension.triggerAssistant('new_conversation');
            });
            this.menu.addMenuItem(newItem);

            const quitItem = new PopupMenu.PopupMenuItem('Quit Assistant');
            quitItem.connect('activate', () => {
                this._extension.sendIfRunning('quit');
            });
            this.menu.addMenuItem(quitItem);
        }

        vfunc_event(event) {
            if (event.type() === Clutter.EventType.TOUCH_BEGIN) {
                this.menu.close();
                this._extension.triggerAssistant('toggle');
                return Clutter.EVENT_STOP;
            }
            if (event.type() === Clutter.EventType.BUTTON_PRESS) {
                const button = event.get_button();
                if (button === 1) {
                    this.menu.close();
                    this._extension.triggerAssistant('toggle');
                    return Clutter.EVENT_STOP;
                }
                if (button === 3) {
                    this.menu.toggle();
                    return Clutter.EVENT_STOP;
                }
            }
            return super.vfunc_event(event);
        }
    }
);

class MiniAIPanelLegacyExtension {
    constructor() {
        this._indicator = null;
        this._windowCreatedId = 0;
    }

    enable() {
        const meta = ExtensionUtils.getCurrentExtension();
        this._indicator = new AssistantPanelButton(this);
        Main.panel.addToStatusArea(
            meta.uuid,
            this._indicator,
            this._rightBoxPosition(),
            'right'
        );
        this._timers = new Set();
        this._windowCreatedId = global.display.connect('window-created', (_d, win) => {
            this._anchorIfAssistant(win, false);
        });
        this._windowMapId = global.window_manager.connect('map', (_wm, actor) => {
            if (actor && actor.meta_window)
                this._anchorIfAssistant(actor.meta_window, true);
        });
        this._focusWindowId = global.display.connect('notify::focus-window', () => {
            this._anchorIfAssistant(global.display.focus_window, false);
        });
        this._panelMenuSignals = [];
        for (const key of ['quickSettings', 'aggregateMenu', 'dateMenu']) {
            const entry = Main.panel.statusArea[key];
            if (entry && entry.menu) {
                const id = entry.menu.connect('open-state-changed', (_m, open) => {
                    if (open)
                        this.sendIfRunning('hide');
                });
                this._panelMenuSignals.push([entry.menu, id]);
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
        if (initActor) {
            initActor.remove_all_transitions();
            initActor.scale_x = 1.0;
            initActor.scale_y = 1.0;
            initActor.opacity = 0;
        }
        const unmId = win.connect('unmanaged', () => {
            alive = false;
        });
        const place = () => {
            if (!alive || ++attempts > 15) {
                if (initActor)
                    initActor.opacity = 255;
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
                    if (a)
                        a.opacity = 255;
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
                    actor.scale_x = 1.0;
                    actor.scale_y = 1.0;
                    actor.translation_y = -28;
                    actor.opacity = 0;
                    actor.ease({
                        translation_y: 0,
                        opacity: 255,
                        duration: 180,
                        mode: Clutter.AnimationMode.EASE_OUT_CUBIC,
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
        const a11y = Main.panel.statusArea.a11y;
        const quickSettings = Main.panel.statusArea.quickSettings;
        const aggregate = Main.panel.statusArea.aggregateMenu;
        const anchor = (a11y && a11y.container) ||
            (quickSettings && quickSettings.container) ||
            (aggregate && aggregate.container);
        if (!rightBox || !anchor)
            return 0;
        const idx = rightBox.get_children().indexOf(anchor);
        return idx >= 0 ? idx : 0;
    }

    disable() {
        if (this._timers) {
            for (const tid of this._timers)
                GLib.source_remove(tid);
            this._timers.clear();
        }
        if (this._windowCreatedId) {
            global.display.disconnect(this._windowCreatedId);
            this._windowCreatedId = 0;
        }
        if (this._windowMapId) {
            global.window_manager.disconnect(this._windowMapId);
            this._windowMapId = 0;
        }
        if (this._focusWindowId) {
            global.display.disconnect(this._focusWindowId);
            this._focusWindowId = 0;
        }
        if (this._panelMenuSignals) {
            for (const [menu, id] of this._panelMenuSignals)
                menu.disconnect(id);
            this._panelMenuSignals = [];
        }
        if (this._indicator) {
            this._indicator.destroy();
            this._indicator = null;
        }
    }

    _runtimeFile(name) {
        return GLib.build_filenamev([GLib.get_user_runtime_dir(), name]);
    }

    _isAssistantRunning() {
        return (
            GLib.file_test(this._runtimeFile(SOCKET_NAME), GLib.FileTest.EXISTS) ||
            GLib.file_test(this._runtimeFile(LOCK_NAME), GLib.FileTest.EXISTS)
        );
    }

    sendIfRunning(command) {
        const sockPath = GLib.build_filenamev([GLib.get_user_runtime_dir(), SOCKET_NAME]);
        if (GLib.file_test(sockPath, GLib.FileTest.EXISTS)) {
            try {
                const address = Gio.UnixSocketAddress.new(sockPath);
                const client = new Gio.SocketClient();
                const conn = client.connect(address, null);
                const out = conn.get_output_stream();
                const payload = ByteArray.fromString(`${JSON.stringify({type: command})}\n`);
                out.write_all(payload, null);
                conn.close(null);
                return true;
            } catch (err) {
                logError(err, 'Mini AI IPC send failed');
            }
        }
        try {
            const has = Gio.DBus.session.call_sync(
                'org.freedesktop.DBus',
                '/org/freedesktop/DBus',
                'org.freedesktop.DBus',
                'NameHasOwner',
                new GLib.Variant('(s)', ['io.github.coffe-cup-ai']),
                new GLib.VariantType('(b)'),
                0,
                300,
                null
            );
            if (!has.deep_unpack()[0])
                return false;
            Gio.DBus.session.call(
                'io.github.coffe-cup-ai',
                '/io/github/coffe_cup_ai',
                'org.gtk.Actions',
                'Activate',
                new GLib.Variant('(sava{sv})', [command, [], {}]),
                null,
                0,
                500,
                null,
                null
            );
            return true;
        } catch (_e) {
            return false;
        }
    }

    triggerAssistant(command) {
        const now = GLib.get_monotonic_time();
        if (command === 'toggle' && this._lastToggle && now - this._lastToggle < 250000)
            return;
        this._lastToggle = now;
        if (this.sendIfRunning(command))
            return;
        try {
            const appInfo = Gio.DesktopAppInfo.new(DESKTOP_ID);
            if (appInfo) {
                appInfo.launch([], null);
                return;
            }
            const binPath =
                GLib.find_program_in_path('coffe-cup-ai') ||
                GLib.build_filenamev([GLib.get_home_dir(), '.local', 'bin', 'coffe-cup-ai']);
            Gio.Subprocess.new([binPath], Gio.SubprocessFlags.NONE);
        } catch (err) {
            logError(err, 'Mini AI launch failed');
        }
    }
}

function init() {
    return new MiniAIPanelLegacyExtension();
}
