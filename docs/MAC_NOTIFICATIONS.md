# macOS and Telegram notifications

Open **Telegram and Settings → Notifications**. The **macOS** and **Telegram** tabs keep their own enable switches, event filters, strategy filters, schedules and delivery history. The Mac test can be sent before enabling automatic alerts. Existing Telegram settings and Keychain credentials carry over. Telegram research events require opt-in.

## Installation

With Xcode command-line tools installed, run from the project root:

```sh
bash macos/build-notification-bridge.sh
```

The installer builds and registers a menu-less helper at `~/Applications/Binocular Notifications.app`. For stable distribution signing, set `BINOCULAR_SIGNING_IDENTITY` to your Developer ID identity before building. Developer builds default to an ad-hoc signature. The helper registers the stable bundle ID `local.binocular.terminal.notifications`. It presents the product icon and uses a distinct identity from the main Tauri app. If you move the helper or use a separate installation, set `BINOCULAR_NOTIFICATION_BRIDGE` to the full helper executable path in the backend’s environment.

Select **Request macOS permission**, then allow alerts when prompted. If you previously denied permission, open **System Settings → Notifications**, select Binocular, and enable notifications. Select **Send test Mac notification** and check Notification Center and the app’s delivery history. Banner style, sound and Focus behavior follow macOS settings. Keeping the desktop closed is supported while the backend or existing LaunchAgent is running in your logged-in user session. Sleep, logout, shutdown, and Focus affect delivery and presentation. Telegram remains the remote channel.

For click navigation, install or register a bundled Tauri app with ID `local.binocular.terminal`. A raw `tauri dev` executable is not a registered destination. The payload opens the relevant strategy, recent paper trade, research page, or systems page. Historical research alerts open the research workspace. The completed result is still available in the renderer that ran it, and the app does not reconstruct a discarded result from the notification.

## Architecture

Tauri 2.12.7 is compatible with the v2 notification plugin. The backend uses an Apple UserNotifications bridge because a frontend plugin invocation would depend on the Tauri process. The bridge submits with `UNUserNotificationCenter`, groups alerts by strategy, and writes a validated navigation payload on click. Migration `0009` adds the `mac_notification` outbox, while Telegram retains its own table and cursors. The existing notification service collects common events and routes to both channels. A separate async worker dispatches native alerts with bounded retry and expiration. Identical connection alerts are grouped for two minutes per channel and strategy. Trade alerts expire after 15 minutes, and old pending paper alerts are cancelled when paper history is reset. A delivery status of **accepted** means macOS accepted the scheduling call. Focus or the user’s alert settings can suppress visual presentation. [Apple UserNotifications](https://developer.apple.com/documentation/UserNotifications/UNUserNotificationCenter) · [Tauri v2 notifications](https://v2.tauri.app/plugin/notification/)

No unread count is maintained. The macOS helper does not override Focus or deliver during system sleep.

Worker recovery and repeated data failures use the existing **Backend crash recovery** service event. Messages identify the affected paper strategy and suggest checking its heartbeat or market coverage. System health shows both delivery backlogs. Each channel keeps up to 250 pending events, favoring critical and newer events. Overflow is recorded as expired in delivery history. Queued callbacks from an earlier paper-reset generation are rejected by both channels.
