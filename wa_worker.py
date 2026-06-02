"""پروسه جدا برای واتساپ — panic در Go کل ربات تلگرام را متوقف نمی‌کند."""

import json
import os
import sys
import threading
import time
from pathlib import Path

os.environ["WA_MASTER"] = "1"

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
WA_SESSION_DIR = ROOT / "whatsapp_session"
WA_LOGIN_REQUEST_FILE = WA_SESSION_DIR / "login_request.json"
WA_LOGOUT_REQUEST_FILE = WA_SESSION_DIR / "logout_request.json"

from platforms import (
    get_whatsapp_manager,
    logout_whatsapp,
    normalize_wa_phone,
    send_bale_direct,
    start_whatsapp_login,
    whatsapp_is_configured,
)


def load_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def save_config(cfg: dict) -> None:
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def _notify(chat_id: int, panel_mode: str, text: str, *, parse_mode: str | None = None) -> None:
    cfg = load_config()
    if panel_mode == "bale":
        token = cfg.get("bale_bot_token", "")
        if token:
            send_bale_direct(chat_id, text, token, parse_mode=parse_mode)
        return
    token = cfg.get("bot_token", "")
    if not token:
        return
    import requests

    payload: dict = {"chat_id": chat_id, "text": text}
    if parse_mode:
        payload["parse_mode"] = parse_mode
    try:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json=payload,
            timeout=30,
        )
    except Exception as exc:
        print(f"[wa_worker] notify error: {exc}")


def _login_assistant(chat_id: int, panel_mode: str, phone: str) -> None:
    phone = normalize_wa_phone(phone)
    if len(phone) < 10:
        _notify(chat_id, panel_mode, "❌ شماره نامعتبر است.")
        return

    manager = get_whatsapp_manager(WA_SESSION_DIR)
    if manager.is_connected():
        _notify(chat_id, panel_mode, "✅ واتساپ قبلاً متصل است.")
        return

    logout_whatsapp(WA_SESSION_DIR)
    manager = get_whatsapp_manager(WA_SESSION_DIR)
    if not start_whatsapp_login(WA_SESSION_DIR, phone=phone):
        _notify(chat_id, panel_mode, "❌ راه‌اندازی اتصال واتساپ ناموفق بود.")
        return

    _notify(
        chat_id,
        panel_mode,
        "📱 **اتصال واتساپ با کد**\n\n"
        f"شماره: `{phone}`\n\n"
        "⏳ در حال دریافت **کد ۸ رقمی** از واتساپ...\n\n"
        "بعد از دریافت کد در گوشی:\n"
        "1. واتساپ → **دستگاه‌های متصل**\n"
        "2. **اتصال دستگاه** → **اتصال با شماره تلفن**\n"
        "3. همین شماره را بزنید و **کد** را وارد کنید",
        parse_mode="Markdown",
    )

    last_code_ver = 0
    code_sent = False
    started_at = time.time()
    deadline = time.time() + 240
    while time.time() < deadline:
        if manager.is_connected():
            cfg = load_config()
            cfg.setdefault("whatsapp", {})["enabled"] = True
            save_config(cfg)
            _notify(chat_id, panel_mode, "✅ واتساپ با موفقیت متصل شد!")
            return

        code = manager.get_pair_code()
        ver = manager.get_pair_code_version()
        if code and ver > last_code_ver:
            last_code_ver = ver
            code_sent = True
            _notify(
                chat_id,
                panel_mode,
                f"🔢 **کد اتصال واتساپ:** `{code}`\n\n"
                f"شماره: `{phone}`\n\n"
                "این کد را در گوشی (اتصال با شماره تلفن) وارد کنید و منتظر تأیید بمانید.",
                parse_mode="Markdown",
            )

        if manager.last_error and not code_sent and time.time() - started_at > 120:
            err_text = manager.last_error
            if "timed out" in err_text.lower() or "info query" in err_text.lower():
                err_text += (
                    "\n\n💡 سرور به واتساپ وصل نشده یا کند است. VPN/پروکسی را چک کنید و دوباره تلاش کنید."
                )
            _notify(chat_id, panel_mode, f"❌ {err_text}")
            return

        if manager.is_paired() and not manager.is_connected():
            manager.wait_until_connected(timeout=3)

        time.sleep(1)

    _notify(
        chat_id,
        panel_mode,
        "⏱️ زمان اتصال تمام شد. دوباره **💬 اتصال واتساپ** را بزنید.",
        parse_mode="Markdown",
    )


def _request_watcher() -> None:
    while True:
        try:
            if WA_LOGOUT_REQUEST_FILE.is_file():
                WA_LOGOUT_REQUEST_FILE.unlink(missing_ok=True)
                logout_whatsapp(WA_SESSION_DIR)
                cfg = load_config()
                cfg.setdefault("whatsapp", {})["enabled"] = False
                save_config(cfg)
            if WA_LOGIN_REQUEST_FILE.is_file():
                with open(WA_LOGIN_REQUEST_FILE, encoding="utf-8") as f:
                    req = json.load(f)
                WA_LOGIN_REQUEST_FILE.unlink(missing_ok=True)
                chat_id = req.get("chat_id")
                panel = req.get("panel", "telegram")
                phone = req.get("phone", "")
                if chat_id is not None and phone:
                    threading.Thread(
                        target=_login_assistant,
                        args=(int(chat_id), str(panel), str(phone)),
                        daemon=True,
                    ).start()
        except Exception as exc:
            print(f"[wa_worker] watcher: {exc}")
        time.sleep(1)


def main() -> None:
    cfg = load_config()
    if whatsapp_is_configured(cfg):
        start_whatsapp_login(WA_SESSION_DIR)
        print("[wa_worker] session reconnect started")
    threading.Thread(target=_request_watcher, daemon=True, name="wa-requests").start()
    print("[wa_worker] running")
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[wa_worker] stopped")
        sys.exit(0)
