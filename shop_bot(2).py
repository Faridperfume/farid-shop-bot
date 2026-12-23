import base64
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
import requests

BOT_TOKEN = "9182855261:AAFc2XICdeqAcHrXWtYe-jTRxRfxywhmqhM"
ADMIN_CHAT_ID = 7079034310

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
GITHUB_REPO = "Amirandedx/farid-shop-bot"
GITHUB_BRANCH = "main"

PRODUCTS_FILE = "products.json"
ORDERS_FILE = "orders.json"
STATE_FILE = "bot_state.json"

DEFAULT_CATEGORIES = [
    "عطر و ادکلن",
    "بهداشتی و اصلاح",
    "مراقبت پوست و مو",
]

API_BASE = "https://api.telegram.org/bot" + BOT_TOKEN


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot is running!")

    def log_message(self, format, *args):
        pass


def start_web_server():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    server.serve_forever()


def load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def sync_products_to_github(products):
    if not GITHUB_TOKEN:
        return False
    url = "https://api.github.com/repos/" + GITHUB_REPO + "/contents/" + PRODUCTS_FILE
    headers = {
        "Authorization": "token " + GITHUB_TOKEN,
        "Accept": "application/vnd.github.v3+json",
    }
    try:
        sha = None
        r_get = requests.get(url, headers=headers, params={"ref": GITHUB_BRANCH}, timeout=15)
        if r_get.status_code == 200:
            sha = r_get.json().get("sha")

        content_str = json.dumps(products, ensure_ascii=False, indent=2)
        encoded = base64.b64encode(content_str.encode("utf-8")).decode("utf-8")

        payload = {
            "message": "Update products via Telegram bot",
            "content": encoded,
            "branch": GITHUB_BRANCH,
        }
        if sha:
            payload["sha"] = sha

        r_put = requests.put(url, headers=headers, json=payload, timeout=15)
        return r_put.status_code in (200, 201)
    except Exception as e:
        print("GitHub sync error:", e)
        return False


def tg_request(method, params=None, timeout=30):
    url = API_BASE + "/" + method
    resp = requests.get(url, params=params or {}, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram API error: {data}")
    return data.get("result")


def send_message(chat_id, text, reply_markup=None):
    payload = {"chat_id": chat_id, "text": text}
    if reply_markup is not None:
        payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
    return tg_request("sendMessage", payload)


def edit_message(chat_id, message_id, text, reply_markup=None):
    payload = {"chat_id": chat_id, "message_id": message_id, "text": text}
    if reply_markup is not None:
        payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
    return tg_request("editMessageText", payload)


def answer_callback(callback_query_id, text=""):
    return tg_request(
        "answerCallbackQuery",
        {"callback_query_id": callback_query_id, "text": text, "show_alert": False},
    )


def is_admin(chat_id):
    return ADMIN_CHAT_ID != 0 and int(chat_id) == int(ADMIN_CHAT_ID)


def format_price(raw_price):
    s = str(raw_price or "").strip()
    if not s:
        return "قیمت: نامشخص"
    if "تومان" in s:
        return f"قیمت: {s}"
    return f"قیمت: {s} تومان"


def get_categories(products):
    cats = list(DEFAULT_CATEGORIES)
    for p in products:
        c = (p.get("category") or "").strip()
        if c and c not in cats:
            cats.append(c)
    return cats


def categories_keyboard(categories):
    rows = [[{"text": f"📁 {cat}", "callback_data": f"cat:{idx}"}] for idx, cat in enumerate(categories)]
    rows.append([{"text": "📦 سفارش‌های من", "callback_data": "my_orders"}])
    return {"inline_keyboard": rows}


def products_keyboard(products, cat_name):
    rows = []
    for idx, p in enumerate(products):
        if (p.get("category") or "عمومی") == cat_name:
            rows.append(
                [
                    {
                        "text": f"🛍 {p.get('name', 'محصول')} | {format_price(p.get('price', ''))}",
                        "callback_data": f"prod:{idx}",
                    }
                ]
            )
    rows.append([{"text": "🔙 بازگشت به دسته‌بندی‌ها", "callback_data": "back_cats"}])
    return {"inline_keyboard": rows}


def product_detail_keyboard(prod_idx, cat_idx):
    return {
        "inline_keyboard": [
            [{"text": "✅ تکمیل و ثبت سفارش این محصول", "callback_data": f"buy:{prod_idx}"}],
            [{"text": "🔙 بازگشت به محصولات", "callback_data": f"cat:{cat_idx}"}],
            [{"text": "🏠 منوی دسته‌بندی‌ها", "callback_data": "back_cats"}],
        ]
    }


def admin_cat_keyboard(categories):
    return {"inline_keyboard": [[{"text": f"📁 {cat}", "callback_data": f"adm_cat:{idx}"}] for idx, cat in enumerate(categories)]}


def show_categories(chat_id, products, message_id=None):
    text = "به فروشگاه اینترنتی فرید پرفیوم خوش آمدید!\nبرای مشاهده محصولات و خرید، یک دسته‌بندی انتخاب کنید:"
    kb = categories_keyboard(get_categories(products))
    if message_id:
        try:
            edit_message(chat_id, message_id, text, kb)
            return
        except Exception:
            pass
    send_message(chat_id, text, kb)


def show_products_in_category(chat_id, products, cat_idx, message_id=None):
    cats = get_categories(products)
    if cat_idx < 0 or cat_idx >= len(cats):
        show_categories(chat_id, products, message_id)
        return
    cat_name = cats[cat_idx]
    kb = products_keyboard(products, cat_name)
    has_items = any((p.get("category") or "عمومی") == cat_name for p in products)
    text = (
        f"📁 دسته‌بندی: {cat_name}\nیکی از محصولات زیر را انتخاب کنید:"
        if has_items
        else f"📁 دسته‌بندی: {cat_name}\nدر حال حاضر محصولی در این دسته ثبت نشده است."
    )
    if message_id:
        try:
            edit_message(chat_id, message_id, text, kb)
            return
        except Exception:
            pass
    send_message(chat_id, text, kb)


def show_product_detail(chat_id, products, prod_idx, message_id=None):
    if prod_idx < 0 or prod_idx >= len(products):
        show_categories(chat_id, products, message_id)
        return
    p = products[prod_idx]
    cat_name = p.get("category", "عمومی")
    cats = get_categories(products)
    cat_idx = cats.index(cat_name) if cat_name in cats else 0
    text = (
        f"🛍 {p.get('name', 'بدون نام')}\n"
        f"📁 دسته‌بندی: {cat_name}\n"
        f"💰 {format_price(p.get('price', ''))}\n"
        f"📦 موجودی: {p.get('stock', 'نامشخص')}"
    )
    kb = product_detail_keyboard(prod_idx, cat_idx)
    if message_id:
        try:
            edit_message(chat_id, message_id, text, kb)
            return
        except Exception:
            pass
    send_message(chat_id, text, kb)


def show_user_orders(chat_id, orders):
    mine = [o for o in orders if int(o.get("user_id", 0)) == int(chat_id)]
    if not mine:
        send_message(chat_id, "شما هنوز سفارشی ثبت نکرده‌اید.")
        return
    lines = ["📦 سفارش‌های ثبت‌شده شما:"]
    for idx, o in enumerate(mine[-10:], start=1):
        lines.append(f"{idx}. {o.get('product')} | تعداد: {o.get('qty')} | {format_price(o.get('price', ''))}")
    send_message(chat_id, "\n".join(lines))


def handle_callback(cb, products, orders, user_state):
    cb_id = cb.get("id")
    data = cb.get("data") or ""
    msg = cb.get("message") or {}
    chat_id = msg.get("chat", {}).get("id")
    message_id = msg.get("message_id")
    if not chat_id:
        return

    answer_callback(cb_id)

    if data == "back_cats":
        user_state.pop(str(chat_id), None)
        save_json(STATE_FILE, user_state)
        show_categories(chat_id, products, message_id)
    elif data == "my_orders":
        show_user_orders(chat_id, orders)
    elif data.startswith("cat:"):
        show_products_in_category(chat_id, products, int(data.split(":", 1)[1]), message_id)
    elif data.startswith("prod:"):
        show_product_detail(chat_id, products, int(data.split(":", 1)[1]), message_id)
    elif data.startswith("buy:"):
        prod_idx = int(data.split(":", 1)[1])
        if 0 <= prod_idx < len(products):
            prod = products[prod_idx]
            user_state[str(chat_id)] = {
                "role": "customer",
                "step": "qty",
                "product_name": prod.get("name", ""),
                "price": prod.get("price", ""),
            }
            save_json(STATE_FILE, user_state)
            send_message(
                chat_id,
                f"🛍 ثبت سفارش: {prod.get('name')}\n"
                f"💰 {format_price(prod.get('price', ''))}\n\n"
                f"مرحله ۱ از ۴ — تعداد مورد نظر را با عدد بنویسید (مثال: 1):\n"
                f"(برای انصراف /cancel بفرستید)",
            )
    elif data.startswith("adm_cat:") and is_admin(chat_id):
        st = user_state.get(str(chat_id))
        if st and st.get("role") == "admin_add":
            cats = get_categories(products)
            cat_idx = int(data.split(":", 1)[1])
            if 0 <= cat_idx < len(cats):
                st["category"] = cats[cat_idx]
                st["step"] = "name"
                user_state[str(chat_id)] = st
                save_json(STATE_FILE, user_state)
                send_message(chat_id, f"دسته‌بندی «{st['category']}» انتخاب شد.\nنام محصول را بنویسید:")


def handle_message(msg, products, orders, user_state):
    chat_id = msg.get("chat", {}).get("id")
    text = (msg.get("text") or "").strip()
    if not chat_id or not text:
        return

    key = str(chat_id)

    if text in ("/start", "شروع", "منو"):
        user_state.pop(key, None)
        save_json(STATE_FILE, user_state)
        welcome = "سلام! به فروشگاه اینترنتی فرید پرفیوم خوش آمدید.\nبرای خرید، ابتدا دسته‌بندی را انتخاب کنید:"
        if is_admin(chat_id):
            welcome += "\n\n(ادمین: /add برای افزودن محصول | /orders برای دیدن سفارش‌ها)"
        send_message(chat_id, welcome, categories_keyboard(get_categories(products)))
        return

    if text == "/cancel":
        user_state.pop(key, None)
        save_json(STATE_FILE, user_state)
        send_message(
            chat_id,
            "فرآیند لغو شد. به منوی دسته‌بندی‌ها بازگشتید:",
            categories_keyboard(get_categories(products)),
        )
        return

    if is_admin(chat_id) and text == "/add":
        user_state[key] = {"role": "admin_add", "step": "choose_cat"}
        save_json(STATE_FILE, user_state)
        send_message(chat_id, "دسته‌بندی محصول جدید را انتخاب کنید:", admin_cat_keyboard(get_categories(products)))
        return

    if is_admin(chat_id) and text == "/orders":
        if not orders:
            send_message(chat_id, "هنوز سفارشی ثبت نشده است.")
            return
        lines = ["📦 آخرین سفارش‌های ثبت‌شده:"]
        for i, o in enumerate(orders[-15:], start=1):
            lines.append(
                f"{i}. {o.get('product')} | تعداد: {o.get('qty')} | {format_price(o.get('price', ''))}\n"
                f"   مشتری: {o.get('customer_name')} | تماس: {o.get('phone')}\n"
                f"   آدرس: {o.get('address', 'ثبت نشده')}"
            )
        send_message(chat_id, "\n".join(lines))
        return

    st = user_state.get(key)

    if st and st.get("role") == "admin_add" and is_admin(chat_id):
        step = st.get("step")
        if step == "name":
            st["name"] = text
            st["step"] = "price"
            user_state[key] = st
            save_json(STATE_FILE, user_state)
            send_message(chat_id, "قیمت محصول را وارد کنید (مثال: 450,000 یا 450,000 تومان):")
            return
        if step == "price":
            st["price"] = text
            st["step"] = "stock"
            user_state[key] = st
            save_json(STATE_FILE, user_state)
            send_message(chat_id, "موجودی محصول را وارد کنید (مثال: 10):")
            return
        if step == "stock":
            new_prod = {
                "category": st.get("category", DEFAULT_CATEGORIES[0]),
                "name": st.get("name", ""),
                "price": st.get("price", ""),
                "stock": text,
            }
            products.append(new_prod)
            save_json(PRODUCTS_FILE, products)
            saved_cloud = sync_products_to_github(products)
            user_state.pop(key, None)
            save_json(STATE_FILE, user_state)
            status_msg = "✅ در گیت‌هاب نیز برای همیشه ذخیره شد." if saved_cloud else "⚠️ فقط موقت ذخیره شد."
            send_message(
                chat_id,
                f"✅ محصول «{new_prod['name']}» ({format_price(new_prod['price'])}) در دسته «{new_prod['category']}» ثبت شد.\n{status_msg}",
                categories_keyboard(get_categories(products)),
            )
            return

    if st and st.get("role") == "customer":
        step = st.get("step")
        if step == "qty":
            if not text.isdigit() or int(text) <= 0:
                send_message(chat_id, "لطفاً تعداد را با عدد صحیح وارد کنید (مثال: 1):")
                return
            st["qty"] = int(text)
            st["step"] = "name"
            user_state[key] = st
            save_json(STATE_FILE, user_state)
            send_message(chat_id, "مرحله ۲ از ۴ — نام و نام خانوادگی خود را بنویسید:")
            return
        if step == "name":
            st["customer_name"] = text
            st["step"] = "phone"
            user_state[key] = st
            save_json(STATE_FILE, user_state)
            send_message(chat_id, "مرحله ۳ از ۴ — شماره تماس خود را بنویسید:")
            return
        if step == "phone":
            st["phone"] = text
            st["step"] = "address"
            user_state[key] = st
            save_json(STATE_FILE, user_state)
            send_message(chat_id, "مرحله ۴ از ۴ — آدرس پستی یا نشانی تحویل را بنویسید:")
            return
        if step == "address":
            order_code = f"ORD-{int(time.time()) % 100000}"
            order_record = {
                "order_code": order_code,
                "user_id": chat_id,
                "product": st.get("product_name"),
                "price": st.get("price"),
                "qty": st.get("qty"),
                "customer_name": st.get("customer_name"),
                "phone": st.get("phone"),
                "address": text,
                "time": int(time.time()),
            }
            orders.append(order_record)
            save_json(ORDERS_FILE, orders)
            user_state.pop(key, None)
            save_json(STATE_FILE, user_state)

            send_message(
                chat_id,
                f"✅ سفارش شما با کد پیگیری «{order_code}» ثبت شد!\n\n"
                f"🛍 محصول: {order_record['product']}\n"
                f"🔢 تعداد: {order_record['qty']}\n"
                f"💰 {format_price(order_record['price'])}\n"
                f"👤 نام: {order_record['customer_name']}\n"
                f"📞 تماس: {order_record['phone']}\n"
                f"📍 آدرس: {order_record['address']}\n\n"
                f"کارشناسان ما برای هماهنگی ارسال با شما تماس می‌گیرند.",
                categories_keyboard(get_categories(products)),
            )

            if ADMIN_CHAT_ID != 0:
                try:
                    send_message(
                        ADMIN_CHAT_ID,
                        f"🔔 سفارش جدید ({order_code}):\n"
                        f"🛍 محصول: {order_record['product']}\n"
                        f"🔢 تعداد: {order_record['qty']}\n"
                        f"💰 {format_price(order_record['price'])}\n"
                        f"👤 مشتری: {order_record['customer_name']}\n"
                        f"📞 تماس: {order_record['phone']}\n"
                        f"📍 آدرس: {order_record['address']}\n"
                        f"🆔 آیدی کاربر: {chat_id}",
                    )
                except Exception:
                    pass
            return

    show_categories(chat_id, products)


def run_bot():
    threading.Thread(target=start_web_server, daemon=True).start()
    products = load_json(PRODUCTS_FILE, [])
    orders = load_json(ORDERS_FILE, [])
    user_state = load_json(STATE_FILE, {})
    offset = 0
    print("Shop bot running...")

    while True:
        try:
            updates = tg_request("getUpdates", params={"offset": offset, "timeout": 25}, timeout=35)
            for upd in updates:
                update_id = upd.get("update_id")
                if update_id is not None:
                    offset = update_id + 1
                if "callback_query" in upd:
                    handle_callback(upd["callback_query"], products, orders, user_state)
                elif "message" in upd:
                    handle_message(upd["message"], products, orders, user_state)
        except Exception as e:
            print("Loop error:", e)
            time.sleep(3)


if __name__ == "__main__":
    run_bot()
