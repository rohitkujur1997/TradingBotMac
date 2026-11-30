import AppKit
import Foundation
import UserNotifications

struct Message: Decodable {
    let id: String
    let title: String
    let subtitle: String?
    let body: String
    let group: String
    let sound: Bool
    let route: String
}

func report(_ values: [String: String], exitCode: Int32 = 0) -> Never {
    if let json = try? JSONSerialization.data(withJSONObject: values),
       let text = String(data: json, encoding: .utf8) {
        print(text)
    }
    exit(exitCode)
}

final class Delegate: NSObject, NSApplicationDelegate, UNUserNotificationCenterDelegate {
    let center = UNUserNotificationCenter.current()
    let args = CommandLine.arguments

    func applicationDidFinishLaunching(_ notification: Notification) {
        center.delegate = self
        switch args.dropFirst().first {
        case "permission":
            center.requestAuthorization(options: [.alert, .sound]) { _, error in
                if error != nil { report(["error": "macOS authorization request failed"], exitCode: 1) }
                self.status()
            }
        case "status": status()
        case "send":
            guard let message = try? JSONDecoder().decode(Message.self, from: FileHandle.standardInput.readDataToEndOfFile()) else {
                report(["error": "Invalid notification request"], exitCode: 1)
            }
            center.getNotificationSettings { settings in
                guard settings.authorizationStatus == .authorized || settings.authorizationStatus == .provisional else {
                    report(["error": "Allow Binocular notifications in macOS System Settings"], exitCode: 2)
                }
                self.center.getDeliveredNotifications { delivered in
                    if delivered.contains(where: { $0.request.identifier == message.id }) {
                        report(["status": "accepted"])
                    }
                    let content = UNMutableNotificationContent()
                    content.title = message.title
                    content.subtitle = message.subtitle ?? ""
                    content.body = message.body
                    content.threadIdentifier = message.group
                    content.userInfo = ["route": message.route]
                    if message.sound { content.sound = .default }
                    self.center.add(UNNotificationRequest(identifier: message.id, content: content, trigger: nil)) { error in
                        if error != nil { report(["error": "macOS rejected notification scheduling"], exitCode: 1) }
                        report(["status": "accepted"])
                    }
                }
            }
        default:
            // Notification Center launches the helper without arguments for a click.
            DispatchQueue.main.asyncAfter(deadline: .now() + 15) { NSApplication.shared.terminate(nil) }
        }
    }

    func status() {
        center.getNotificationSettings { settings in
            let auth: String
            switch settings.authorizationStatus {
            case .authorized: auth = "authorized"
            case .denied: auth = "denied"
            case .notDetermined: auth = "notDetermined"
            case .provisional: auth = "provisional"
            default: auth = "unknown"
            }
            report(["status": auth, "identity": Bundle.main.bundleIdentifier ?? "",
                    "alerts": settings.alertSetting == .enabled ? "enabled" : "disabled",
                    "sound": settings.soundSetting == .enabled ? "enabled" : "disabled"])
        }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completion: @escaping (UNNotificationPresentationOptions) -> Void) {
        completion([.banner, .list, .sound])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler completion: @escaping () -> Void) {
        defer { completion() }
        guard response.actionIdentifier == UNNotificationDefaultActionIdentifier,
              let route = response.notification.request.content.userInfo["route"] as? String else { return }
        let appSupport = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/BinocularTradingTerminal", isDirectory: true)
        do {
            try FileManager.default.createDirectory(at: appSupport, withIntermediateDirectories: true)
            try Data(route.utf8).write(to: appSupport.appendingPathComponent("notification-navigation"), options: .atomic)
        } catch {}
        if let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "local.binocular.terminal") {
            NSWorkspace.shared.openApplication(at: url, configuration: NSWorkspace.OpenConfiguration())
        }
    }
}

let app = NSApplication.shared
let delegate = Delegate()
app.delegate = delegate
app.run()
