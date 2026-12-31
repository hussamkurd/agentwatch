// The host sends a single patch and optional summary update as JSON over stdin.
import AppKit

struct Patch: Decodable {
    let headers: [String]
    let patch: String
    let untracked: Bool
    let enabled: Bool
}

func readRecord<T: Decodable>(_ type: T.Type) -> T? {
    guard let line = readLine() else { return nil }
    return try? JSONDecoder().decode(type, from: Data(line.utf8))
}

guard let file = readRecord(Patch.self), file.headers.count >= 3 else { exit(1) }
let app = NSApplication.shared
app.setActivationPolicy(.regular)
let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1000, height: 710),
    styleMask: [.titled, .closable, .resizable, .miniaturizable], backing: .buffered, defer: false)
window.title = String(file.headers[0].dropFirst(7))
window.isReleasedWhenClosed = false
window.isRestorable = false
window.contentMinSize = NSSize(width: 420, height: 300)
let root = window.contentView!
let info = NSTextField(labelWithString: file.headers[1] + "    ·    " + file.headers[2])
info.textColor = .secondaryLabelColor
info.font = .systemFont(ofSize: 12, weight: .medium)
info.lineBreakMode = .byTruncatingMiddle
let summary = NSTextField(wrappingLabelWithString: "")
summary.font = .systemFont(ofSize: 14)
summary.isSelectable = true
summary.maximumNumberOfLines = 5
summary.lineBreakMode = .byTruncatingTail
@MainActor func update(_ headers: [String]) {
    let detail = headers.dropFirst(3)
    summary.stringValue = detail.joined(separator: "\n")
    summary.isHidden = detail.isEmpty
}
MainActor.assumeIsolated { update(file.headers) }
let scroll = NSScrollView()
scroll.hasVerticalScroller = true
scroll.autohidesScrollers = false
scroll.borderType = .noBorder
let code = NSTextView(frame: scroll.bounds)
code.isEditable = false
code.isSelectable = true
code.allowsUndo = false
code.isAutomaticLinkDetectionEnabled = false
code.isVerticallyResizable = true
code.isHorizontallyResizable = false
code.autoresizingMask = [.width]
code.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
code.textContainer?.widthTracksTextView = true
code.textContainerInset = NSSize(width: 15, height: 14)
scroll.documentView = code
final class ExplainButton: NSButton {
    @objc func requestExplanation() {
        isEnabled = false
        title = "Explaining…"
        FileHandle.standardOutput.write(Data("explain\n".utf8))
    }
}
let explain = ExplainButton(title: "Explain file", target: nil, action: #selector(ExplainButton.requestExplanation))
explain.target = explain
explain.bezelStyle = .rounded
explain.isHidden = !file.enabled
explain.toolTip = "Explain this patch with the session’s recorded model"
let bar = NSStackView(views: [info, explain])
bar.orientation = .horizontal
info.setContentHuggingPriority(.defaultLow, for: .horizontal)
info.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
let stack = NSStackView(views: [bar, summary])
stack.orientation = .vertical
stack.alignment = .leading
stack.spacing = 5
for view in [stack, scroll] as [NSView] {
    view.translatesAutoresizingMaskIntoConstraints = false
    root.addSubview(view)
}
NSLayoutConstraint.activate([
    stack.leadingAnchor.constraint(equalTo: root.leadingAnchor, constant: 20),
    stack.trailingAnchor.constraint(equalTo: root.trailingAnchor, constant: -20),
    stack.topAnchor.constraint(equalTo: root.topAnchor, constant: 12),
    bar.widthAnchor.constraint(equalTo: stack.widthAnchor),
    summary.widthAnchor.constraint(equalTo: stack.widthAnchor),
    scroll.topAnchor.constraint(equalTo: stack.bottomAnchor, constant: 12),
    scroll.leadingAnchor.constraint(equalTo: root.leadingAnchor),
    scroll.trailingAnchor.constraint(equalTo: root.trailingAnchor),
    scroll.bottomAnchor.constraint(equalTo: root.bottomAnchor)
])
root.layoutSubtreeIfNeeded()

// Only the gutter indicates additions and removals. Tokens keep their own colors.
let font = NSFont.monospacedSystemFont(ofSize: 14, weight: .regular)
let base: [NSAttributedString.Key: Any] = [.font: font, .foregroundColor: NSColor.textColor]
let output = NSMutableAttributedString()
let token = try NSRegularExpression(pattern: ##"("[^"\n]*"|'[^'\n]*'|`[^`\n]*`)|(//.*|# .*)|\b(\d+(?:\.\d+)?|true|false|null|None|True|False|nil)\b|\b(fn|pub|func|function|def|var|const|let|mut|static|class|struct|enum|impl|return|if|else|elif|for|in|while|match|case|switch|try|catch|except|throw|new|use|from|import|export|async|await|type|interface|self|this)\b|([a-zA-Z_]\w*)(?=\()"##)
let palette: [NSColor] = [.systemTeal, .secondaryLabelColor, .systemOrange, .systemPurple, .systemBlue]
var inBlock = file.untracked
let patch = file.patch.replacingOccurrences(of: "\r\n", with: "\n")
for line in patch.split(separator: "\n", omittingEmptySubsequences: false) {
    if line.hasPrefix("diff --") { inBlock = false; continue }
    let hunk = line.hasPrefix("@@")
    if hunk { inBlock = true }
    if !inBlock && (line.hasPrefix("index ") || line.hasPrefix("--- ") || line.hasPrefix("+++ ")) { continue }
    let changed = inBlock && (line.first == "+" || line.first == "-")
    let marker = changed ? String(line.prefix(1)) : " "
    let content = inBlock && !hunk && (changed || line.first == " ") ? line.dropFirst() : line
    let offset = output.length
    output.append(NSAttributedString(string: marker + "  " + content + "\n", attributes: base))
    if changed {
        output.addAttribute(.foregroundColor, value: marker == "+" ? NSColor.systemGreen : NSColor.systemRed,
                            range: NSRange(location: offset, length: 1))
        output.addAttribute(.font, value: NSFont.monospacedSystemFont(ofSize: 14, weight: .bold),
                            range: NSRange(location: offset, length: 1))
    }
    let range = NSRange(location: offset + 3, length: output.length - offset - 4)
    if !inBlock || hunk {
        output.addAttribute(.foregroundColor, value: NSColor.secondaryLabelColor, range: range)
    } else if range.length < 4096 && offset < 350000 {
        let text = String(content)
        for match in token.matches(in: text, range: NSRange(location: 0, length: range.length)) {
            for i in 1..<match.numberOfRanges where match.range(at: i).location != NSNotFound {
                output.addAttribute(.foregroundColor, value: palette[i-1],
                    range: NSRange(location: range.location + match.range.location, length: match.range.length))
            }
        }
    }
}
code.textStorage?.setAttributedString(output)
window.center()
window.makeKeyAndOrderFront(nil)
window.makeFirstResponder(code)
app.activate(ignoringOtherApps: true)
let close = NotificationCenter.default.addObserver(forName: NSWindow.willCloseNotification,
    object: window, queue: .main) { _ in exit(0) }
let keys = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
    if event.modifierFlags.contains(.command) {
        switch event.charactersIgnoringModifiers {
        case "c": app.sendAction(#selector(NSText.copy(_:)), to: nil, from: nil)
        case "a": app.sendAction(#selector(NSText.selectAll(_:)), to: nil, from: nil)
        case "w", "q": window.close()
        default: return event
        }
    } else if event.keyCode == 53 || event.characters == "q" {
        window.close()
    } else { return event }
    return nil
}
DispatchQueue.global().async {
    if let headers = readRecord([String].self) {
        DispatchQueue.main.async {
            explain.isHidden = true
            update(headers)
        }
    }
}
app.run()
