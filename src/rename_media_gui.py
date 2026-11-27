#!/usr/bin/env python3
"""AppKit shell and WKWebView bridge for the batch media renamer."""

import json
import logging
import queue
import sys
import threading
from pathlib import Path
from urllib.parse import unquote, urlsplit

import objc
from AppKit import (
    NSApplication, NSApplicationActivationPolicyRegular, NSDragOperationCopy,
    NSDragOperationNone, NSMenu, NSMenuItem, NSModalResponseOK, NSOpenPanel,
    NSPasteboardTypeFileURL, NSPasteboardURLReadingFileURLsOnlyKey,
    NSTerminateCancel, NSTerminateNow, NSWindow, NSWindowStyleMaskClosable,
    NSWindowStyleMaskMiniaturizable, NSWindowStyleMaskResizable,
    NSWindowStyleMaskTitled, NSBackingStoreBuffered,
)
from Foundation import NSBundle, NSLog, NSMakeRect, NSMakeSize, NSObject, NSTimer, NSURL
from PyObjCTools import AppHelper
from WebKit import (
    WKNavigationActionPolicyAllow, WKNavigationActionPolicyCancel,
    WKWebView, WKWebViewConfiguration,
)

from rename_media import MediaRenamer, logger
from version import __version__


def folder_path(value):
    """Accept Finder paths, file URLs and files whose parent is the target."""
    expanded = Path(value).expanduser()
    if expanded.exists():
        return expanded.parent if expanded.is_file() else expanded
    value = value.strip()
    if len(value) > 1 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    if value.startswith("file://"):
        url = urlsplit(value)
        if url.netloc not in ("", "localhost"):
            raise ValueError("請輸入本機資料夾路徑。")
        value = unquote(url.path)
    path = Path(value).expanduser()
    return path.parent if path.is_file() else path


class QueueHandler(logging.Handler):
    def __init__(self, events):
        super().__init__()
        self.events = events
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", datefmt="%H:%M:%S"))

    def emit(self, record):
        self.events.put({"type": "log", "text": self.format(record)})


class DropWebView(WKWebView):
    """Read local Finder URLs directly from the native drag pasteboard."""

    def draggingEntered_(self, sender):
        return self.draggingUpdated_(sender)

    def draggingUpdated_(self, sender):
        if self.controller.running or not sender.draggingSourceOperationMask() & NSDragOperationCopy:
            return NSDragOperationNone
        if NSPasteboardTypeFileURL not in (sender.draggingPasteboard().types() or ()):
            return NSDragOperationNone
        self.controller.send([{"type": "drag", **self.drag_position(sender)}])
        return NSDragOperationCopy

    def draggingExited_(self, sender):
        self.controller.send([{"type": "dragExit"}])

    def prepareForDragOperation_(self, sender):
        return not self.controller.running

    def performDragOperation_(self, sender):
        self.draggingExited_(sender)
        if self.controller.running:
            return False
        urls = sender.draggingPasteboard().readObjectsForClasses_options_(
            [NSURL], {NSPasteboardURLReadingFileURLsOnlyKey: True}
        )
        if not urls:
            return False
        path = Path(str(urls[0].path()))
        folder = path if path.is_dir() else path.parent
        self.controller.send([{"type": "drop", "path": str(folder), **self.drag_position(sender)}])
        return True

    @objc.python_method
    def drag_position(self, sender):
        point = self.convertPoint_fromView_(sender.draggingLocation(), None)
        return {"x": point.x, "y": point.y if self.isFlipped() else self.bounds().size.height - point.y}


class AppController(NSObject):
    def applicationDidFinishLaunching_(self, notification):
        self.events = queue.Queue()
        self.renamer = MediaRenamer()
        self.running = False
        self.cancelled = threading.Event()
        self.panel = None
        self.has_exiftool = self.renamer.check_exiftool()
        self.log_handler = QueueHandler(self.events)
        logger.addHandler(self.log_handler)
        logger.setLevel(logging.INFO)

        self.create_menu()
        app_resources = NSBundle.mainBundle().resourcePath() if getattr(sys, "frozen", False) else None
        resources = (Path(app_resources) if app_resources else Path(__file__).resolve().parent) / "web"
        self.page = NSURL.fileURLWithPath_(str(resources / "index.html"))
        config = WKWebViewConfiguration.alloc().init()
        config.userContentController().addScriptMessageHandler_name_(self, "renamer")
        rect = NSMakeRect(0, 0, 860, 735)
        self.web_view = DropWebView.alloc().initWithFrame_configuration_(rect, config)
        self.web_view.controller = self
        self.web_view.registerForDraggedTypes_([NSPasteboardTypeFileURL])
        self.web_view.setNavigationDelegate_(self)

        style = NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable
        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, style | NSWindowStyleMaskResizable, NSBackingStoreBuffered, False
        )
        self.window.setReleasedWhenClosed_(False)
        self.window.setTitle_(f"RenameMedia {__version__}")
        self.window.setContentMinSize_(NSMakeSize(490, 480))
        self.window.setContentView_(self.web_view)
        self.window.setDelegate_(self)
        self.window.center()
        self.window.makeKeyAndOrderFront_(None)
        self.web_view.loadFileURL_allowingReadAccessToURL_(
            self.page, NSURL.fileURLWithPath_isDirectory_(str(resources), True)
        )
        self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            0.10, self, "flushEvents:", None, True
        )
        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)

    @objc.python_method
    def create_menu(self):
        menu = NSMenu.alloc().init()
        app = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("RenameMedia", None, "")
        app_menu = NSMenu.alloc().initWithTitle_("RenameMedia")
        app_menu.addItemWithTitle_action_keyEquivalent_("結束 RenameMedia", "terminate:", "q")
        menu.addItem_(app)
        app.setSubmenu_(app_menu)

        edit = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("編輯", None, "")
        edit_menu = NSMenu.alloc().initWithTitle_("編輯")
        for title, action, key in (
            ("復原", "undo:", "z"), ("剪下", "cut:", "x"), ("複製", "copy:", "c"),
            ("貼上", "paste:", "v"), ("全選", "selectAll:", "a"),
        ):
            edit_menu.addItemWithTitle_action_keyEquivalent_(title, action, key)
        menu.addItem_(edit)
        edit.setSubmenu_(edit_menu)

        window = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("視窗", None, "")
        window_menu = NSMenu.alloc().initWithTitle_("視窗")
        window_menu.addItemWithTitle_action_keyEquivalent_("縮到最小", "performMiniaturize:", "m")
        window_menu.addItemWithTitle_action_keyEquivalent_("縮放", "performZoom:", "")
        menu.addItem_(window)
        window.setSubmenu_(window_menu)
        app = NSApplication.sharedApplication()
        app.setMainMenu_(menu)
        app.setWindowsMenu_(window_menu)

    def applicationShouldTerminateAfterLastWindowClosed_(self, app):
        return True

    def applicationShouldTerminate_(self, app):
        if self.running:
            self.send([{"type": "error", "text": "請先停止執行，等待處理結束後再關閉。"}])
            return NSTerminateCancel
        return NSTerminateNow

    def windowShouldClose_(self, window):
        return self.applicationShouldTerminate_(NSApplication.sharedApplication()) == NSTerminateNow

    def applicationWillTerminate_(self, notification):
        self.timer.invalidate()
        self.web_view.configuration().userContentController().removeScriptMessageHandlerForName_("renamer")
        logger.removeHandler(self.log_handler)

    def webView_decidePolicyForNavigationAction_decisionHandler_(self, view, action, decision):
        allowed = action.targetFrame() is not None and self.is_app_page(action.request().URL())
        decision(WKNavigationActionPolicyAllow if allowed else WKNavigationActionPolicyCancel)

    def webView_didFailProvisionalNavigation_withError_(self, view, navigation, error):
        NSLog("RenameMedia WebKit: %@", error)

    @objc.python_method
    def is_app_page(self, url):
        return url is not None and url.isFileURL() and url.path() == self.page.path()

    def userContentController_didReceiveScriptMessage_(self, controller, message):
        frame = message.frameInfo()
        if not frame.isMainFrame() or not self.is_app_page(frame.request().URL()):
            return
        body = message.body()
        action = body["action"]
        if action == "ready":
            self.send([{"type": "ready", "available": self.has_exiftool}])
        elif action == "browse" and not self.running and self.panel is None:
            self.browse(body["field"])
        elif action == "start" and not self.running and self.panel is None and self.has_exiftool:
            self.start(body)
        elif action == "stop" and self.running and not self.cancelled.is_set():
            self.cancelled.set()
            self.renamer.stop()
            self.send([{"type": "stopping"}])

    @objc.python_method
    def browse(self, field):
        panel = NSOpenPanel.openPanel()
        panel.setCanChooseFiles_(False)
        panel.setCanChooseDirectories_(True)
        panel.setCanCreateDirectories_(field == "output")
        panel.setMessage_("選擇來源資料夾" if field == "source" else "選擇輸出資料夾")
        self.panel = panel

        def selected(result):
            self.panel = None
            if result == NSModalResponseOK:
                self.send([{"type": "path", "field": field, "path": str(panel.URL().path())}])

        panel.beginSheetModalForWindow_completionHandler_(self.window, selected)

    @objc.python_method
    def start(self, body):
        source_text = str(body["source"])
        output_text = str(body["output"])
        try:
            if not source_text.strip():
                raise ValueError("請先選擇來源資料夾。")
            source = folder_path(source_text)
            if not source.is_dir():
                raise ValueError("來源資料夾不存在。")
        except (OSError, RuntimeError, ValueError) as error:
            self.send([{"type": "error", "field": "source", "text": str(error)}])
            return
        try:
            output = folder_path(output_text) if output_text.strip() else None
            if output is not None and output.exists() and not output.is_dir():
                raise ValueError("輸出路徑必須是資料夾。")
        except (OSError, RuntimeError, ValueError) as error:
            self.send([{"type": "error", "field": "output", "text": str(error)}])
            return

        options = {
            "recursive": bool(body["recursive"]), "dry_run": bool(body["dryRun"]),
            "convert_image": bool(body["convert"]), "output_dir": output,
            "max_long_edge": int(body["resolution"]) or None, "jpeg_quality": int(body["quality"]),
        }
        self.cancelled.clear()
        self.running = True
        self.send([{"type": "started", "source": str(source), "output": str(output) if output else ""}])
        threading.Thread(target=self.run_job, args=(source, options), daemon=True).start()

    @objc.python_method
    def run_job(self, source, options):
        def progress(current, total, message):
            # The core resets its stop flag when a job begins.
            if self.cancelled.is_set() and not self.renamer.stop_requested:
                self.renamer.stop()
            self.events.put({"type": "progress", "current": current, "total": total, "text": message})

        try:
            stats = self.renamer.run_rename(source, progress_callback=progress, **options)
            self.events.put({
                "type": "finished", "stats": stats, "dryRun": options["dry_run"],
                "stopped": self.renamer.stop_requested, "convert": options["convert_image"],
            })
        except Exception as error:
            logger.exception("處理失敗")
            self.events.put({"type": "failed", "text": str(error)})

    def flushEvents_(self, timer):
        batch = []
        for _ in range(300):
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            if event["type"] in ("finished", "failed"):
                self.running = False
            batch.append(event)
        if batch:
            self.send(batch)

    @objc.python_method
    def send(self, events):
        self.web_view.evaluateJavaScript_completionHandler_(
            f"window.receiveNative({json.dumps(events)})", None
        )


def main():
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    controller = AppController.alloc().init()
    app.setDelegate_(controller)
    AppHelper.runEventLoop(argv=[sys.argv[0]], installInterrupt=True)


if __name__ == "__main__":
    main()
