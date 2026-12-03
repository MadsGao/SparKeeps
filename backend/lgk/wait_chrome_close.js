// macOS keeps Chrome running after its last window closes.
ObjC.import("Cocoa");
ObjC.import("CoreGraphics");

function wait(seconds) {
    $.NSRunLoop.currentRunLoop.runUntilDate($.NSDate.dateWithTimeIntervalSinceNow(seconds));
}

function run([pid]) {
    let app;
    for (let i = 0; i < 40; i++) {
        app = $.NSRunningApplication.runningApplicationWithProcessIdentifier(Number(pid));
        if (app && ObjC.unwrap(app.bundleIdentifier)) break;
        wait(0.2);
    }
    if (!app || !app.bundleIdentifier || ObjC.unwrap(app.bundleIdentifier) !== "com.google.Chrome") return;
    const seen = new Set();
    let closedSince = 0;
    while (!app.terminated) {
        const list = $.CGWindowListCopyWindowInfo(0, 0);
        const windows = ObjC.deepUnwrap(ObjC.castRefToObject(list));
        if (!Array.isArray(windows)) throw new Error("Window list unavailable");
        const present = new Set();
        for (const w of windows) {
            if (w.kCGWindowOwnerPID !== Number(pid) || w.kCGWindowLayer !== 0) continue;
            present.add(w.kCGWindowNumber);
            if (w.kCGWindowIsOnscreen && w.kCGWindowBounds.Height > 80)
                seen.add(w.kCGWindowNumber);
        }
        // Minimized windows keep their window number until the user closes them.
        const closed = seen.size && !Array.from(seen).some(id => present.has(id));
        closedSince = closed ? (closedSince || Date.now()) : 0;
        if (closedSince && Date.now() - closedSince >= 1000) {
            app.terminate;
            while (!app.terminated) wait(0.25);
            return;
        }
        wait(0.4);
    }
}
