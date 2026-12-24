import base64
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
import requests

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
ADMIN_CHAT_ID = int(os.environ.get("ADMIN_CHAT_ID", "0") or 0)

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
GITHUB_REPO = "Faridperfume/farid-shop-bot"
GITHUB_BRANCH = "main"

PRODUCTS_FILE = "products.json"
ORDERS_FILE = "orders.json"
STATE_FILE = "bot_state.json"

DEFAULT_CATEGORIES = [
    "عطر و ادکلن",
    "بهداشتی و اصلاح",
    "مراقبت پوست و مو",
]

API_BASE = f"https://api.telegram.org/bot{BOT_TOKEN}"


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Farid Perfume Bot is running!")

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


def upload_binary_to_github(repo_path, raw_bytes, commit_msg):
    if not GITHUB_TOKEN:
        return ""
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{repo_path}"
    headers = {
        "Authorization": f"token {GITHUB_TOKEN}",
        "Accept": "application/vnd.github.v3+json",
    }
    try:
        sha = None
        r_get = requests.get(url, headers=headers, params={"ref": GITHUB_BRANCH}, timeout=15)
        if r_get.status_code == 200:
            sha = r_get.json().get("sha")

        encoded = base64.b64encode(raw_bytes).decode("utf-8")
        payload = {
            "message": commit_msg,
            "content": encoded,
            "branch": GITHUB_BRANCH,
        }
        if sha:
            payload["sha"] = sha

        r_put = requests.put(url, headers=headers, json=payload, timeout=20)
        if r_put.status_code in (200, 201):
            return f"https://raw.githubusercontent.com/{GITHUB_REPO}/{GITHUB_BRANCH}/{repo_path}"
    except Exception as e:
        print(f"GitHub image upload error ({repo_path}):", e)
    return ""


def sync_file_to_github(filename, data_obj, commit_msg):
    if not GITHUB_TOKEN:
        return False
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{filename}"
    headers = {
        "Authorization": f"token {GITHUB_TOKEN}",
        "Accept": "application/vnd.github.v3+json",
    }
    try:
        sha = None
        r_get = requests.get(url, headers=headers, params={"ref": GITHUB_BRANCH}, timeout=15)
        if r_get.status_code == 200:
            sha = r_get.json().get("sha")

        content_str = json.dumps(data_obj, ensure_ascii=False, indent=2)
        encoded = base64.b64encode(content_str.encode("utf-8")).decode("utf-8")

        payload = {
            "message": commit_msg,
            "content": encoded,
            "branch": GITHUB_BRANCH,
        }
        if sha:
            payload["sha"] = sha

        r_put = requests.put(url, headers=headers, json=payload, timeout=15)
        return r_put.status_code in (200, 201)
    except Exception as e:
        print(f"GitHub sync error ({filename}):", e)
        return False


def tg_request(method, params=None, timeout=30):
    url = f"{API_BASE}/{method}"
    resp = requests.post(url, json=params or {}, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram API error: {data}")
    return data.get("result")


def mirror_tg_photo_to_github(photo_id, idx_hint=0):
    if not photo_id or not BOT_TOKEN or not GITHUB_TOKEN:
        return ""
    try:
        file_info = tg_request("getFile", {"file_id": photo_id}, timeout=20)
        file_path = file_info.get("file_path")
        if not file_path:
            return ""
        dl_url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_path}"
        r_img = requests.get(dl_url, timeout=25)
        if r_img.status_code != 200:
            return ""
        ext = os.path.splitext(file_path)[1] or ".jpg"
        repo_img_path = f"images/prod_{int(time.time())}_{idx_hint}{ext}"
        return upload_binary_to_github(repo_img_path, r_img.content, f"Upload product image {idx_hint}")
    except Exception as e:
        print("Mirror photo error:", e)
        return ""


def fetch_products_from_github():
    url = f"https://raw.githubusercontent.com/{GITHUB_REPO}/{GITHUB_BRANCH}/{PRODUCTS_FILE}"
    try:
        r = requests.get(url, params={"t": int(time.time())}, timeout=15)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, list):
                return data
    except Exception as e:
        print("Fetch products from GitHub error:", e)
    return []


def ensure_all_product_images(products):
    changed = False
    for idx, p in enumerate(products):
        img_url = (p.get("image") or "").strip()
        photo_id = (p.get("photo_id") or "").strip()
        if not img_url and photo_id:
            uploaded_url = mirror_tg_photo_to_github(photo_id, idx)
            if uploaded_url:
                p["image"] = uploaded_url
                changed = True
    if changed:
        save_json(PRODUCTS_FILE, products)
        sync_file_to_github(PRODUCTS_FILE, products, "Sync product images for website")
    return products


def parse_int(val):
    digits = re.sub(r"[^\d]", "", str(val or ""))
    return int(digits) if digits else 0


def format_toman(val):
    num = parse_int(val)
    if num <= 0:
        return "نامشخص"
    return f"{num:,} تومان"


def send_message(chat_id, text, reply_markup=None):
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    return tg_request("sendMessage", payload)


def send_photo(chat_id, photo_id, caption, reply_markup=None):
    payload = {
        "chat_id": chat_id,
        "photo": photo_id,
        "caption": caption,
        "parse_mode": "HTML",
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    return tg_request("sendPhoto", payload)


def delete_message(chat_id, message_id):
    try:
        tg_request("deleteMessage", {"chat_id": chat_id, "message_id": message_id})
    except Exception:
        pass


def answer_callback(callback_query_id, text="", show_alert=False):
    try:
        tg_request(
            "answerCallbackQuery",
            {"callback_query_id": callback_query_id, "text": text, "show_alert": show_alert},
        )
    except Exception:
        pass


def is_admin(chat_id):
    return ADMIN_CHAT_ID != 0 and int(chat_id) == int(ADMIN_CHAT_ID)


def get_categories(products):
    cats = list(DEFAULT_CATEGORIES)
    for p in products:
        c = (p.get("category") or "").strip()
        if c and c not in cats:
            cats.append(c)
    return cats


def get_user_cart(user_state, chat_id):
    st = user_state.get(str(chat_id), {})
    return st.get("cart", [])


def set_user_cart(user_state, chat_id, cart):
    key = str(chat_id)
    st = user_state.get(key, {})
    st["cart"] = cart
    user_state[key] = st
    save_json(STATE_FILE, user_state)


def main_reply_keyboard(chat_id, cart_count=0):
    cart_label = f"🛒 سبد خرید ({cart_count})" if cart_count > 0 else "🛒 سبد خرید"
    rows = [
        [{"text": "🛍 دسته‌بندی محصولات"}, {"text": cart_label}],
        [{"text": "🔍 جستجوی محصول"}, {"text": "📦 پیگیری سفارش‌های من"}],
        [{"text": "📞 پشتیبانی و مشاوره خرید"}],
    ]
    if is_admin(chat_id):
        rows.append([{"text": "➕ افزودن محصول"}, {"text": "🗑 حذف محصول"}, {"text": "📋 لیست سفارش‌ها"}])
    return {"keyboard": rows, "resize_keyboard": True}


def categories_inline_kb(categories):
    rows = [[{"text": f"📁 {cat}", "callback_data": f"cat:{idx}"}] for idx, cat in enumerate(categories)]
    return {"inline_keyboard": rows}


def products_inline_kb(products, cat_name):
    rows = []
    for idx, p in enumerate(products):
        if (p.get("category") or "عمومی") == cat_name:
            stock = parse_int(p.get("stock", 0))
            badge = "✅" if stock > 0 else "❌ ناموجود"
            rows.append(
                [
                    {
                        "text": f"{badge} {p.get('name')} | {format_toman(p.get('price'))}",
                        "callback_data": f"prod:{idx}",
                    }
                ]
            )
    rows.append([{"text": "🔙 بازگشت به دسته‌بندی‌ها", "callback_data": "back_cats"}])
    return {"inline_keyboard": rows}


def product_detail_kb(prod_idx, cat_idx, in_stock):
    rows = []
    if in_stock:
        rows.append([{"text": "🛒 افزودن به سبد خرید", "callback_data": f"addcart:{prod_idx}"}])
    else:
        rows.append([{"text": "❌ موجودی این کالا به اتمام رسیده", "callback_data": "out_of_stock"}])
    rows.append([{"text": "🛍 مشاهده سبد خرید و تسویه", "callback_data": "view_cart"}])
    rows.append([{"text": "🔙 بازگشت به لیست محصولات", "callback_data": f"cat:{cat_idx}"}])
    return {"inline_keyboard": rows}


def show_home(chat_id, user_state):
    cart = get_user_cart(user_state, chat_id)
    text = (
        "✨ <b>به فروشگاه اینترنتی فرید پرفیوم خوش آمدید!</b>\n\n"
        "🌹 مرجع تخصصی عطر، ادکلن و محصولات مراقبتی با ضمانت اصالت.\n"
        "از منوی پایین گزینه مورد نظر را انتخاب کنید:"
    )
    send_message(chat_id, text, main_reply_keyboard(chat_id, len(cart)))


def show_categories_menu(chat_id, products):
    cats = get_categories(products)
    send_message(
        chat_id,
        "📁 <b>دسته‌بندی‌های فروشگاه:</b>\nلطفاً یک دسته‌بندی را انتخاب کنید:",
        categories_inline_kb(cats),
    )


def show_product_card(chat_id, products, prod_idx):
    if prod_idx < 0 or prod_idx >= len(products):
        send_message(chat_id, "محصول مورد نظر یافت نشد.")
        return
    p = products[prod_idx]
    cat_name = p.get("category", "عمومی")
    cats = get_categories(products)
    cat_idx = cats.index(cat_name) if cat_name in cats else 0
    stock = parse_int(p.get("stock", 0))
    desc = p.get("description") or "توضیحات تکمیلی ثبت نشده است."

    caption = (
        f"🏷 <b>{p.get('name')}</b>\n"
        f"━━━━━━━━━━━━━━\n"
        f"📁 دسته‌بندی: {cat_name}\n"
        f"📝 توضیحات: {desc}\n"
        f"💰 قیمت: <b>{format_toman(p.get('price'))}</b>\n"
        f"📦 وضعیت موجودی: {'موجود (' + str(stock) + ' عدد)' if stock > 0 else '❌ ناموجود'}"
    )
    kb = product_detail_kb(prod_idx, cat_idx, stock > 0)
    photo_id = p.get("photo_id")
    if photo_id:
        try:
            send_photo(chat_id, photo_id, caption, kb)
            return
        except Exception:
            pass
    send_message(chat_id, caption, kb)


def show_cart(chat_id, products, user_state):
    cart = get_user_cart(user_state, chat_id)
    if not cart:
        send_message(
            chat_id,
            "🛒 <b>سبد خرید شما در حال حاضر خالی است.</b>\nبرای انتخاب محصول وارد بخش دسته‌بندی‌ها شوید.",
            main_reply_keyboard(chat_id, 0),
        )
        return

    lines = ["🛒 <b>سبد خرید شما:</b>\n"]
    total = 0
    kb_rows = []

    for item in cart:
        p_idx = item["prod_idx"]
        qty = item["qty"]
        if 0 <= p_idx < len(products):
            p = products[p_idx]
            unit_price = parse_int(p.get("price"))
            sub = unit_price * qty
            total += sub
            lines.append(
                f"▫️ <b>{p['name']}</b>\n"
                f" تعداد: {qty} عدد × {format_toman(unit_price)} = <b>{format_toman(sub)}</b>"
            )
            kb_rows.append(
                [
                    {"text": f"➕ {p['name'][:15]}", "callback_data": f"c_inc:{p_idx}"},
                    {"text": "➖", "callback_data": f"c_dec:{p_idx}"},
                    {"text": "🗑 حذف", "callback_data": f"c_del:{p_idx}"},
                ]
            )

    lines.append(f"\n━━━━━━━━━━━━━━\n💳 <b>جمع کل قابل پرداخت: {format_toman(total)}</b>")
    kb_rows.append([{"text": "✅ نهایی کردن و ثبت سفارش", "callback_data": "checkout"}])
    kb_rows.append([{"text": "🧹 خالی کردن سبد خرید", "callback_data": "clear_cart"}])

    send_message(chat_id, "\n".join(lines), {"inline_keyboard": kb_rows})


def handle_callback(cb, products, orders, user_state):
    cb_id = cb.get("id")
    data = cb.get("data") or ""
    msg = cb.get("message") or {}
    chat_id = msg.get("chat", {}).get("id")
    message_id = msg.get("message_id")
    if not chat_id:
        return

    if data == "out_of_stock":
        answer_callback(cb_id, "این محصول فعلاً موجود نیست.", show_alert=True)
        return

    answer_callback(cb_id)

    if data == "back_cats":
        delete_message(chat_id, message_id)
        show_categories_menu(chat_id, products)

    elif data.startswith("cat:"):
        cat_idx = int(data.split(":", 1)[1])
        cats = get_categories(products)
        if 0 <= cat_idx < len(cats):
            cat_name = cats[cat_idx]
            has_items = any((p.get("category") or "عمومی") == cat_name for p in products)
            text = (
                f"📁 <b>دسته‌بندی: {cat_name}</b>\nروی محصول مورد نظر کلیک کنید تا تصویر و جزئیات آن نمایش داده شود:"
                if has_items
                else f"📁 دسته‌بندی <b>{cat_name}</b> در حال حاضر خالی است."
            )
            delete_message(chat_id, message_id)
            send_message(chat_id, text, products_inline_kb(products, cat_name))

    elif data.startswith("prod:"):
        prod_idx = int(data.split(":", 1)[1])
        delete_message(chat_id, message_id)
        show_product_card(chat_id, products, prod_idx)

    elif data.startswith("addcart:"):
        prod_idx = int(data.split(":", 1)[1])
        if 0 <= prod_idx < len(products):
            p = products[prod_idx]
            stock = parse_int(p.get("stock", 0))
            cart = get_user_cart(user_state, chat_id)
            found = next((x for x in cart if x["prod_idx"] == prod_idx), None)
            current_qty = found["qty"] if found else 0
            if current_qty + 1 > stock:
                send_message(chat_id, f"⚠️ حداکثر موجودی این محصول {stock} عدد است.")
                return
            if found:
                found["qty"] += 1
            else:
                cart.append({"prod_idx": prod_idx, "qty": 1})
            set_user_cart(user_state, chat_id, cart)
            send_message(
                chat_id,
                f"✅ <b>«{p['name']}»</b> به سبد خرید اضافه شد!\nتعداد در سبد: {current_qty + 1} عدد",
                main_reply_keyboard(chat_id, len(cart)),
            )

    elif data == "view_cart":
        show_cart(chat_id, products, user_state)

    elif data.startswith("c_inc:"):
        prod_idx = int(data.split(":", 1)[1])
        cart = get_user_cart(user_state, chat_id)
        stock = parse_int(products[prod_idx].get("stock", 0)) if 0 <= prod_idx < len(products) else 0
        for item in cart:
            if item["prod_idx"] == prod_idx and item["qty"] < stock:
                item["qty"] += 1
        set_user_cart(user_state, chat_id, cart)
        delete_message(chat_id, message_id)
        show_cart(chat_id, products, user_state)

    elif data.startswith("c_dec:"):
        prod_idx = int(data.split(":", 1)[1])
        cart = get_user_cart(user_state, chat_id)
        for item in cart:
            if item["prod_idx"] == prod_idx:
                item["qty"] -= 1
        cart = [x for x in cart if x["qty"] > 0]
        set_user_cart(user_state, chat_id, cart)
        delete_message(chat_id, message_id)
        show_cart(chat_id, products, user_state)

    elif data.startswith("c_del:"):
        prod_idx = int(data.split(":", 1)[1])
        cart = [x for x in get_user_cart(user_state, chat_id) if x["prod_idx"] != prod_idx]
        set_user_cart(user_state, chat_id, cart)
        delete_message(chat_id, message_id)
        show_cart(chat_id, products, user_state)

    elif data == "clear_cart":
        set_user_cart(user_state, chat_id, [])
        delete_message(chat_id, message_id)
        send_message(chat_id, "🧹 سبد خرید شما خالی شد.", main_reply_keyboard(chat_id, 0))

    elif data == "checkout":
        cart = get_user_cart(user_state, chat_id)
        if not cart:
            send_message(chat_id, "سبد خرید شما خالی است.")
            return
        st = user_state.get(str(chat_id), {})
        st["flow"] = "checkout_name"
        user_state[str(chat_id)] = st
        save_json(STATE_FILE, user_state)
        send_message(
            chat_id,
            "📝 <b>تکمیل اطلاعات ارسال (مرحله ۱ از ۳)</b>\n\nلطفاً <b>نام و نام خانوادگی</b> تحویل‌گیرنده را بنویسید:\n(برای لغو /cancel را بفرستید)",
        )

    elif data.startswith("adm_cat:") and is_admin(chat_id):
        st = user_state.get(str(chat_id), {})
        if st.get("flow") == "admin_add_cat":
            cats = get_categories(products)
            cat_idx = int(data.split(":", 1)[1])
            if 0 <= cat_idx < len(cats):
                st["new_prod"] = {"category": cats[cat_idx]}
                st["flow"] = "admin_add_name"
                user_state[str(chat_id)] = st
                save_json(STATE_FILE, user_state)
                send_message(chat_id, f"✅ دسته‌بندی «{cats[cat_idx]}» انتخاب شد.\n\n۱. <b>نام محصول</b> را بنویسید:")

    elif data.startswith("adm_del:") and is_admin(chat_id):
        prod_idx = int(data.split(":", 1)[1])
        if 0 <= prod_idx < len(products):
            removed = products.pop(prod_idx)
            save_json(PRODUCTS_FILE, products)
            sync_file_to_github(PRODUCTS_FILE, products, f"Delete product {removed.get('name')}")
            delete_message(chat_id, message_id)
            send_message(chat_id, f"🗑 محصول «{removed.get('name')}» با موفقیت حذف شد.")


def handle_message(msg, products, orders, user_state):
    chat_id = msg.get("chat", {}).get("id")
    if not chat_id:
        return

    key = str(chat_id)
    st = user_state.get(key, {})
    flow = st.get("flow")
    text = (msg.get("text") or "").strip()
    contact = msg.get("contact")
    photos = msg.get("photo")

    if text in ("/start", "شروع", "🏠 منوی اصلی"):
        st.pop("flow", None)
        user_state[key] = st
        save_json(STATE_FILE, user_state)
        show_home(chat_id, user_state)
        return

    if text == "/cancel":
        st.pop("flow", None)
        user_state[key] = st
        save_json(STATE_FILE, user_state)
        send_message(
            chat_id,
            "❌ عملیات لغو شد.",
            main_reply_keyboard(chat_id, len(get_user_cart(user_state, chat_id))),
        )
        return

    if text == "🛍 دسته‌بندی محصولات":
        show_categories_menu(chat_id, products)
        return

    if text.startswith("🛒 سبد خرید"):
        show_cart(chat_id, products, user_state)
        return

    if text == "🔍 جستجوی محصول":
        st["flow"] = "search"
        user_state[key] = st
        save_json(STATE_FILE, user_state)
        send_message(chat_id, "🔍 نام عطر یا محصول مورد نظر خود را بنویسید:")
        return

    if text == "📦 پیگیری سفارش‌های من":
        mine = [o for o in orders if int(o.get("user_id", 0)) == int(chat_id)]
        if not mine:
            send_message(chat_id, "شما هنوز سفارشی ثبت نکرده‌اید.")
            return
        lines = ["📦 <b>آخرین سفارش‌های شما:</b>\n"]
        for o in mine[-5:]:
            items_txt = "، ".join([f"{i['name']} ({i['qty']} عدد)" for i in o.get("items", [])])
            lines.append(
                f"🔖 کد پیگیری: <b>{o.get('order_code')}</b>\n"
                f"🛍 اقلام: {items_txt}\n"
                f"💳 مبلغ کل: {format_toman(o.get('total_price'))}\n"
                f"📌 وضعیت: در حال پردازش و هماهنگی ارسال\n"
            )
        send_message(chat_id, "\n".join(lines))
        return

    if text == "📞 پشتیبانی و مشاوره خرید":
        send_message(
            chat_id,
            "💬 <b>پشتیبانی فروشگاه فرید پرفیوم</b>\n\n"
            "برای مشاوره انتخاب عطر یا پیگیری سفارش می‌توانید مستقیماً پیام خود را همین‌جا بنویسید یا با مدیریت در ارتباط باشید.",
        )
        return

    if is_admin(chat_id) and text in ("/add", "➕ افزودن محصول"):
        st["flow"] = "admin_add_cat"
        user_state[key] = st
        save_json(STATE_FILE, user_state)
        cats_kb = {
            "inline_keyboard": [
                [{"text": f"📁 {c}", "callback_data": f"adm_cat:{i}"}]
                for i, c in enumerate(get_categories(products))
            ]
        }
        send_message(chat_id, "➕ دسته‌بندی محصول جدید را انتخاب کنید:", cats_kb)
        return

    if is_admin(chat_id) and text in ("/del", "🗑 حذف محصول"):
        if not products:
            send_message(chat_id, "محصولی برای حذف وجود ندارد.")
            return
        rows = [
            [{"text": f"🗑 {p['name']} ({p['category']})", "callback_data": f"adm_del:{i}"}]
            for i, p in enumerate(products)
        ]
        send_message(chat_id, "روی محصولی که می‌خواهید حذف شود کلیک کنید:", {"inline_keyboard": rows})
        return

    if is_admin(chat_id) and text in ("/orders", "📋 لیست سفارش‌ها"):
        if not orders:
            send_message(chat_id, "هنوز سفارشی ثبت نشده است.")
            return
        lines = ["📋 <b>آخرین سفارش‌های مشتریان:</b>\n"]
        for o in orders[-10:]:
            items_txt = "، ".join([f"{i['name']} ×{i['qty']}" for i in o.get("items", [])])
            lines.append(
                f"🔖 <b>{o.get('order_code')}</b> | {format_toman(o.get('total_price'))}\n"
                f"🛍 {items_txt}\n"
                f"👤 {o.get('customer_name')} | 📞 {o.get('phone')}\n"
                f"📍 {o.get('address')}\n"
            )
        send_message(chat_id, "\n".join(lines))
        return

    if flow == "search" and text:
        st.pop("flow", None)
        user_state[key] = st
        save_json(STATE_FILE, user_state)
        matches = [(i, p) for i, p in enumerate(products) if text.lower() in p.get("name", "").lower()]
        if not matches:
            send_message(chat_id, f"❌ محصولی با عبارت «{text}» پیدا نشد.")
            return
        rows = [
            [{"text": f"🛍 {p['name']} | {format_toman(p['price'])}", "callback_data": f"prod:{i}"}]
            for i, p in matches
        ]
        send_message(chat_id, f"🔍 نتایج جستجو برای «{text}»:", {"inline_keyboard": rows})
        return

    if is_admin(chat_id) and flow and flow.startswith("admin_add_"):
        np = st.get("new_prod", {})
        if flow == "admin_add_name" and text:
            np["name"] = text
            st["flow"] = "admin_add_desc"
            user_state[key] = st
            save_json(STATE_FILE, user_state)
            send_message(
                chat_id,
                "۲. <b>توضیحات محصول</b> را بنویسید (مثلاً: حجم ۱۰۰ میل، رایحه خنک و شیرین، ماندگاری بالا):\n(اگر توضیحی ندارید یک نقطه . بفرستید)",
            )
            return

        if flow == "admin_add_desc" and text:
            np["description"] = "" if text == "." else text
            st["flow"] = "admin_add_price"
            user_state[key] = st
            save_json(STATE_FILE, user_state)
            send_message(chat_id, "۳. <b>قیمت محصول</b> را به تومان وارد کنید (فقط عدد، مثال: 3500000):")
            return

        if flow == "admin_add_price" and text:
            price_num = parse_int(text)
            if price_num <= 0:
                send_message(chat_id, "⚠️ لطفاً قیمت را به صورت عدد صحیح وارد کنید (مثال: 3500000):")
                return
            np["price"] = price_num
            st["flow"] = "admin_add_stock"
            user_state[key] = st
            save_json(STATE_FILE, user_state)
            send_message(chat_id, "۴. <b>تعداد موجودی</b> محصول را وارد کنید (مثال: 5):")
            return

        if flow == "admin_add_stock" and text:
            if not text.isdigit():
                send_message(chat_id, "⚠️ لطفاً موجودی را با عدد وارد کنید (مثال: 5):")
                return
            np["stock"] = int(text)
            st["flow"] = "admin_add_photo"
            user_state[key] = st
            save_json(STATE_FILE, user_state)
            send_message(
                chat_id,
                "۵. <b>عکس محصول</b> را همین‌جا بفرستید:\n(اگر فعلاً عکس ندارید کلمه <b>ندارم</b> را بفرستید)",
            )
            return

        if flow == "admin_add_photo":
            if photos:
                file_id = photos[-1]["file_id"]
                np["photo_id"] = file_id
                np["image"] = mirror_tg_photo_to_github(file_id, len(products))
            elif text == "ندارم":
                np["photo_id"] = ""
                np["image"] = ""
            else:
                send_message(chat_id, "لطفاً یک عکس ارسال کنید یا کلمه «ندارم» را بفرستید:")
                return

            products.append(np)
            save_json(PRODUCTS_FILE, products)
            saved_gh = sync_file_to_github(PRODUCTS_FILE, products, f"Add product {np['name']}")
            st.pop("flow", None)
            st.pop("new_prod", None)
            user_state[key] = st
            save_json(STATE_FILE, user_state)

            msg_gh = "✅ در گیت‌هاب و سایت نیز ذخیره شد." if saved_gh else "⚠️ خطا در اتصال به گیت‌هاب."
            send_message(
                chat_id,
                f"🎉 محصول <b>«{np['name']}»</b> با قیمت <b>{format_toman(np['price'])}</b> با موفقیت ثبت شد!\n{msg_gh}",
                main_reply_keyboard(chat_id, len(get_user_cart(user_state, chat_id))),
            )
            return

    if flow == "checkout_name" and text:
        st["chk_name"] = text
        st["flow"] = "checkout_phone"
        user_state[key] = st
        save_json(STATE_FILE, user_state)
        kb = {
            "keyboard": [
                [{"text": "📱 ارسال شماره تماس من", "request_contact": True}],
                [{"text": "🏠 منوی اصلی"}],
            ],
            "resize_keyboard": True,
            "one_time_keyboard": True,
        }
        send_message(
            chat_id,
            "📞 <b>مرحله ۲ از ۳ — شماره تماس</b>\n\nروی دکمه <b>«📱 ارسال شماره تماس من»</b> در پایین صفحه بزنید یا شماره موبایل خود را تایپ کنید:",
            kb,
        )
        return

    if flow == "checkout_phone":
        phone_val = contact.get("phone_number") if contact else text
        if not phone_val or len(re.sub(r"[^\d]", "", phone_val)) < 10:
            send_message(chat_id, "⚠️ شماره تماس معتبر نیست. لطفاً دکمه پایین را بزنید یا شماره ۱۱ رقمی وارد کنید:")
            return
        st["chk_phone"] = phone_val
        st["flow"] = "checkout_address"
        user_state[key] = st
        save_json(STATE_FILE, user_state)
        send_message(
            chat_id,
            "📍 <b>مرحله ۳ از ۳ — آدرس دقیق پستی</b>\n\nلطفاً استان، شهر، آدرس کامل و کد پستی خود را بنویسید:",
            {"remove_keyboard": True},
        )
        return

    if flow == "checkout_address" and text:
        cart = get_user_cart(user_state, chat_id)
        order_items = []
        total_price = 0

        for item in cart:
            p_idx = item["prod_idx"]
            qty = item["qty"]
            if 0 <= p_idx < len(products):
                p = products[p_idx]
                price = parse_int(p.get("price"))
                total_price += price * qty
                order_items.append({"name": p["name"], "qty": qty, "price": price})
                current_stock = parse_int(p.get("stock", 0))
                p["stock"] = max(0, current_stock - qty)

        order_code = f"FP-{int(time.time()) % 100000}"
        order_record = {
            "order_code": order_code,
            "user_id": chat_id,
            "items": order_items,
            "total_price": total_price,
            "customer_name": st.get("chk_name"),
            "phone": st.get("chk_phone"),
            "address": text,
            "time": int(time.time()),
        }
        orders.append(order_record)
        save_json(ORDERS_FILE, orders)
        save_json(PRODUCTS_FILE, products)

        sync_file_to_github(ORDERS_FILE, orders, f"New order {order_code}")
        sync_file_to_github(PRODUCTS_FILE, products, f"Update stock after {order_code}")

        st.pop("flow", None)
        st.pop("chk_name", None)
        st.pop("chk_phone", None)
        st["cart"] = []
        user_state[key] = st
        save_json(STATE_FILE, user_state)

        items_summary = "\n".join([f"▫️ {i['name']} ({i['qty']} عدد)" for i in order_items])
        send_message(
            chat_id,
            f"🎉 <b>سفارش شما با موفقیت ثبت شد!</b>\n"
            f"━━━━━━━━━━━━━━\n"
            f"🔖 کد پیگیری: <b>{order_code}</b>\n"
            f"🛍 اقلام سفارش:\n{items_summary}\n"
            f"💳 مبلغ کل: <b>{format_toman(total_price)}</b>\n"
            f"👤 تحویل‌گیرنده: {order_record['customer_name']}\n"
            f"📞 تماس: {order_record['phone']}\n"
            f"📍 آدرس: {order_record['address']}\n\n"
            f"🙏 سپاس از خرید شما از <b>فرید پرفیوم</b>. همکاران ما جهت هماهنگی ارسال با شما تماس خواهند گرفت.",
            main_reply_keyboard(chat_id, 0),
        )

        if ADMIN_CHAT_ID != 0:
            try:
                send_message(
                    ADMIN_CHAT_ID,
                    f"🚨 <b>سفارش جدید ثبت شد! ({order_code})</b>\n"
                    f"━━━━━━━━━━━━━━\n"
                    f"{items_summary}\n"
                    f"💰 جمع کل: <b>{format_toman(total_price)}</b>\n"
                    f"👤 مشتری: {order_record['customer_name']}\n"
                    f"📞 تماس: {order_record['phone']}\n"
                    f"📍 آدرس: {order_record['address']}",
                )
            except Exception:
                pass
        return

    show_home(chat_id, user_state)


def run_bot():
    threading.Thread(target=start_web_server, daemon=True).start()
    products = load_json(PRODUCTS_FILE, [])
    if not products:
        products = fetch_products_from_github()
        if products:
            save_json(PRODUCTS_FILE, products)
    products = ensure_all_product_images(products)
    orders = load_json(ORDERS_FILE, [])
    user_state = load_json(STATE_FILE, {})
    offset = 0
    print("Farid Perfume Pro Bot running...")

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
