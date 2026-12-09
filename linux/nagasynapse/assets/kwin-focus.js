// Loaded into KWin by Naga Synapse (nagasynapse/gui/focus.py) while it runs.
// Reports the focused window over D-Bus, again whenever its title changes.
var watched = null;

function report() {
    var w = workspace.activeWindow;
    callDBus("com.arimil.NagaSynapse", "/Focus", "com.arimil.NagaSynapse.Focus",
             "WindowActivated",
             w ? String(w.caption) : "", w ? String(w.resourceClass) : "",
             w ? String(w.resourceName) : "", w ? String(w.desktopFileName) : "",
             w ? w.pid : 0);
}

function activated(w) {
    if (watched) {
        try {
            watched.captionChanged.disconnect(report);
        } catch (e) {
            // the window is gone
        }
    }
    watched = w;
    if (w) {
        w.captionChanged.connect(report);
    }
    report();
}

workspace.windowActivated.connect(activated);
activated(workspace.activeWindow);
