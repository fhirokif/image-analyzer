#!/usr/bin/env python3
"""
LINE ログイン → トークン取得（自前 OAuth フロー）

LIFF SDK を使わず自前で OAuth URL を構築し、
code_verifier を完全に制御してトークンを確実に取得する。
"""

import json
import os
import sys
import time
import hashlib
import base64
import secrets
import urllib.request
import urllib.parse
from pathlib import Path
from playwright.sync_api import sync_playwright

os.environ["PYTHONUNBUFFERED"] = "1"

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
SESSION_DIR = ROOT_DIR / "session"
TOKEN_FILE = SESSION_DIR / "reserve_token.json"

SALON_KEY = "lFKxgVf23N"
LIFF_ID = "2006806993-E1vDVWNN"
CLIENT_ID = "2006806993"
REDIRECT_URI = "https://rsv.e-ticket.link"
API_BASE = "https://reserve-api.liny.jp/exapi"


def log(msg):
    print(msg, flush=True)


def generate_pkce():
    """PKCE code_verifier と code_challenge を生成"""
    code_verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
    digest = hashlib.sha256(code_verifier.encode()).digest()
    code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return code_verifier, code_challenge


def build_auth_url(code_challenge, state):
    """LINE Login OAuth URL を構築"""
    params = {
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "scope": "profile chat_message.write",
        "state": state,
        "code_challenge_method": "S256",
        "code_challenge": code_challenge,
    }
    return f"https://access.line.me/oauth2/v2.1/authorize?{urllib.parse.urlencode(params)}"


def main():
    SESSION_DIR.mkdir(exist_ok=True)
    DATA_DIR.mkdir(exist_ok=True)

    log("=" * 55)
    log("  LINE ログイン → トークン取得 (自前OAuth)")
    log("=" * 55)

    # PKCE パラメータ生成
    code_verifier, code_challenge = generate_pkce()
    state = secrets.token_urlsafe(16)

    log(f"  code_verifier: {code_verifier[:20]}...")
    log(f"  code_challenge: {code_challenge[:20]}...")
    log(f"  state: {state}")

    auth_url = build_auth_url(code_challenge, state)
    auth_code = None

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            args=["--window-size=520,750", "--window-position=200,50"],
        )
        context = browser.new_context(viewport={"width": 520, "height": 750})
        page = context.new_page()

        # 全ナビゲーションを監視してデバッグ
        def on_request(request):
            nonlocal auth_code
            url = request.url
            if "rsv.e-ticket.link" in url:
                log(f"  [REQ] {url[:120]}")
                if "code=" in url:
                    parsed = urllib.parse.urlparse(url)
                    params = urllib.parse.parse_qs(parsed.query)
                    code = params.get("code", [None])[0]
                    if code:
                        auth_code = code
                        log(f"  *** 認証コード キャプチャ成功! ***")
            if "access.line.me" in url and "authorize" in url:
                log(f"  [AUTH] {url[:120]}")

        page.on("request", on_request)

        # rsv.e-ticket.link へのリダイレクトをインターセプト（全パターン対応）
        import re
        def handle_route(route):
            nonlocal auth_code
            url = route.request.url
            log(f"  [ROUTE] {url[:120]}")
            if "code=" in url:
                parsed = urllib.parse.urlparse(url)
                params = urllib.parse.parse_qs(parsed.query)
                code = params.get("code", [None])[0]
                if code:
                    auth_code = code
                    log(f"  *** ルートインターセプト: 認証コード取得! ***")
                    route.fulfill(
                        status=200,
                        content_type="text/html",
                        body="<h2 style='text-align:center;margin-top:100px'>OK! This window can be closed.</h2>",
                    )
                    return
            route.continue_()

        # 複数パターンでルートを登録
        context.route(re.compile(r".*rsv\.e-ticket\.link.*"), handle_route)

        # LINE Login ページに直接アクセス
        log("")
        log("[1] LINE Login ページを開いています...")
        page.goto(auth_url, timeout=30000, wait_until="domcontentloaded")
        page.wait_for_timeout(2000)
        log(f"  URL: {page.url[:80]}...")

        # QR コード切替
        log("[2] QRコードに切り替え...")
        for sel in ['a:has-text("QR")', 'button:has-text("QR")', 'text=QRコードログイン']:
            try:
                e = page.query_selector(sel)
                if e and e.is_visible():
                    e.click()
                    log("  QRコード表示完了")
                    break
            except Exception:
                continue

        page.wait_for_timeout(2000)
        page.screenshot(path=str(DATA_DIR / "qr_code.png"))

        log("")
        log("  ╔══════════════════════════════════════════════╗")
        log("  ║  QRコードをLINEアプリでスキャン              ║")
        log("  ║  → LINEアプリで「ログイン」タップ            ║")
        log("  ║  → PINが表示されたらLINEアプリでPIN入力      ║")
        log("  ╚══════════════════════════════════════════════╝")
        log("")

        # ログイン完了を待つ
        log("[3] ログイン待機中...")
        timeout_sec = 300
        start = time.time()
        while not auth_code and (time.time() - start) < timeout_sec:
            time.sleep(1)
            elapsed = int(time.time() - start)
            if elapsed % 30 == 0 and elapsed > 0:
                log(f"  待機中... ({elapsed}秒)")

        browser.close()

    if not auth_code:
        log("\n認証コードを取得できませんでした。")
        return

    # Step 4: トークン交換
    log("")
    log("[4] LIFF トークン交換中...")
    liff_access_token = None
    try:
        token_url = f"https://api.line.me/liff/v2/apps/{LIFF_ID}/token"
        body = urllib.parse.urlencode({
            "grant_type": "authorization_code",
            "code": auth_code,
            "code_verifier": code_verifier,
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
        }).encode()
        req = urllib.request.Request(
            token_url, data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())
            liff_access_token = data.get("access_token")
            if liff_access_token:
                log(f"  LIFF access_token 取得成功!")
            else:
                log(f"  レスポンス: {json.dumps(data)[:300]}")
    except urllib.error.HTTPError as e:
        err_body = e.read().decode()
        log(f"  HTTP {e.code}: {err_body[:300]}")
    except Exception as e:
        log(f"  エラー: {e}")

    # Step 5: reserve_token 取得
    reserve_token = None
    if liff_access_token:
        log("")
        log("[5] reserve_token を取得中...")
        try:
            body = json.dumps({"access_token": liff_access_token}).encode()
            req = urllib.request.Request(
                f"{API_BASE}/reserve-verify", data=body,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read())
                reserve_token = data.get("reserve_token")
                if reserve_token:
                    log(f"  reserve_token 取得成功!")
        except Exception as e:
            log(f"  エラー: {e}")

    # 結果
    log("")
    log(f"=== 結果 ===")
    log(f"  auth_code:      OK")
    log(f"  access_token:   {'OK' if liff_access_token else 'FAIL'}")
    log(f"  reserve_token:  {'OK' if reserve_token else 'FAIL'}")

    if reserve_token:
        token_data = {
            "reserve_token": reserve_token,
            "salon_key": SALON_KEY,
            "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        if liff_access_token:
            token_data["liff_access_token"] = liff_access_token
        TOKEN_FILE.write_text(json.dumps(token_data, indent=2))

        log("")
        log("=" * 50)
        log("  保存完了! 次のステップ:")
        log("  python3 scripts/fetch_reservations.py")
        log("=" * 50)


if __name__ == "__main__":
    main()
