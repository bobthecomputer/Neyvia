# delivery_receipt

Whether notices may go where OUTSIDE_NAMES say: the setting ``outsideNotices``, else whether they already did.

- **Public API:** `acknowledge_delivery_receipt`, `delivery_receipt_from_event`, `delivery_receipts_path`, `generate_web_push_vapid_config`, `load_delivery_receipts`, `load_receipts`, `load_web_push_subscriptions`, `newest_web_push_rows`, `ntfy_settings_path`, `ntfy_status`, `problem_notices`, `record_browser_delivery_receipt`, `record_delivery_receipt`, `record_web_push_subscription`, `send_approval_escalation_receipt`, `send_chat_completion_web_push`, `send_ntfy_delivery_receipt`, `send_telegram_delivery_receipt`, `send_watchdog_delivery_receipt`, `send_watchdog_ntfy_delivery_receipt`, `send_web_push_delivery_receipts`, `web_push_status`, `web_push_subscriptions_path`, `web_push_vapid_path`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [workflows.cl](../../manuals/cl/workflows.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `attention.delivery.local-push`, `delivery.ack`, `delivery.append`, `delivery.browser`, `delivery.message`, `delivery.observe`, `delivery.skipped`, `delivery.tail-update`, `delivery.update`.
- **Dependencies:** [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.durability](../backend.durability/README.md), [backend.models](../backend.models/README.md), [backend.neyvia_devices](../backend.neyvia_devices/README.md), [backend.neyvia_notify](../backend.neyvia_notify/README.md), [backend.proofs_b_desktop](../backend.proofs_b_desktop/README.md), [backend.provider_state_io](../backend.provider_state_io/README.md), [backend.shown_text](../backend.shown_text/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.web_push](../backend.web_push/README.md), [backend.web_push_sign_ins](../backend.web_push_sign_ins/README.md).
- **Owner:** Neyvia / workflows.
- **Files:** [src/grant_agent/delivery_receipt.py](../../src/grant_agent/delivery_receipt.py).
