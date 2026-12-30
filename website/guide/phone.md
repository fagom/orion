# Phone: app, widget, alerts

## Install the app

The dashboard is a responsive web app: tables become cards and the six menus move to a
bar at the bottom. On iPhone, open your
Orion URL in Safari → **Share → Add to Home Screen**. It then opens full-screen like an app, and it can receive
push alerts.

## Trade alerts

**Settings → Alerts** turns on web push for the device you are on (on iPhone, from the Home Screen app;
iOS 16.4 or later).

- Choose which desks alert you, and whether to be told on **entries**, **exits** and **day halts**.
- Each device is listed and can be removed; a **Send test** button checks the setup.
- One master switch turns all alerts off.

Alerts are sent with standard Web Push (VAPID). Nothing goes through a third-party notification service other
than your browser's push service.

## Home-screen widget (iPhone)

**Settings → Phone widget** creates a read-only key and a script for the free
[Scriptable](https://scriptable.app) app. Add a Scriptable widget to your Home Screen and pick the script.

| Size | Shows |
|---|---|
| Small | Paper and account P&L for the day, open positions and trades |
| Medium | The same, plus open positions with their P&L (or each desk's P&L when flat) |
| Large | P&L, the day's P&L curve, desks, agents on duty and the latest trades |

The key can only read this summary; it cannot change anything and can be revoked any time. iOS decides how
often widgets refresh (typically every 5–30 minutes); tap the widget to open Orion.
