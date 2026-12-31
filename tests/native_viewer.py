"""Exercise the macOS window with synthetic code and local AppKit scroll events."""
import json
from pathlib import Path
import select
import subprocess

viewer = (Path(__file__).resolve().parents[1] / "src/agentwatch/viewer.swift").read_text()
probe = r'''
DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) {
    precondition(window.isVisible && !code.isEditable && code.isSelectable)
    precondition(summary.isHidden && explain.isEnabled && !explain.isHidden)
    precondition(code.string.contains("+  def value") && !code.string.contains("diff --git"))
    precondition(code.string.contains("\n+  def value1("))
    func wheel(_ delta: Int32) -> CGFloat {
        let cg = CGEvent(scrollWheelEvent2Source: nil, units: .line, wheelCount: 1,
                         wheel1: delta, wheel2: 0, wheel3: 0)!
        code.scrollWheel(with: NSEvent(cgEvent: cg)!)
        return scroll.contentView.bounds.minY
    }
    let start = scroll.contentView.bounds.minY
    let down = wheel(-8)
    let up = wheel(4)
    print("Scroll", start, down, up)
    precondition(down > start && up < down)
    explain.performClick(nil)
    DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) {
        precondition(!summary.isHidden && summary.stringValue.contains("Changed default"))
        precondition(scroll.contentView.bounds.minY > 0)
        window.performClose(nil)
    }
}
'''
sample = {"headers": ["DIFF · example.py", "feature · Working", "Summary · +200 −1"],
          "patch": "diff --git a/example.py b/example.py\n@@ -1 +1,200 @@\n-def value():\n"
                   + "".join(f"+def value{i}(n={i}): return n # example\r\n" for i in range(200)),
          "untracked": False, "enabled": True}
with subprocess.Popen(["/usr/bin/swift", "-e", viewer.replace("app.run()", probe + "\napp.run()")],
                      text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as app:
    app.stdin.write(json.dumps(sample) + "\n")
    app.stdin.flush()
    try:
        assert select.select([app.stdout], [], [], 120)[0], "Viewer did not respond"
        assert app.stdout.readline().strip() == "explain"
        output, _ = app.communicate(json.dumps(sample["headers"] + ["Changed default"]) + "\n", timeout=10)
        print(output.strip())
        assert app.returncode == 0
    finally:
        if app.poll() is None:
            app.kill()
print("PASS native scroll, optional explanation, and close")
